---
name: cohort-builder
description: >-
  Cohort builder for structured clinical data in ANY layout (patient, condition, lab and
  medication tables, long or wide, codes or plain labels) and optional free-text notes. Turns a
  natural-language patient-population description, e.g. "type 2 diabetics with uncontrolled
  HbA1c", "how many patients qualify for X", into a defensible, reproducible,
  feasibility-checked cohort. Maps the user's own tables and columns first, grounds codes and
  labels in the data (none invented), surfaces every ambiguous choice (threshold, operator,
  aggregation, time window, code/note combine) for the user to pick, reports N and attrition
  before building, builds only on an explicit yes, and verifies membership (0 FP / 0 FN). Run
  by calling the vetted entrypoints in scripts/cohort_run.py, never hand-written cohort SQL.
  For comparing outcomes between groups use rwe-cohortstudy. For PHI de-identification use
  phi-deidentifier.
category: Clinical
summary: Build a reproducible, feasibility-checked patient cohort from any structured clinical dataset (plus optional notes).
version: 1.1.0
author: Zachary Phillips
license: Databricks License
---

# HLS Clinical Cohort Builder

> **MODIFIED TEST BUILD (Dec 2026, Shane Lee). Structured data only.**
> The free-text notes path and the literature step are removed for this test
> (`scripts/literature.py`, `references/freetext_notes.md` and
> `references/mcp_literature_servers.md` are not present). Do **not** pass `notes_table` or
> `documents_source`; always `include_literature=False` (a `build_confirmed_cohort` argument only).
> v1.1.0 adds the data-mapping step (Step 1) and the Workflow / Guardrails below.

## Overview

Turns an analyst's description of a patient population into a cohort they can defend and
rerun. It first **maps the user's own tables and columns** onto the roles the builder needs, so
it works on any dataset without reshaping data by hand or inventing codes. It then grounds the
criteria in what is actually in the data, surfaces every ambiguous choice with its real patient
count, and only builds after the user confirms. The output is a cohort table of `patient_id`s,
a machine-readable definition (mapping SQL, codes or labels, thresholds, windows) and a
verification line confirming membership matches the definition exactly.

The agent **calls the entrypoints in `scripts/cohort_run.py` and reports their output**. It does
not hand-write cohort SQL and does not make clinical or definitional choices itself.

## When to Use

- "Build a cohort of type 2 diabetics with uncontrolled HbA1c."
- "How many patients would qualify for a heart-failure readmission study?" (feasibility N)
- "Hypertensives with uncontrolled BP", "high LDL", "stage 3+ CKD by eGFR" (any registered
  measure; for an unregistered one pass `measure_col` + `threshold_value` + `threshold_op`).
- "Women 65+ with heart failure", "adults 18–64 in these regions" (age, sex, any attribute).
- "My data is in separate patient / condition / lab tables" or "conditions are names, not
  ICD codes" (the mapping step handles this).
- "Is this cohort feasible, or is N too small?" (attrition + minimum-N heuristics)

## Prerequisites

- **Python-enabled compute (serverless or a cluster), not a SQL-only warehouse.** The
  entrypoints are Python; they run the generated SQL on a warehouse for you (auto-selected, or
  `warehouse_id=`). Auth is ambient in the workspace, or a CLI `profile=` locally.
- **Inputs**: one or more Unity Catalog tables with a patient identifier. Any layout: the
  mapping step joins them.

## Quick Start

```python
import sys
sys.path.append('<this-skill-dir>/scripts')   # the scripts/ folder next to this SKILL.md
from cohort_run import (describe_source_tables, check_data_mapping, stage_mapped_view,
                        preview_cohort_options, build_confirmed_cohort)

# 1. READ-ONLY: see the user's tables (columns + the labels actually in the data).
print(describe_source_tables(["cat.sch.patients", "cat.sch.conditions", "cat.sch.labs"]))
# 2. READ-ONLY: propose a mapping, show the summary, get the user's OK.
print(check_data_mapping(mapping))
# 3. After the user confirms the mapping: create the input view (no data copied).
print(stage_mapped_view(mapping, "cat.sch.cohort_input"))
# 4. READ-ONLY preview: N per option + attrition. Show it, get the user's choices.
print(preview_cohort_options("cat.sch.cohort_input", intent_text="<user's exact words>",
                             condition_codes=[("LOCAL", "diabetes")]))
# 5. Only after an explicit yes: build + verify.
print(build_confirmed_cohort("cat.sch.cohort_input", intent_text="<same words>",
                            condition_codes=[("LOCAL", "diabetes")],
                            threshold_value=8.0, threshold_op=">"))   # the user's choice
```

## Workflow

1. **Map the data.** `describe_source_tables` → propose a mapping of the user's tables and
   columns (patient, index date, condition, each measure) → `check_data_mapping` → show the
   summary and ask the user to confirm or correct it.
