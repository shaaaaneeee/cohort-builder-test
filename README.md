# Cohort skills

Agent skills for building patient cohorts in Databricks Genie, adapted to Singapore clinical
guidelines. Point Genie Code or Genie One at this repo's `skills` folder and switch on the one
you need.

| Skill | What it is | Needs | Use in |
|---|---|---|---|
| `skills/cohort-builder` | Databricks' open-source `cohort-builder` skill, adapted: Singapore cut-offs, a data-mapping step so it works on **any** table layout, and RWE-style Workflow + Guardrails. Builds cohorts by running its own Python scripts. | Nothing else | **Genie Code** (needs Python compute) |
| `skills/cohort-definition` | Instructions only (no scripts). Guides the agent through the **cohort-builder MCP server** (repo `Cohort-Study`, branch `main`): confirm the mapping, ask every choice, preview, build on an explicit yes. | The MCP server connected | **Genie One** or Genie Code |
| `skills/cohort-study` | Instructions only (no scripts). Runs a comparative study on a built cohort with the MCP study tools, following the rwe-cohortstudy workflow and guardrails: study table, PICO, balance (matching or IPW), effect with 95% CI and E-value. | The MCP server connected | **Genie One** or Genie Code |

Switch on **one** at a time: with both on, Genie may follow `cohort-builder` and run its own
scripts instead of calling the MCP.

## Setup in Databricks

1. **Workspace → Create → Git folder**, and paste this repo's URL.
2. In **Customizations → Skills**, enable the skill you want from this Git folder.
3. For `cohort-builder`, use **serverless (Python)** compute; the entrypoints are Python.
4. Ask for a cohort in plain words, naming your tables (e.g. "adults with diabetes whose HbA1c
   is poorly controlled, using catalog.schema").

## How `cohort-builder` works

The agent calls the entrypoints in `skills/cohort-builder/scripts/cohort_run.py` and reports
their output; it never writes cohort SQL itself.

1. `describe_source_tables`: the user's columns and the labels actually stored (read-only).
2. `check_data_mapping`: where patients, conditions and each lab measure are; shown to the
   user to confirm (read-only).
3. `stage_mapped_view`: joins the mapped tables into one **view** (no data copied). Condition
   labels keep the data's own values; missing readings stay missing (never 0).
4. `preview_cohort_options`: patients per cut-off option and after each criterion (read-only).
5. `build_confirmed_cohort`: only after the user says yes; builds and verifies (0 false
   positives / 0 false negatives).

Guardrails (full list in `SKILL.md`): never choose a cut-off, aggregation or window for the
user; a skipped answer is not a choice; never invent codes; too small is the user's call;
if a tool fails, stop rather than improvise.

## Changes from the original Databricks skill

| Area | Change |
|---|---|
| Thresholds (`scripts/criteria.py`) | Singapore cut-offs: HbA1c >7.0% added; LDL in mmol/L (≥4.9 / ≥4.1 / ≥2.6 / ≥1.8); BMI obese ≥27.5 / ≥37.5, overweight ≥23; BP and eGFR unchanged values with Singapore labels. Sources are listed in the file. |
| Any dataset (v1.1.0) | New `scripts/mapping.py` and three entrypoints for the mapping step (above). Before this, real tables needed renaming or a hand-made view, and in testing Genie invented ICD codes to fit. |
| Workflow + Guardrails (v1.1.0) | Short numbered sections at the top of `SKILL.md`, modelled on Databricks' `rwe-cohortstudy` skill, with guardrails from our testing. |
| Structured data only (v1.2.0) | Removed what does not apply to our data: free-text notes and documents (`ai_query`, `ai_parse_document`), the literature step and citations, PHI de-identification, the PheKB/OHDSI and ontology reference files, and the eval harness built for those. `scripts/cohort_run.py` now has only the structured path. References keep only the Singapore guidance the cut-offs come from. |

| Fit for our use (v1.3.0) | `config.json` lists the only schemas the skill may write views and cohorts to (on Healix, the sandbox). Exclusions: `exclude_codes`, optionally only diagnoses before the index date. |

Unit tests (pure Python, offline): `python -m pytest skills/cohort-builder/tests` (43 pass, including build-and-verify tests on DuckDB).

## Test data and results

`data/generate_synthetic_data.py` (a Databricks notebook) writes 1,000 synthetic patients to
`workspace.default.cohort_test_patients` with a fixed seed and prints the expected count for
each test. Results in Genie Code (Dec 2026), all matched, every build verified 0 FP / 0 FN:

| Test | Expected |
|---|---|
| "Uncontrolled HbA1c" in type 2 diabetics | Stops and asks: >7.0% (311), >8.0% (178), ≥9.0% (73) |
| Codes E11.9, E11.65, E11.22 (last not in data) | Drops E11.22 and says so; 450 patients |
| Men 85+ with CKD stage 3 | 6 patients, hard warning (under 20) |
| Obese type 2 diabetics (Singapore BMI) | ≥27.5 (170), ≥37.5 (4) |
| High LDL, hyperlipidaemia (mmol/L) | ≥4.9 (47), ≥4.1 (102), ≥2.6 (157), ≥1.8 (159) |
| Question left unanswered | Builds nothing |

## Known limitations

- Output tables default to `<source>_cohort`; pass a unique `cohort_table` when several people
  share a schema.
- Conditions match stored labels or codes exactly; no code hierarchies or free-text notes yet.
- Cut-offs assume the units in `references/clinical_thresholds.md` (e.g. LDL in mmol/L).
- Genie One can only run SQL, so it can't run this skill's scripts; use `cohort-definition`
  with the MCP there.

## Licence

Original material © Databricks, Inc., under the Databricks License (see `LICENSE.md` and
`NOTICE.md`). Modified files carry a notice of the change.
