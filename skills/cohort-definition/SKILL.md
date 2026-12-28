---
name: cohort-definition
description: Build a patient cohort (age, sex, chronic conditions, lab values such as HbA1c, BMI or eGFR) on any dataset with the cohort-builder MCP tools, asking the user for every definitional choice and offering Singapore clinical cut-offs. Use whenever the user asks for a cohort or names a patient group, e.g. "diabetics with uncontrolled HbA1c", "the elderly", "obese patients", "how many patients have…".
---

# Cohort definition (cohort-builder MCP)

This skill decides **who is in the cohort, with the user**. The cohort-builder MCP server
(repo `Cohort-Study`, connector `mcp-cohort-study`) has four cohort tools: `describe_tables`,
`check_mapping`, `preview_cohort` and `build_cohort`, plus `preview_study_table` and
`build_study_table` to turn a cohort into the input for its study tools. The server writes and runs all SQL;
you pass the user's choices. No scripts, so it works anywhere the MCP is connected,
including Genie One.

## Workflow

1. **See the data.** `describe_tables` on the user's tables. Use only the columns and the
   labels it shows (condition names, lab test names, sex values).
2. **Map it.** Build the mapping (patients, index date if any, conditions, each measure) and
   call `check_mapping`. **Show the user the plain-English mapping and ask them to confirm or
   correct it** before going on.
3. **Find the population words** in the request (an age group, a condition, a lab-value term)
   and, for each, **ask** using the options below and `references/singapore-thresholds.md`:
   - a lab value: the cut-off **and** operator, how repeated readings combine (mean, max,
     min, latest) and the time window (e.g. the 365 days before the index date, or all
     readings);
   - an age word ("elderly", "adults"): the bound;
   - a condition: which stored labels count;
   - an exclusion ("without prior cancer"): which labels, and whether only diagnoses before the
     index date count. Pass it as a condition criterion with `"exclude": true`.
4. **Preview.** `preview_cohort`. Show the definition, the patients left after each
   criterion (including how many had no reading) and every item in `choices_to_confirm`.
5. **Confirm.** Ask the user to confirm that exact definition and name the output table.
6. **Build** only after an explicit yes: `build_cohort` with the `confirmation_code` from step 4.
   Report the numbers exactly as the tool returns them. If the output table is refused as
   outside the allowed schemas, ask the user for a name in one of them.
7. **For a study** (comparing an intervention with a comparator), make the study table:
   `preview_study_table` with the cohort table and the user's choices (which table defines the
   intervention group, the comparator's time zero, the outcome and its window after time
   zero, the look-back, the baseline covariates), then `build_study_table` with its code after
   a yes. Pass its `for_define_study` on to the study tools.

If the request names no group, ask: "Should the cohort be limited to a group of patients?"
(everyone; an age group; a condition; an out-of-range lab result).

## Guardrails

1. **Ask before the preview, not after.** Never pick a cut-off, operator, aggregation,
   window or age bound yourself, even as a "standard" or "suggested" default you plan to
   confirm later. Offer the options, wait for the answer, then preview.
2. **A skipped, dismissed or empty answer is not a choice**, and neither is "you decide":
   ask again in plain text and stop until the user answers.
3. **Ask fresh every time.** Don't reuse a definition from memory or an earlier chat. You
   may offer it ("last time you chose 7.0%; use it again?") but wait for a yes.
4. **Labels exactly as stored.** Never translate a condition into an ICD or other code the
   data does not contain; if the user's term isn't in the data, say so and show what is.
5. **Never write SQL or query the tables yourself**, not to build, check or "validate" the
   cohort. The tools do it.
6. **If a tool fails, stop.** A tool that answers `ok: false` with problems: fix them (ask the
   user for anything that is their choice) and call it again. A tool error, a sign-in or token
   error, or a timeout: stop, tell the user what failed and that they can retry. Don't keep
   calling it with changed arguments to get past the error, and never fall back to your own
   SQL or Python.
7. **Too small is the user's call.** If the preview warns the cohort is small, list the other
   cut-offs from the reference file, plus dropping the criterion or stopping, and let the
   user choose. Don't loosen, swap or preview another cut-off on your own, and never invent
   one that isn't in the reference list or given by the user (e.g. eGFR below 90).
8. **Missing is not zero.** Tell the user that a patient with no reading in the window fails
   that criterion, and report how many the preview excluded for that.
9. **Build only on an explicit yes** to the definition the preview showed.
10. **Time zero is the user's.** For the study table, never choose the comparator's time zero,
    the outcome window or the look-back yourself; the outcome window starts at or after time
    zero, and covariates are measured before it.

## Mapping template

```json
{"patients":   {"table": "workspace.cohort.master_patient", "patient_id": "patient_id",
                "birth_date": "date_of_birth", "sex": "gender"},
 "index":      {"table": "workspace.cohort.program_members", "patient_id": "patient_id",
                "date": "enrollment_date"},
 "conditions": {"table": "workspace.cohort.chronic_conditions", "patient_id": "patient_id",
                "code": "condition_name", "date": "<date column, if any>"},
 "measures":   [{"name": "hba1c", "table": "workspace.cohort.lab_results",
                 "patient_id": "patient_id", "value": "value", "date": "test_date",
                 "test_col": "test_name", "test_value": "HbA1c",
                 "aggregation": "<user's choice>", "window_days": [-365, -1]}]}
```

Leave out `index` if there is no index date (then ages are "today" and measures can't have a
window). Omit `window_days` for "all readings". One measure per lab test.

**Map an index date only if every patient should have one.** Patients missing from the index
table fail age and windowed-measure criteria, so mapping programme enrolment as the index for a
"programme members vs others" study silently drops all the comparators. For such a study, leave
`index` out of the cohort mapping and set time zero later, in the study table (step 6).

## Criteria templates

```json
[{"kind": "condition", "labels": ["diabetes"]},
 {"kind": "age", "min": 65},
 {"kind": "sex", "values": ["F"]},
 {"kind": "measure", "measure": "hba1c", "op": ">", "value": 8.0}]
```

For a lab value, `op` and `value` come from the user's choice in
`references/singapore-thresholds.md` (the "op value" column). Add `"before_index": true` to a
condition to count only diagnoses before the index date.

## What the server enforces anyway

`check_mapping`/`preview_cohort` refuse a missing aggregation, operator or cut-off, a label
not in the data, and unknown columns; the preview lists the choices to confirm and warns when
fewer than 20 patients remain; `build_cohort` refuses a definition without the code from its
preview, won't overwrite a source table, verifies the result (0 extra, 0 missing) and gives
the user read access to the new table.

## Limitations

- The reference cut-offs assume each test is stored in the unit listed there (LDL in
  mmol/L). Check before relying on them with new data.
- No free-text notes or diagnosis-code hierarchies yet: conditions match stored labels exactly.