2. **Restate the cohort in plain words** (population, every criterion, time windows, index
   date) and list each choice still open.
3. **Ask every open choice**: cut-off *and* operator, how repeated readings combine (mean, max,
   min, latest), the time window, age bounds, delivery. One question at a time is fine.
4. **Stage the input view** with `stage_mapped_view` (after the mapping is confirmed).
5. **Preview (read-only).** `preview_cohort_options` grounds codes/labels in the data and
   returns N per option and per-criterion attrition. Show it.
6. **Confirm.** Show the final definition and its N. Build only on an explicit yes.
7. **Build + verify.** `build_confirmed_cohort` materializes the cohort and checks 0 FP / 0 FN.
8. **Report** from the tool output: N, attrition, patients excluded for missing data, the
   definition JSON and the mapping SQL.

## Guardrails

1. **Execute, do not reimplement.** Call the entrypoints; never hand-write cohort SQL or reshape
   the data yourself. The mapping step exists so you never have to. If an entrypoint or tool
   fails (error, sign-in/token error, timeout), stop and tell the user; never fall back to
   building or checking the cohort with your own SQL.
2. **Never invent codes or relabel data to fit.** If the data stores condition names, use them
   (`("LOCAL", "<label exactly as in the data>")`). Never map a label to an ICD/LOINC code the
   data does not contain.
3. **Ask fresh every time.** Do not reuse a definition, threshold or design from memory or an
   earlier chat unless the user says to in this conversation.
4. **Never choose for the user.** Threshold, operator, aggregation, window, combine mode and
   delivery are the user's. A skipped, timed-out or "you decide" answer is not a choice: ask
   again, or stop.
5. **Build only on an explicit yes** after the user has seen the final definition and its N.
6. **Too small is the user's call.** If N is below the minimum, say so and offer options (another
   listed cut-off, drop the criterion, or stop). Do not loosen or swap a criterion yourself, and
   never invent a cut-off that is not in `references/clinical_thresholds.md` or given by the user.
7. **Missing is not zero.** A patient with no reading fails that criterion. Report how many were
   excluded for missing data; never fill gaps with 0 or a default.
8. **Report numbers from the tool output only.** Copy N, attrition and labels exactly; do not
   restate or relabel them from memory.
9. **Reproducibility over convenience.** Always hand over the definition JSON and the mapping
   SQL, never just a list of patient IDs.
10. **Respect PHI governance.** The cohort inherits Unity Catalog access controls; run
    `phi-deidentifier` before sharing raw-PHI output with analysts. Never fabricate a citation.

## Troubleshooting

| Problem | Likely cause | Fix |
|---|---|---|
| `check_data_mapping` says a column is missing | Wrong table or column name in the mapping | Re-run `describe_source_tables`; use names exactly as listed |
| Preview drops a condition code | The code/label is not in the data | Expected (grounding). Use the label exactly as `describe_source_tables` shows it, with vocab `LOCAL` |
| N far smaller than expected | Strict cut-off, narrow window, or many patients with no reading | Show the attrition; ask the user whether to change the cut-off, window or aggregation |
| Patients without an index date drop out | Measure window is relative to an index date they don't have | Expected. Tell the user; they decide whether to use all readings instead |
| It refuses to build and returns a choice prompt | An ambiguous threshold was not chosen | The gate working. Show the options + N, get the user's choice |
| Entrypoint fails on a SQL warehouse | The entrypoints are Python | Switch to serverless (Python) compute |

---

## Step details

### Step 1 — Map the data

`describe_source_tables(tables)` lists every column with its type, and for short text columns
the distinct values actually present (condition names, lab test names). Build the mapping from
those, not from assumptions:

```python
mapping = {
  "patients":   {"table": "cat.sch.master_patient", "patient_id": "patient_id",
                 "birth_date": "date_of_birth", "sex": "gender"},
  "index":      {"table": "cat.sch.program_members", "patient_id": "patient_id",
                 "date": "enrollment_date"},                       # optional
  "conditions": {"table": "cat.sch.chronic_conditions", "patient_id": "patient_id",
                 "code": "condition_name"},                        # vocab omitted -> 'LOCAL'
  "measures":   [{"name": "hba1c_value", "table": "cat.sch.lab_results",
                  "patient_id": "patient_id", "value": "value", "date": "test_date",
                  "test_col": "test_name", "test_value": "HbA1c",  # long-format labs
                  "aggregation": "mean",                           # the USER's choice
                  "window_days": [-365, -1]}],                     # the USER's choice
}
```

- Name each measure after a column in `references/clinical_thresholds.md` (e.g. `hba1c_value`,
  `systolic_bp`, `ldl`, `egfr`) so the threshold registry grounds it; otherwise pass `measure_col`.
