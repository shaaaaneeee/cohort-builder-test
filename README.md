# Cohort Builder skill: structured-only test build

A trimmed copy of the `cohort-builder` skill from Databricks'
[vital-skills](https://github.com/databricks-industry-solutions/vital-skills) repo, for testing
in Genie Code on structured (coded) data only.

## What was changed from the original

- **Removed:** `scripts/literature.py`, `references/freetext_notes.md`,
  `references/mcp_literature_servers.md`
- **`scripts/cohort_run.py`:** `include_literature` now defaults to `False` (was `True`)
- **`SKILL.md`:** added a test-build notice at the top; Step 2 (free-text notes) and Step 5
  (literature) are marked as skipped; removed files dropped from the file list

### Singapore thresholds (`scripts/criteria.py`)

| Measure | Used to be (US/WHO) | Now (Singapore) | Source |
|---|---|---|---|
| HbA1c "uncontrolled" | >8.0%, ≥9.0% | **>7.0%** added (plus >8.0%, ≥9.0%) | ACE T2DM 2023, HealthHub |
| Systolic BP | ≥140 (JNC7), ≥130 (ACC/AHA) | Same values, Singapore labels | ACE Hypertension 2023 |
| LDL | ≥190 / ≥160 / ≥100 **mg/dL** | ≥4.9 / ≥4.1 / ≥2.6 / ≥1.8 **mmol/L** | ACE Lipids 2023 |
| BMI obese | ≥30, ≥40 | **≥27.5**, ≥37.5 | HPB-MOH Obesity CPG 2016 |
| BMI overweight | ≥25 | **≥23** | HPB-MOH Obesity CPG 2016 |
| eGFR / CKD | <60 / <45 / <30 | No change (Singapore follows KDIGO) | ACE CKD 2022 |

Each changed entry in `criteria.py` has a comment saying what it used to be.

Everything else is unchanged. The free-text notes code is still inside `cohort_run.py`
but only runs if a `notes_table` or `documents_source` is passed, which this build tells
Genie not to do. The offline unit tests (`skills/cohort-builder/tests`) still pass (45/45).

## Setup in Databricks

1. **Workspace → Create → Git folder**, and paste this repo's URL.
2. In **Genie Code → Customizations**, add this repo's `skills` folder as a skills location.
3. Use **serverless (Python)** compute. The entrypoints are Python, not SQL.
4. Point Genie at a structured table with a `patient_id` column and coded conditions / labs.

## Licence

Original material © Databricks, Inc., under the Databricks License (see `LICENSE.md` and
`NOTICE.md`). Modified files carry a notice of the change.
