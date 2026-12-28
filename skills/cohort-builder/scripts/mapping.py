"""Map ANY dataset onto the one-table input the cohort entrypoints expect.

PURE-PYTHON (no Databricks SDK), like criteria.py and interactions.py, so it is unit-testable
offline. cohort_run.stage_mapped_view() checks the mapped columns against the live tables and
executes the SQL this module generates.

Why: preview_cohort_options / build_confirmed_cohort read ONE table with `patient_id`,
`condition_vocab`, `condition_code` and one numeric column per measure. Real datasets rarely
look like that (separate patient, condition and lab tables; labs in long format; condition
NAMES instead of ICD codes). Without a mapping step the agent reshapes the data by hand and
invents codes to fit (e.g. labelling every "diabetes" row as ICD-10 E11.9). This module instead:

  - takes a MAPPING of the user's own tables/columns to roles (patient, condition, measure, ...),
  - keeps the data's OWN condition labels (vocab 'LOCAL' unless a vocabulary column is mapped),
  - aggregates long-format lab rows into one value per patient (mean/max/min/latest/count),
    optionally inside a window around an index date,
  - leaves a measure NULL when a patient has no reading (so the patient FAILS any threshold on
    it — missing is never treated as 0),
  - emits a CREATE VIEW (no data copied) plus a plain-English summary to show the user.

Mapping shape (all table names fully qualified catalog.schema.table):

    {
      "patients":   {"table": ..., "patient_id": ..., "birth_date": ..., "sex": ...,
                     "attributes": [extra columns to carry, e.g. "region"]},
      "index":      {"table": ..., "patient_id": ..., "date": ...},              # optional
      "conditions": {"table": ..., "patient_id": ..., "code": ...,
                     "vocab": <column> | None, "date": <column> | None},       # optional
      "measures":   [{"name": "hba1c_value", "table": ..., "patient_id": ...,
                      "value": ..., "date": <column> | None,
                      "test_col": <column> | None, "test_value": <label> | None,
                      "aggregation": "mean", "window_days": [-365, -1] | None}],  # optional
    }
"""

from __future__ import annotations

import re

from criteria import sql_lit

AGGREGATIONS = {"mean": "AVG", "max": "MAX", "min": "MIN", "count": "COUNT", "latest": None}
LOCAL_VOCAB = "LOCAL"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FQN = re.compile(r"^[A-Za-z_][\w]*\.[A-Za-z_][\w]*\.[A-Za-z_][\w]*$")


def _col(name: str) -> str:
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError(f"Not a plain column name: {name!r}")
    return name


def _tbl(name: str) -> str:
    if not isinstance(name, str) or not _FQN.match(name):
        raise ValueError(f"Expected catalog.schema.table, got: {name!r}")
    return name


def required_columns(mapping: dict) -> dict:
    """{table: set(columns)} every mapped column, so the caller can check them against the schema."""
    need: dict = {}

    def add(tbl, *cols):
        need.setdefault(tbl, set()).update(c for c in cols if c)

    p = mapping["patients"]
    add(p["table"], p["patient_id"], p.get("birth_date"), p.get("sex"), *p.get("attributes", []))
    if mapping.get("index"):
        i = mapping["index"]
        add(i["table"], i["patient_id"], i["date"])
    if mapping.get("conditions"):
        c = mapping["conditions"]
        add(c["table"], c["patient_id"], c["code"], c.get("vocab"), c.get("date"))
    for m in mapping.get("measures", []):
        add(m["table"], m["patient_id"], m["value"], m.get("date"), m.get("test_col"))
    return need


def validate_mapping(mapping: dict, columns_by_table: dict | None = None) -> list:
    """Return a list of problems (empty = OK). columns_by_table: {table: [columns]} from the schema."""
    problems = []
    if not mapping.get("patients"):
        return ["A 'patients' table is required (one row per patient)."]
    names = set()
    for m in mapping.get("measures", []):
        name = m.get("name", "")
        if not _IDENT.match(name or ""):
            problems.append(f"Measure name {name!r} must be a plain column name (e.g. hba1c_value).")
        if name in names:
            problems.append(f"Measure name {name!r} is used twice.")
        names.add(name)
        agg = m.get("aggregation")
        if agg not in AGGREGATIONS:
            problems.append(f"Measure {name!r}: aggregation must be one of {sorted(AGGREGATIONS)} "
                            f"(ask the user; never assume).")
        if bool(m.get("test_col")) != bool(m.get("test_value")):
            problems.append(f"Measure {name!r}: give both test_col and test_value, or neither.")
        win = m.get("window_days")
        if win is not None:
            if not mapping.get("index"):
                problems.append(f"Measure {name!r}: a window needs an 'index' date mapping.")
            if not m.get("date"):
                problems.append(f"Measure {name!r}: a window needs the measure's date column.")
            if not (isinstance(win, (list, tuple)) and len(win) == 2 and win[0] <= win[1]):
                problems.append(f"Measure {name!r}: window_days must be [from, to] with from <= to.")
        if (agg == "latest") and not m.get("date"):
            problems.append(f"Measure {name!r}: 'latest' needs the measure's date column.")
    try:
        need = required_columns(mapping)
        for tbl, cols in need.items():
            _tbl(tbl)
            for col in cols:
                _col(col)
    except (KeyError, ValueError) as e:
        problems.append(f"Mapping incomplete or invalid: {e}")
        return problems
    if columns_by_table is not None:
        for tbl, cols in need.items():
            have = {c.lower() for c in columns_by_table.get(tbl, [])}
            if not have:
                problems.append(f"Table {tbl} not found or has no columns.")
                continue
            missing = sorted(c for c in cols if c.lower() not in have)
            if missing:
                problems.append(f"Table {tbl} has no column(s): {', '.join(missing)}.")
    return problems


