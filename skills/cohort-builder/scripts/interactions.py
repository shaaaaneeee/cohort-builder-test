"""The choices the cohort builder shows the user, beyond the threshold gate, and the notebook
for the "notebook" delivery mode. Pure Python (no Databricks SDK), so it is tested offline.

  - output_delivery : a Unity Catalog table, a re-runnable notebook, or the conversation only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

DELIVERY_MODES = ("uc_table", "notebook", "conversation")
DEFAULT_DELIVERY = "uc_table"


def normalize_delivery(value: str | None) -> str:
    """Check the delivery choice; None means the Unity Catalog table."""
    v = value or DEFAULT_DELIVERY
    if v not in DELIVERY_MODES:
        raise ValueError(f"output_delivery must be one of {DELIVERY_MODES}, got {value!r}")
    return v


@dataclass
class Decision:
    """One choice shown to the user."""
    key: str
    title: str
    options: list = field(default_factory=list)     # [{label, value}]
    required: bool = False
    note: str = ""


def output_delivery_decision() -> Decision:
    return Decision(
        key="output_delivery",
        title="How should the result be delivered?",
        options=[
            {"label": "A Unity Catalog table (governed, shareable)", "value": "uc_table"},
            {"label": "A re-runnable notebook that rebuilds it", "value": "notebook"},
            {"label": "In this conversation only (nothing saved)", "value": "conversation"},
        ],
        note="Ask the user; do not choose for them.",
    )


def cohort_decisions() -> list:
    """The choices shown alongside the preview."""
    return [output_delivery_decision()]


def format_decisions(decisions: list) -> str:
    """Readout block appended to the preview."""
    if not decisions:
        return ""
    lines = ["", "**Also ask the user:**"]
    for d in decisions:
        req = " *(required)*" if d.required else ""
        lines.append(f"- **{d.title}**{req}")
        for opt in d.options:
            lines.append(f"    - {opt['label']}  → `{d.key}={opt['value']!r}`")
        if d.note:
            lines.append(f"    - _{d.note}_")
    return "\n".join(lines)


def surfaced_keys(has_ambiguity: bool) -> set:
    """The decision keys shown to the user for this request."""
    keys = {"output_delivery"}
    if has_ambiguity:
        keys.add("threshold")
    return keys


def cohort_notebook_source(table: str, definition_json: str, cohort_table: str | None,
                           intent_text: str = "") -> str:
    """A Databricks notebook (source) that rebuilds the confirmed cohort by calling the
    entrypoint with the stored definition, rather than hand-written cohort SQL."""
    d = json.loads(definition_json)
    return f'''# Databricks notebook source
# MAGIC %md
# MAGIC # Cohort (reproducible) — {intent_text or "cohort-builder"}
# MAGIC Rebuilt from the stored definition with the cohort-builder entrypoint.

# COMMAND ----------
import sys
sys.path.append("<path-to>/skills/cohort-builder/scripts")  # adjust to your workspace
from cohort_run import build_confirmed_cohort

TABLE = {table!r}
DEFINITION = {definition_json!r}
print(DEFINITION)

# COMMAND ----------
print(build_confirmed_cohort(
    TABLE,
    intent_text={intent_text!r},
    condition_codes={d.get("condition_codes", [])!r},
    threshold_value={d.get("obs_value")!r},
    threshold_op={d.get("obs_op")!r},
    cohort_table={cohort_table!r},
    output_delivery="uc_table",
))
'''
