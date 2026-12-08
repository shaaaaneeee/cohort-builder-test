# Cohort skills

Agent skills for the Cohort Studio project. Point Genie Code or Genie One at
this repo's `skills` folder; switch on the one you need.

| Skill | What it is | Use it |
|---|---|---|
| `skills/cohort-definition` | **Ours.** Decides who is in a Cohort Studio study (age, demographics, conditions, lab values) by asking the user, with Singapore cut-offs. Instructions only, no scripts, so it also works in Genie One. It writes the criteria into the study and hands over to the **Cohort Studio MCP server** (repo `Cohort-Study`), which checks and runs the study. | **Yes**, with the Cohort Studio MCP connected |
| `skills/cohort-builder` | A trimmed, Singapore-adjusted copy of Databricks' open-source `cohort-builder` skill, kept for reference and testing. It builds cohorts with its own Python scripts (Genie Code only). | Off when using the Cohort Studio MCP: Genie may follow it and run its own analysis instead of calling the MCP |

The project handoff guide is `cohort-studio-app/docs/handoff.md` in the
`Cohort-Study` repo.

The rest of this README is about the `cohort-builder` test copy.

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

## Test data

`data/generate_synthetic_data.py` is a Databricks notebook that writes 1,000 synthetic
patients to `workspace.default.cohort_test_patients`, in the column layout the skill expects
(`patient_id`, `condition_vocab`, `condition_code`, `age`, `sex`, `hba1c_value`,
`systolic_bp`, `ldl` in mmol/L, `bmi`, `egfr`). The seed is fixed, so every run gives the same
table, and its last cell prints the expected count for each test below. Run it on
**serverless (Python)** compute, not a SQL warehouse.

## Test results (December 2026, Genie Code)

Every count matched the expected answer, and every build passed the skill's own check
(0 false positives, 0 false negatives).

| Test | Expected | Result |
|---|---|---|
| "Uncontrolled HbA1c" in type 2 diabetics | Stops and asks: >7.0% (311), >8.0% (178), ≥9.0% (73) | Matched |
| Codes E11.9, E11.65 and E11.22 (not in data) | Drops E11.22 and says so; 450 patients | Matched |
| Men 85+ with CKD stage 3 | 6 patients, hard warning (under 20) | Matched |
| Code E11.9 only (no ambiguity) | 361 patients, no threshold question | Matched |
| Obese type 2 diabetics (Singapore BMI) | ≥27.5 (170), ≥37.5 (4) | Matched |
| Overweight type 2 diabetics (Singapore BMI) | ≥23 (328), ≥27.5 (170) | Matched |
| High LDL, hyperlipidaemia (mmol/L) | ≥4.9 (47), ≥4.1 (102), ≥2.6 (157), ≥1.8 (159) | Matched |
| Uncontrolled BP, hypertension | ≥140 (132), ≥130 (177), Singapore labels | Matched |
| Question left unanswered (timed out) | Builds nothing | Matched: it stopped at the confirm step |

## Issues found

1. **Output tables overwrite each other.** Every run writes to the same default table
   (`<source>_cohort`), even when "notebook" delivery is chosen
   (`interactions.py`, `cohort_notebook_source`). Concurrent users would clash; pass a
   unique `cohort_table` to avoid it.
2. **Category values are not checked.** A filter of sex = "Male" returned 0 rows because the
   data uses "M". Diagnosis codes are checked against the data; other values are not.
3. **Diagnosis column names are fixed** (`condition_code`, `condition_vocab` in
   `cohort_run.py`). Real tables need renaming or a view.
4. **Setup friction.** On each run Genie spent several steps finding and importing the
   scripts. Giving the scripts' workspace path in the prompt speeds it up.
5. **Genie can add options of its own.** In one run it offered "BMI ≥30 (WHO)", which is not in
   the registry, without a patient count.

## Genie One vs Genie Code

- **Genie Code** runs the scripts, so the rules are enforced: the Singapore options appeared
  and every count was exact.
- **Genie One** (on the Free Edition test workspace) can only run SQL. It read the skill's
  instructions and imitated them with its own SQL: it missed the Singapore >7.0% option (that
  lives in `criteria.py`), labelled 429 patients (those with an HbA1c value) as the total of
  450, and in another run guessed thresholds that are not in the registry.
- **On Healix**, code execution is enabled for Genie Code only (confirmed Dec 2026), so the
  same applies there.

## Setup in Databricks

1. **Workspace → Create → Git folder**, and paste this repo's URL.
2. In **Genie Code → Customizations**, add this repo's `skills` folder as a skills location.
3. Use **serverless (Python)** compute. The entrypoints are Python, not SQL.
4. Point Genie at a structured table with a `patient_id` column and coded conditions / labs.

## Licence

Original material © Databricks, Inc., under the Databricks License (see `LICENSE.md` and
`NOTICE.md`). Modified files carry a notice of the change.