- `aggregation` (mean, max, min, latest, count) and `window_days` are definitional choices:
  ask, never assume. A window needs an index date; patients without one get no value.
- `stage_mapped_view` creates a **view** (no data copied) and returns its SQL, which is pinned
  with the definition.

### Steps 5–7 — Preview, confirm, build

The preview grounds the condition codes/labels against the view (absent ones are dropped and
listed), scans the user's words for ambiguous terms ("uncontrolled", "high") and returns each
standard cut-off with its real N, plus attrition per criterion. After the user picks and says
yes, the build materializes `<table>_cohort` and re-checks membership with anti-joins.

```text
1. >7.0% (above the usual target)  → cohort N = <n1>
2. >8.0% (poorly controlled)       → cohort N = <n2>
Feasibility: warn when N < 100, hard-warn when N < 20.
```

## Key Parameters

| Parameter | Default | Options | Effect |
|---|---|---|---|
| `mapping` | — | see Step 1 | The user's tables/columns mapped to roles. Confirmed by the user before staging. |
| `table` | — (required) | `catalog.schema.table` | The staged view (or an already one-table source). |
| `intent_text` | — (required) | the user's words | Scanned for ambiguous terms that trigger the choice gate. |
| `condition_codes` | — (required) | `[(vocab, code)]` | Grounded against the data. Use `("LOCAL", label)` for label data. |
| `threshold_value` / `threshold_op` | — (build) | number / `> >= < <= =` | The user's choice; any value, not only listed ones. |
| `measure_col` | grounded | a numeric column | Override when the measure isn't in the registry. |
| `age_min` / `age_max` | `None` | number | Age from an `age` column or derived from `birth_date`. |
| `sex` | `None` | value or list | Filter on the mapped `sex` column. |
| `filters` | `None` | `[{column, op, value}]` | Any other grounded attribute; attrition-reported. |
| `output_delivery` | `uc_table` | `uc_table` / `notebook` / `conversation` | Delivery choice; asked, never assumed. |
| `include_literature` | `False` | `False` (test build) | Literature step removed in this build. |

## Expected Outputs

1. The confirmed data mapping and its view SQL.
2. Feasibility N per option and per-criterion attrition, including patients excluded for
   missing data, reported **before** building.
3. A cohort table `<table>_cohort` of qualifying `patient_id`s.
4. A machine-readable definition (mapping, codes/labels, comparators, windows) stored with it.
5. A verification line: membership matches the definition (0 FP / 0 FN).

## Evaluation

Measured skill vs no-skill (Genie Code baseline) on seeded synthetic gold. Objective =
`0.45·membership_F1 + 0.20·conceptset_F1 + 0.20·feasibility + 0.15·citation − 0.50·hallucination`.

| Task | Metric | No skill | Skill |
|---|---|---|---|
| Coded cohort | Membership F1 | 0.911 (silent stricter threshold; fabricated citations) | **1.000** |

Dec 2026 test on a multi-table dataset (condition names, long-format labs) before v1.1.0: the
agent reshaped the data itself, labelled every diabetes row as ICD-10 E11.9 to fit, reused a
definition from an earlier chat without asking, and swapped the two groups when summarising.
Guardrails 1–4 and 8 and the mapping step address these. Unit tests: `tests/`
(incl. `test_cohort_mapping.py`).

## Bundled Resources

- `scripts/cohort_run.py` — entrypoints: `describe_source_tables`, `check_data_mapping` (read-only),
  `stage_mapped_view`, `preview_cohort_options` (read-only), `build_confirmed_cohort`.
- `scripts/mapping.py` — pure mapping layer: validation, view SQL, plain-English summary.
- `scripts/criteria.py` — threshold registry (Singapore cut-offs) and demographic/attribute filters.
- `scripts/interactions.py` — the surface-and-choose decision sheet + notebook artifact.
- `references/clinical_thresholds.md` — measures, column names and standard cut-offs.
- `references/ontology_crosswalks.md` — SNOMED/ICD-10/RxNorm/LOINC + OMOP concept sets.
- `references/phenotype_standards.md` — PheKB/eMERGE/OHDSI conventions, minimum-N heuristics.
- `tests/` — scorers, objective and unit tests (pure Python).

## References

- [PheKB](https://phekb.org) — validated electronic phenotype algorithms.
- [OHDSI / ATLAS](https://www.ohdsi.org/software-tools/) — OMOP concept-set and cohort-definition standard.
- [ACE Clinical Guidance (Singapore)](https://www.ace-hta.gov.sg) — diabetes, hypertension, lipid and CKD targets.
- [NCQA HEDIS — Comprehensive Diabetes Care](https://www.ncqa.org/hedis/) — "poor HbA1c control" ≥ 9.0%.
- [Databricks AI Functions — `ai_query`](https://docs.databricks.com/en/large-language-models/ai-functions.html).
