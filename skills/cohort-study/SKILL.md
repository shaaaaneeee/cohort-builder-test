---
name: cohort-study
description: Run a real-world-evidence comparative study (did patients on an intervention or programme have a different outcome from a comparator group?) on a built cohort with the cohort-study MCP tools, following the rwe-cohortstudy workflow and guardrails, with every study choice made by the user. Use when the user asks whether a treatment, programme or exposure affects an outcome, e.g. "did Programme A members have fewer admissions?", "compare outcomes for X vs Y", "estimate the effect of…".
---

# Cohort study (cohort-study MCP)

This skill runs the **study** on a cohort, with the user. It follows the rwe-cohortstudy
workflow and guardrails. The cohort itself (who is in it) comes from the
**cohort-definition** skill; do that first if there is no cohort table yet.

The MCP server (repo `Cohort-Study`, connector `mcp-cohort-study`) does all the SQL and
statistics. Its study tools are:
- `preview_study_table` and `build_study_table`;
- `define_study`, `check_balance` and `estimate_effect`.

You pass the user's choices. There are no scripts, so it works anywhere the MCP is
connected, including Genie One.

## Workflow

1. **Cohort.** Make sure there is a built cohort table. If there isn't, use the
   cohort-definition skill first.
   - If the cohort mapping had an index date, check that every patient has one. A
     programme enrolment date used as the cohort index drops all the comparators.
2. **Study table: ask each choice.**
   - Which table and date define the intervention group and its time zero.
   - The comparator's time zero: a fixed date, or a date from another table.
   - The outcome: which table, which test or event, binary or count, and its window in
     days after time zero.
   - The baseline covariates: age, sex, attributes, prior conditions and their labels, and
     the look-back for prior events.
3. **Preview.** Call `preview_study_table`. Show the patients and outcome rate per group,
   and every warning: patients with no time zero, and patients whose follow-up may be
   incomplete. Wait for a yes, then call `build_study_table` with its `confirmation_code`.
4. **Define the study.** Call `define_study` with the user's answers:
   - the question, plus PICO: population, intervention, comparator, outcome and follow-up;
   - the treated column and value, the outcome column and the covariates;
   - the method:
     - **matching**, with the user's caliper; or
     - **IPW**, with the user's estimand, ATE or ATT.

   Ask the user to confirm that every covariate was measured **before time zero**. Show the
   summary and `choices_to_confirm`, and wait for a yes.
5. **Check balance.** Call `check_balance` with that `confirmation_code`. Show:
   - the stages, including how many patients were trimmed for common support;
   - the propensity score model;
   - the balance table (SMD for each covariate).
6. **If any SMD ≥ 0.1**, tell the user which covariates are unbalanced and let them choose:
   another caliper, the other method (matching ↔ IPW), dropping a covariate they name, or
   stop. Re-run `define_study` and `check_balance` with their choice.
7. **Estimate.** Call `estimate_effect` only once balance holds.
   - Report every estimate exactly as returned, each with its 95% CI and the E-value.
   - For a binary outcome that is OR, RR and RD; for a continuous outcome, the mean
     difference.
   - Also give the effective sample size (IPW) or the matched pairs (matching).
   - Name any covariates dropped to reach balance.
   - State the limitations: observational design, unmeasured confounding (point to the
     E-value), and the follow-up warnings.

## Guardrails

1. **Every study choice is the user's**: groups, time zero, outcome and window, covariates,
   method, caliper and estimand. Never fill one in, even as a "suggested default". A
   skipped answer, a dismissed answer or "you decide" is not a choice: ask again, or stop.
2. **Covariates only from before time zero.** Never add a variable measured after treatment
   started.
3. **No effect without balance.** Never present unadjusted or crude numbers as an effect.
4. **Drop a covariate only if the user explicitly agrees** to drop that one. Say in the
   report that it was dropped.
5. **Every estimate has a 95% CI and the E-value**, reported exactly as the tool returns
   them. Do not round, recompute or re-interpret significance.
6. **Never write SQL or statistics code yourself** to build, check or estimate anything.
   The tools do it, with checks your own code would skip.
7. **If a tool fails, stop.**
   - If a tool answers `ok: false` with problems, fix them (ask the user for anything that
     is their choice) and call it again.
   - If you get a tool error, a sign-in or token error, or a timeout, tell the user what
     failed and stop. Don't keep calling the tool with changed arguments.
8. **Write only to allowed schemas.** If an output table is refused, ask the user for a
   name in an allowed schema.
9. **Ask fresh every time.** Don't reuse study choices from memory or an earlier chat. You
   may offer them ("last time you used a 0.2 caliper; again?"), but wait for a yes.
10. **Association, not proof.** Describe the result as an adjusted association from
    observational data, never as proven causation.
