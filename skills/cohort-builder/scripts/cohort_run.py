"""Entrypoints for the cohort-builder skill: structured data only.

The agent CALLS these functions and reports their output; it does not write its own cohort SQL.
They:
  - map the user's own tables onto the input the builder needs (describe / check / stage),
  - ground condition codes or labels in what is actually in the data (none invented),
  - surface any ambiguous threshold with the real cohort size of each option (never pick one),
  - count feasibility (N and attrition) before building,
  - build the cohort with its reproducible definition, and verify membership (0 FP / 0 FN).

Flow:
  0. describe_source_tables -> check_data_mapping -> stage_mapped_view   (map the data)
  1. preview_cohort_options  -> show the user, get their choices        (read-only)
  2. build_confirmed_cohort  -> build + verify with those choices
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from interactions import (normalize_delivery, cohort_decisions, format_decisions,  # noqa: E402
                          surfaced_keys, cohort_notebook_source)
from criteria import (detect_threshold_term, looks_like_threshold, ground_measure_column,  # noqa: E402
                      compile_demographics, filters_predicate, Filter)


# --- SQL runner (ambient auth in the workspace; optional profile locally) -----

class Q:
    def __init__(self, catalog: str, schema: str, profile: str | None = None,
                 warehouse_id: str | None = None):
        from databricks.sdk import WorkspaceClient
        self.w = WorkspaceClient(profile=profile) if profile else WorkspaceClient()
        self.wid = warehouse_id or next(wh.id for wh in self.w.warehouses.list())
        self.catalog, self.schema = catalog, schema

    def __call__(self, stmt: str):
        import time
        from databricks.sdk.service.sql import StatementState
        r = self.w.statement_execution.execute_statement(
            warehouse_id=self.wid, catalog=self.catalog, schema=self.schema,
            statement=stmt, wait_timeout="50s")
        # A long statement can still be running after the 50 s synchronous wait: poll it.
        while r.status and r.status.state in (StatementState.PENDING, StatementState.RUNNING):
            time.sleep(2)
            r = self.w.statement_execution.get_statement(r.statement_id)
        if r.status and r.status.state != StatementState.SUCCEEDED:
            raise RuntimeError(f"{r.status.error} :: {stmt[:200]}")
        # A statement with zero rows returns data_array = None, not []: coalesce, so callers
        # that iterate over the result do not fail on an empty cohort.
        return (r.result.data_array or []) if r.result else []


_CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")


def allowed_output_schemas() -> list:
    """catalog.schema names the skill may write to, from config.json next to SKILL.md."""
    try:
        with open(_CONFIG) as f:
            return sorted({str(s).strip().lower() for s in json.load(f).get("output_schemas", []) if str(s).strip()})
    except (OSError, ValueError):
        return []


def output_problem(name: str, default_schema: str) -> str | None:
    """None if `name` (a bare name lands in default_schema) may be written, else why not."""
    schema = ".".join(name.split(".")[:2]) if name.count(".") == 2 else default_schema
    allowed = allowed_output_schemas()
    if schema.lower() in allowed:
        return None
    return (f"STOP: `{name}` is outside the schemas this skill may write to "
            f"({', '.join(allowed) or 'none set in config.json'}). Ask the user for a name in one of "
            "them; do not edit config.json.")


def _split_fqn(fqn: str):
    parts = fqn.split(".")
    if len(parts) != 3:
        raise ValueError(f"Expected catalog.schema.table, got: {fqn}")
    return parts


def _sql_lit(s: str) -> str:
    """Single-quote and escape a string for inlining into SQL."""
    return "'" + str(s).replace("'", "''") + "'"


def _table_columns(q: Q, tbl: str) -> list:
    """Column names of a table or view via DESCRIBE (stops at the partition/detail section)."""
    cols = []
    for r in q(f"DESCRIBE {tbl}"):
        name = (r[0] or "").strip()
        if not name or name.startswith("#"):
            break
        cols.append(name)
    return cols


def _exclusion_sql(tbl: str, codes: list, before_index: bool) -> str:
    """TRUE when patient row t has none of the excluded codes (before the index date if asked)."""
    if not codes:
        return ""
    lst = ", ".join(_sql_lit(c) for _, c in codes)
    when = " AND x.condition_date < x.index_date" if before_index else ""
    return (f"NOT EXISTS (SELECT 1 FROM {tbl} x WHERE x.patient_id = t.patient_id "
            f"AND x.condition_code IN ({lst}){when})")


# --- Definition and preview ---------------------------------------------------
# The ambiguous "out-of-range" terms (uncontrolled HbA1c, high LDL, ...) and their cut-offs live
# in criteria.CLINICAL_THRESHOLDS, with the candidate columns each is grounded against.

@dataclass
class CohortDefinition:
    """A reproducible cohort definition, stored with every built cohort."""
    condition_codes: list                 # [(vocab, code)], grounded in the data
    condition_col: str = "condition_code"
    condition_vocab_col: str = "condition_vocab"
    obs_measure_col: str = "hba1c_value"  # numeric measure column (grounded)
    obs_measure_label: str = ""           # human label, e.g. "Systolic BP (mmHg)"
    obs_op: str | None = None             # ">", ">=", ... or None if no measure criterion
    obs_value: float | None = None
    label: str = ""
    demographic_filters: list = field(default_factory=list)  # [Filter.to_dict()]
    exclude_codes: list = field(default_factory=list)       # [(vocab, code)]: patients with any are out
    exclude_before_index: bool = False                      # only diagnoses before the index date count
    output_delivery: str = "uc_table"     # uc_table | notebook | conversation (the user's choice)
    surfaced_decisions: list = field(default_factory=list)   # decision keys shown to the user

    def to_json(self) -> str:
        return json.dumps(self.__dict__)


@dataclass
class CohortPreview:
    grounded_codes: list = field(default_factory=list)   # codes found in the data
    missing_codes: list = field(default_factory=list)    # requested but absent
    ambiguity: dict | None = None                        # threshold options + N per option
    base_condition_n: int = 0                            # patients meeting the condition only
    total_patients: int = 0
    measure_col: str | None = None                       # grounded measure column
    demographics: list = field(default_factory=list)     # grounded Filter objects
    demographic_attrition: list = field(default_factory=list)  # [(label, N after this filter)]
    exclude_grounded: list = field(default_factory=list)  # exclusion codes found in the data
    exclude_missing: list = field(default_factory=list)   # exclusion codes not in the data (exclude no one)
    after_exclusion_n: int | None = None                  # N after the exclusion, on top of the condition
    unresolved: list = field(default_factory=list)       # criteria that could not be grounded


def preview_cohort(q: Q, table: str, condition_codes: list, intent_text: str = "",
                   measure_col: str | None = None, age_min=None, age_max=None,
                   sex=None, filters=None, exclude_codes=None,
                   exclude_before_index: bool = False) -> CohortPreview:
    """Ground the codes in the data and surface any threshold ambiguity with its N impact.

    condition_codes: [(vocab, code)] proposed from the user's words; only those present count.
    intent_text: the user's words, scanned for ambiguous terms.
    measure_col: explicit numeric column for an out-of-range term; otherwise grounded from the
        registry's candidate columns.
    age_min/age_max/sex/filters: grounded against the schema, ANDed into every N.
    exclude_codes: [(vocab, code)]; patients with any of them are left out (exclude_before_index:
        only diagnoses before the index date count). Codes not in the data exclude no one.

    Read-only: builds nothing.
    """
    catalog, schema, tbl = _split_fqn(table)
    total = int(q(f"SELECT COUNT(DISTINCT patient_id) FROM {tbl}")[0][0])
    available_cols = _table_columns(q, tbl)

    demographics, demo_unresolved = compile_demographics(
        available_cols, age_min=age_min, age_max=age_max, sex=sex, filters=filters)
    demo_pred = filters_predicate(demographics, alias="t")
    and_demo = f" AND {demo_pred}" if demo_pred else ""
    unresolved = list(demo_unresolved)

    # Which requested codes exist in the data? (no cohort is built on invented codes)
    present = {(r[0], r[1]) for r in q(
        f"SELECT DISTINCT condition_vocab, condition_code FROM {tbl} WHERE condition_code IS NOT NULL")}
    grounded = [c for c in condition_codes if tuple(c) in present]
    missing = [c for c in condition_codes if tuple(c) not in present]

    code_list = ", ".join(_sql_lit(code) for _, code in grounded) or "NULL"
    base_n = int(q(
        f"SELECT COUNT(DISTINCT patient_id) FROM {tbl} t "
        f"WHERE t.condition_code IN ({code_list}){and_demo}")[0][0])

    excl = list(exclude_codes or [])
    excl_grounded = [c for c in excl if tuple(c) in present]
    excl_missing = [c for c in excl if tuple(c) not in present]
    if exclude_before_index and "index_date" not in available_cols:
        unresolved.append("exclude_before_index needs an index date in the staged view.")
    excl_pred = _exclusion_sql(tbl, excl_grounded, exclude_before_index)
    and_demo = f"{and_demo} AND {excl_pred}" if excl_pred else and_demo
    after_excl = None
    if excl:
        after_excl = int(q(f"SELECT COUNT(DISTINCT patient_id) FROM {tbl} t "
                           f"WHERE t.condition_code IN ({code_list}){and_demo}")[0][0])

    ambiguity = None
    spec = detect_threshold_term(intent_text)
    mcol = ground_measure_column(available_cols, spec, explicit=measure_col)
    if spec is not None:
        if mcol is None:
            cand = ", ".join(f"`{c}`" for c in spec.measure_candidates)
            unresolved.append(
                f"'{spec.term}' ({spec.measure_label}) — no measure column found in the table "
                f"(looked for {cand}). Pass measure_col=<the column> to apply this cut-off.")
        else:
            opts = []
            for opt in spec.options:
                n = int(q(f"""SELECT COUNT(DISTINCT patient_id) FROM {tbl} t
                    WHERE t.condition_code IN ({code_list})
                      AND t.{mcol} {opt['op']} {opt['value']}{and_demo}""")[0][0])
                opts.append({**opt, "cohort_n": n})
            ambiguity = {"term": spec.term, "measure": spec.measure_label, "measure_col": mcol,
                         "options": opts}
    elif looks_like_threshold(intent_text) and measure_col is None:
        unresolved.append(
            "the request implies an out-of-range measure, but no registered cut-off matched and no "
            "measure_col was given. Ask the user for the measure column, cut-off and operator "
            "(e.g. measure_col='ldl', threshold_value=4.1, threshold_op='>=').")

    # Attrition: N as each grounded filter is added on top of the condition.
    demographic_attrition = []
    if demographics:
        applied = []
        for f in demographics:
            applied.append(f)
            pred = filters_predicate(applied, alias="t")
            n = int(q(f"SELECT COUNT(DISTINCT patient_id) FROM {tbl} t "
                      f"WHERE t.condition_code IN ({code_list}) AND {pred}"
                      + (f" AND {excl_pred}" if excl_pred else ""))[0][0])
            demographic_attrition.append((f.label, n))

    return CohortPreview(grounded_codes=grounded, missing_codes=missing, ambiguity=ambiguity,
                         base_condition_n=base_n, total_patients=total, measure_col=mcol,
                         demographics=demographics, demographic_attrition=demographic_attrition,
                         exclude_grounded=excl_grounded, exclude_missing=excl_missing,
                         after_exclusion_n=after_excl, unresolved=unresolved)


def format_preview(preview: CohortPreview) -> str:
    """Readout for the user to make their choices."""
    lines = ["## Cohort preview — confirm before building", ""]
    lines.append(f"**Codes grounded in the data:** {preview.grounded_codes}")
    if preview.missing_codes:
        lines.append(f"**Requested codes NOT found in the data (excluded):** {preview.missing_codes}")
    lines.append(f"**Patients meeting the condition criteria:** {preview.base_condition_n} "
                 f"of {preview.total_patients}")
    lines.append("")
    if preview.after_exclusion_n is not None:
        lines.append(f"**Excluded: patients with {preview.exclude_grounded}** → N = **{preview.after_exclusion_n}**")
        if preview.exclude_missing:
            lines.append(f"**Exclusion codes not in the data (they exclude no one):** {preview.exclude_missing}")
        lines.append("")
    if preview.demographics:
        lines.append("**Demographic / attribute filters** (cumulative N after each):")
        for label, n in preview.demographic_attrition:
            lines.append(f"  - {label} → N = **{n}**")
        lines.append("")
    if preview.unresolved:
        lines.append("**Could not ground these criteria (they were NOT dropped; ask the user):**")
        for u in preview.unresolved:
            lines.append(f"  - {u}")
        lines.append("")
    if preview.ambiguity:
        a = preview.ambiguity
        lines.append(f"**Ambiguous criterion — '{a['term']}' ({a['measure']}) has more than one "
                     f"standard definition. The user chooses (or gives their own cut-off):**")
        for i, opt in enumerate(a["options"], 1):
            lines.append(f"  {i}. {opt['label']} → cohort N = **{opt['cohort_n']}**")
        lines.append("")
        lines.append("Ask the user for the cut-off and operator, then build with them.")
    return "\n".join(lines)


# --- Build + verify -----------------------------------------------------------

@dataclass
class CohortResult:
    cohort_table: str
    n_patients: int
    definition_json: str
    verified: bool
    verification_note: str
    delivery_mode: str = "uc_table"                     # uc_table | notebook | conversation
    notebook_source: str = ""                           # generated notebook (delivery=notebook)
    inline_members: list = field(default_factory=list)  # sample ids (delivery=conversation)


def build_cohort(q: Q, table: str, definition: CohortDefinition,
                 cohort_table: str | None = None, intent_text: str = "") -> CohortResult:
    """Build the cohort and VERIFY its membership matches the definition exactly.

    output_delivery (on the definition):
      - uc_table    : create the cohort table and verify it (the default).
      - notebook    : the uc_table build, plus a re-runnable notebook that reproduces it.
      - conversation: count the qualifying patients and show a sample; persist nothing.
    """
    catalog, schema, tbl = _split_fqn(table)
    cohort_table = cohort_table or f"{tbl}_cohort"
    delivery = normalize_delivery(definition.output_delivery)

    code_list = ", ".join(_sql_lit(code) for _, code in definition.condition_codes) or "NULL"
    where = f"t.{definition.condition_col} IN ({code_list})"
    if definition.obs_op and definition.obs_value is not None:
        where += f" AND t.{definition.obs_measure_col} {definition.obs_op} {definition.obs_value}"
    demo_filters = [Filter.from_dict(d) for d in (definition.demographic_filters or [])]
    demo_pred = filters_predicate(demo_filters, alias="t")
    if demo_pred:
        where += f" AND {demo_pred}"
    excl_pred = _exclusion_sql(tbl, definition.exclude_codes, definition.exclude_before_index)
    if excl_pred:
        where += f" AND {excl_pred}"

    # The qualifying set, used to verify the table with a query different from the one that built it.
    qualifying = f"SELECT DISTINCT t.patient_id FROM {tbl} t WHERE {where}"

    if delivery == "conversation":
        n = int(q(f"SELECT COUNT(*) FROM ({qualifying})")[0][0])
        sample = [r[0] for r in q(f"SELECT patient_id FROM ({qualifying}) ORDER BY patient_id LIMIT 25")]
        return CohortResult(
            cohort_table="(conversation — not saved)", n_patients=n,
            definition_json=definition.to_json(), verified=True,
            verification_note=(f"Counted over the source: {n} patient(s) match the definition. "
                               "Nothing saved (output_delivery=conversation)."),
            delivery_mode="conversation", inline_members=sample)

    guard = output_problem(cohort_table, f"{catalog}.{schema}")
    if guard:
        return CohortResult(cohort_table=cohort_table, n_patients=0, definition_json=definition.to_json(),
                            verified=False, verification_note=guard, delivery_mode=delivery)
    q(f"CREATE OR REPLACE TABLE {cohort_table} AS "
      f"SELECT t.patient_id FROM {tbl} t WHERE {where} GROUP BY t.patient_id")
    n = int(q(f"SELECT COUNT(*) FROM {cohort_table}")[0][0])

    # Both set differences must be empty: members that do not qualify (false positives) and
    # qualifying patients missing from the table (false negatives). Comparing counts alone
    # would hide one of each cancelling out.
    false_positives = int(q(f"""SELECT COUNT(*) FROM {cohort_table} c
        WHERE c.patient_id NOT IN ({qualifying})""")[0][0])
    false_negatives = int(q(f"""SELECT COUNT(*) FROM ({qualifying}) g
        WHERE g.patient_id NOT IN (SELECT patient_id FROM {cohort_table})""")[0][0])
    verified = false_positives == 0 and false_negatives == 0
    note = (f"Verified: all {n} members satisfy the definition and no qualifying patient is "
            f"missing (0 false positives, 0 false negatives)."
            if verified else
            f"MISMATCH: {false_positives} member(s) do not satisfy the definition, "
            f"{false_negatives} qualifying patient(s) missing from the table.")

    notebook_source = ""
    if delivery == "notebook":
        notebook_source = cohort_notebook_source(table, definition.to_json(), cohort_table, intent_text)

    return CohortResult(cohort_table=f"{catalog}.{schema}.{cohort_table}", n_patients=n,
                        definition_json=definition.to_json(), verified=verified,
                        verification_note=note, delivery_mode=delivery,
                        notebook_source=notebook_source)


def format_result(res: CohortResult) -> str:
    if res.delivery_mode == "conversation":
        header = "## Cohort counted (conversation only — not saved)"
        loc = "**Delivery:** conversation only — nothing was written to Unity Catalog."
    elif res.delivery_mode == "notebook":
        header = "## Cohort built and verified (+ reproducible notebook)"
        loc = f"**Table:** `{res.cohort_table}`  •  **Delivery:** a re-runnable notebook (below)."
    else:
        header = "## Cohort built and verified"
        loc = f"**Table:** `{res.cohort_table}`"
    lines = [header, "", loc, f"**Patients:** {res.n_patients}", f"**{res.verification_note}**"]
    if res.delivery_mode == "conversation" and res.inline_members:
        more = "" if res.n_patients <= len(res.inline_members) else f" (showing {len(res.inline_members)})"
        lines.append(f"**Members{more}:** {', '.join(res.inline_members)}")
    lines.append(f"**Reproducible definition:** `{res.definition_json}`")
    if res.delivery_mode == "notebook" and res.notebook_source:
        lines += ["", "**Generated notebook (save as a `.py` and import, or run in the workspace):**",
                  "```python", res.notebook_source.rstrip(), "```"]
    return "\n".join(lines)


# --- Single entrypoint (the confirm gate is in the return value) ---------------

def run_cohort(table: str, intent_text: str, condition_codes: list,
               threshold_value: float | None = None, threshold_op: str | None = None,
               cohort_table: str | None = None, output_delivery: str | None = None,
               measure_col: str | None = None, age_min=None, age_max=None,
               sex=None, filters: list | None = None,
               exclude_codes: list | None = None, exclude_before_index: bool = False,
               profile: str | None = None, warehouse_id: str | None = None) -> str:
    """If a criterion cannot be grounded, or the request has an ambiguous threshold and no
    threshold_value was given, this BUILDS NOTHING and returns the preview with the choices.
    Otherwise it builds and verifies the cohort.

    threshold_value / threshold_op: only after the user has chosen. The listed options are
        suggestions; the user may give any value and operator.
    measure_col: explicit numeric column, for a measure the registry does not know.
    age_min/age_max/sex/filters: grounded criteria; `filters` is [{column, op, value[, label]}].
    """
    catalog, schema, _ = _split_fqn(table)
    normalize_delivery(output_delivery)   # fail fast on a bad delivery choice
    q = Q(catalog, schema, profile=profile, warehouse_id=warehouse_id)

    preview = preview_cohort(q, table, condition_codes, intent_text=intent_text,
                             measure_col=measure_col, age_min=age_min, age_max=age_max,
                             sex=sex, filters=filters, exclude_codes=exclude_codes,
                             exclude_before_index=exclude_before_index)
    decision_appendix = format_decisions(cohort_decisions())

    if preview.unresolved:
        return (format_preview(preview) +
                "\n\n**STOP: one or more criteria could not be grounded (listed above) and were NOT "
                "applied. Ask the user for the missing column / cut-off, then call again.**")

    if preview.ambiguity and threshold_value is None:
        return (format_preview(preview) + decision_appendix +
                "\n\n**STOP: do not pick a threshold yourself. Ask the user, then call again with "
                "their threshold_value and threshold_op.**")

    # The operator is part of the user's choice (">8.0" and ">=9.0" differ in both): never
    # default it. If only a value was given, take the operator from the one option it matches.
    op, val = threshold_op, threshold_value
    if preview.ambiguity and threshold_value is not None and op is None:
        matching = [o for o in preview.ambiguity["options"] if o["value"] == threshold_value]
        if len(matching) == 1:
            op = matching[0]["op"]
        else:
            return (format_preview(preview) +
                    f"\n\n**STOP: threshold_value={threshold_value} does not match exactly one option "
                    "above and no threshold_op was given. Ask the user for the operator too.**")

    surfaced = sorted(surfaced_keys(has_ambiguity=preview.ambiguity is not None))
    definition = CohortDefinition(condition_codes=preview.grounded_codes,
                                  obs_measure_col=preview.measure_col or CohortDefinition.obs_measure_col,
                                  obs_measure_label=preview.ambiguity["measure"] if preview.ambiguity else "",
                                  obs_op=op, obs_value=val, label=intent_text[:80],
                                  demographic_filters=[f.to_dict() for f in preview.demographics],
                                  exclude_codes=preview.exclude_grounded,
                                  exclude_before_index=exclude_before_index,
                                  output_delivery=normalize_delivery(output_delivery),
                                  surfaced_decisions=surfaced)
    res = build_cohort(q, table, definition, cohort_table=cohort_table, intent_text=intent_text)
    warn = f"\n**Excluded codes not present in the data: {preview.missing_codes}**" if preview.missing_codes else ""
    return format_result(res) + warn


# --- Two explicitly named entrypoints (preferred over run_cohort) --------------
# A reviewer that sees only the call cannot tell preview from build when both share one name.
# preview_cohort_options is read-only and takes no threshold; build_confirmed_cohort needs one.

def preview_cohort_options(table: str, intent_text: str, condition_codes: list,
                           measure_col: str | None = None, age_min=None, age_max=None,
                           sex=None, filters: list | None = None,
                           exclude_codes: list | None = None, exclude_before_index: bool = False,
               profile: str | None = None, warehouse_id: str | None = None) -> str:
    """READ-ONLY. Grounds the codes in the data and returns the real cohort size of each option
    for any ambiguous threshold, plus attrition. Show the output to the user and get their
    choices before build_confirmed_cohort."""
    catalog, schema, _ = _split_fqn(table)
    q = Q(catalog, schema, profile=profile, warehouse_id=warehouse_id)
    preview = preview_cohort(q, table, condition_codes, intent_text=intent_text,
                             measure_col=measure_col, age_min=age_min, age_max=age_max,
                             sex=sex, filters=filters, exclude_codes=exclude_codes,
                             exclude_before_index=exclude_before_index)
    out = format_preview(preview) + format_decisions(cohort_decisions())
    if not preview.ambiguity:
        out += ("\n\n(No ambiguous threshold detected. After the user confirms, call "
                "build_confirmed_cohort with their delivery choice.)")
    return out


def build_confirmed_cohort(table: str, intent_text: str, condition_codes: list,
                           threshold_value: float | None = None, threshold_op: str | None = None,
                           cohort_table: str | None = None, output_delivery: str | None = None,
                           measure_col: str | None = None, age_min=None, age_max=None,
                           sex=None, filters: list | None = None,
                           exclude_codes: list | None = None, exclude_before_index: bool = False,
               profile: str | None = None, warehouse_id: str | None = None) -> str:
    """Build and verify the cohort with the choices the USER has already made, after
    preview_cohort_options. threshold_value is required when the preview showed an ambiguous
    threshold; threshold_op is taken from the chosen option if omitted. Delegates to run_cohort."""
    return run_cohort(table, intent_text, condition_codes,
                      threshold_value=threshold_value, threshold_op=threshold_op,
                      cohort_table=cohort_table, output_delivery=output_delivery,
                      measure_col=measure_col, age_min=age_min, age_max=age_max,
                      sex=sex, filters=filters, exclude_codes=exclude_codes,
                      exclude_before_index=exclude_before_index,
                      profile=profile, warehouse_id=warehouse_id)


# --- Step 0: map any dataset onto the input shape -------------------------------

def describe_source_tables(tables: list, profile: str | None = None,
                           warehouse_id: str | None = None, max_values: int = 30) -> str:
    """READ-ONLY. Each table's columns and row count, so the agent can PROPOSE a mapping. Short
    text columns also show up to `max_values` distinct values, so condition labels and lab test
    names come from the data, never guessed."""
    from mapping import _tbl
    if not tables:
        return "No tables given."
    catalog, schema, _ = _split_fqn(_tbl(tables[0]))
    q = Q(catalog, schema, profile=profile, warehouse_id=warehouse_id)
    out = []
    for t in tables:
        _tbl(t)
        n = int(q(f"SELECT COUNT(*) FROM {t}")[0][0])
        out.append(f"### `{t}` ({n:,} rows)")
        for r in q(f"DESCRIBE {t}"):
            name, dtype = (r[0] or "").strip(), (r[1] or "").strip()
            if not name or name.startswith("#"):
                break
            line = f"- `{name}` {dtype}"
            if dtype.lower() == "string":
                vals = [v[0] for v in q(f"SELECT DISTINCT `{name}` FROM {t} WHERE `{name}` IS NOT NULL "
                                        f"LIMIT {max_values + 1}")]
                if len(vals) <= max_values:
                    line += ": " + ", ".join(repr(v) for v in vals)
                else:
                    line += f" (more than {max_values} distinct values)"
            out.append(line)
    out.append("\nPropose a mapping from these columns, then call check_data_mapping.")
    return "\n".join(out)


def check_data_mapping(mapping: dict, profile: str | None = None,
                       warehouse_id: str | None = None) -> str:
    """READ-ONLY. Check a mapping against the tables and return the plain-English summary to SHOW
    THE USER (they confirm or correct it)."""
    from mapping import validate_mapping, required_columns, describe_mapping
    problems = validate_mapping(mapping)
    if not problems:
        tables = list(required_columns(mapping))
        catalog, schema, _ = _split_fqn(tables[0])
        q = Q(catalog, schema, profile=profile, warehouse_id=warehouse_id)
        cols = {}
        for t in tables:
            try:
                cols[t] = _table_columns(q, t)
            except RuntimeError:
                cols[t] = []
        problems = validate_mapping(mapping, cols)
    if problems:
        return "Mapping NOT valid — fix and check again:\n" + "\n".join(f"- {p}" for p in problems)
    return ("Proposed data mapping (show this to the user and ask them to confirm or correct it):\n"
            + describe_mapping(mapping)
            + "\n\nAfter the user confirms, call stage_mapped_view with the same mapping.")


def stage_mapped_view(mapping: dict, view_name: str, profile: str | None = None,
                      warehouse_id: str | None = None) -> str:
    """Create the input VIEW (no data copied) from a mapping the USER HAS CONFIRMED. Pass the view
    name as `table` to preview_cohort_options / build_confirmed_cohort. Condition labels keep the
    data's own values (vocab 'LOCAL'), so ground them as ('LOCAL', '<label>')."""
    from mapping import build_view_sql, describe_mapping
    check = check_data_mapping(mapping, profile=profile, warehouse_id=warehouse_id)
    if check.startswith("Mapping NOT valid"):
        return check
    catalog, schema, _ = _split_fqn(view_name)
    guard = output_problem(view_name, f"{catalog}.{schema}")
    if guard:
        return guard
    sql = build_view_sql(mapping, view_name)
    q = Q(catalog, schema, profile=profile, warehouse_id=warehouse_id)
    q(sql)
    n = int(q(f"SELECT COUNT(DISTINCT patient_id) FROM {view_name}")[0][0])
    return (f"Created view `{view_name}` ({n:,} patients).\n{describe_mapping(mapping)}\n\n"
            f"SQL (kept with the definition for reproducibility):\n```sql\n{sql}\n```")