def _index_subquery(index: dict) -> str:
    """One row per patient: their earliest index date (an index table may list a patient
    more than once, which would otherwise duplicate rows and readings)."""
    return (f"SELECT {_col(index['patient_id'])} AS patient_id, MIN({_col(index['date'])}) AS index_date "
            f"FROM {_tbl(index['table'])} GROUP BY {_col(index['patient_id'])}")


def _measure_subquery(m: dict, index: dict | None) -> str:
    name, tbl = _col(m["name"]), _tbl(m["table"])
    pid, val = _col(m["patient_id"]), _col(m["value"])
    where = []
    if m.get("test_col"):
        where.append(f"r.{_col(m['test_col'])} = {sql_lit(m['test_value'])}")
    join = ""
    if m.get("window_days") is not None:
        lo, hi = int(m["window_days"][0]), int(m["window_days"][1])
        join = f" JOIN ({_index_subquery(index)}) x ON r.{pid} = x.patient_id"
        d, xd = f"r.{_col(m['date'])}", "x.index_date"
        where.append(f"datediff({d}, {xd}) BETWEEN {lo} AND {hi}")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    if m["aggregation"] == "latest":
        agg = f"max_by(r.{val}, r.{_col(m['date'])})"
    else:
        agg = f"{AGGREGATIONS[m['aggregation']]}(r.{val})"
    return (f"SELECT r.{pid} AS patient_id, {agg} AS {name} "
            f"FROM {tbl} r{join}{where_sql} GROUP BY r.{pid}")


def build_view_sql(mapping: dict, view_name: str) -> str:
    """CREATE OR REPLACE VIEW joining the mapped tables into the one-table input shape."""
    problems = validate_mapping(mapping)
    if problems:
        raise ValueError("Mapping problems: " + " ".join(problems))
    _tbl(view_name)
    p = mapping["patients"]
    pid = _col(p["patient_id"])
    select = [f"p.{pid} AS patient_id"]
    if p.get("birth_date"):
        select.append(f"p.{_col(p['birth_date'])} AS birth_date")
    if p.get("sex"):
        select.append(f"p.{_col(p['sex'])} AS sex")
    for a in p.get("attributes", []):
        select.append(f"p.{_col(a)}")
    joins = []
    index = mapping.get("index")
    if index:
        select.append("x.index_date AS index_date")
        joins.append(f"LEFT JOIN ({_index_subquery(index)}) x ON p.{pid} = x.patient_id")
    c = mapping.get("conditions")
    if c:
        vocab = f"c.{_col(c['vocab'])}" if c.get("vocab") else sql_lit(LOCAL_VOCAB)
        select += [f"CAST({vocab} AS STRING) AS condition_vocab",
                   f"CAST(c.{_col(c['code'])} AS STRING) AS condition_code"]
        if c.get("date"):
            select.append(f"c.{_col(c['date'])} AS condition_date")
        joins.append(f"LEFT JOIN {_tbl(c['table'])} c ON p.{pid} = c.{_col(c['patient_id'])}")
    else:
        select += ["CAST(NULL AS STRING) AS condition_vocab", "CAST(NULL AS STRING) AS condition_code"]
    for k, m in enumerate(mapping.get("measures", [])):
        alias = f"m{k}"
        col = f"{alias}.{_col(m['name'])}"
        # no readings is a count of 0, not missing
        select.append(f"COALESCE({col}, 0) AS {_col(m['name'])}" if m["aggregation"] == "count" else col)
        joins.append(f"LEFT JOIN ({_measure_subquery(m, index)}) {alias} ON p.{pid} = {alias}.patient_id")
    body = ",\n       ".join(select)
    return (f"CREATE OR REPLACE VIEW {view_name} AS\nSELECT {body}\nFROM {_tbl(p['table'])} p\n"
            + "\n".join(joins))


def describe_mapping(mapping: dict) -> str:
    """Plain-English summary to SHOW THE USER before staging (they confirm or correct it)."""
    p = mapping["patients"]
    lines = [f"- Patients: `{p['table']}` (id `{p['patient_id']}`"
             + (f", birth date `{p['birth_date']}`" if p.get("birth_date") else "")
             + (f", sex `{p['sex']}`" if p.get("sex") else "") + ")"]
    if mapping.get("index"):
        i = mapping["index"]
        lines.append(f"- Index date: `{i['table']}.{i['date']}` (patients not in this table have no index date)")
    if mapping.get("conditions"):
        c = mapping["conditions"]
        vocab = f"vocabulary from `{c['vocab']}`" if c.get("vocab") else \
            f"the data's own labels (vocab '{LOCAL_VOCAB}', no codes invented)"
        lines.append(f"- Conditions: `{c['table']}.{c['code']}`, {vocab}")
    for m in mapping.get("measures", []):
        test = f" where `{m['test_col']}` = '{m['test_value']}'" if m.get("test_col") else ""
        win = (f", days {m['window_days'][0]} to {m['window_days'][1]} around the index date"
               if m.get("window_days") is not None else ", all readings")
        lines.append(f"- Measure `{m['name']}`: {m['aggregation']} of `{m['table']}.{m['value']}`"
                     f"{test}{win}; no reading = fails the criterion (never 0)")
    return "\n".join(lines)
