"""Unit tests for the data-mapping layer (scripts/mapping.py). Pure Python, offline."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS))
import mapping as mp  # noqa: E402

S = "workspace.cohort"


def _mapping(**over):
    m = {
        "patients": {"table": f"{S}.master_patient", "patient_id": "patient_id",
                     "birth_date": "date_of_birth", "sex": "gender"},
        "index": {"table": f"{S}.program_members", "patient_id": "patient_id", "date": "enrollment_date"},
        "conditions": {"table": f"{S}.chronic_conditions", "patient_id": "patient_id",
                       "code": "condition_name"},
        "measures": [{"name": "hba1c_value", "table": f"{S}.lab_results", "patient_id": "patient_id",
                      "value": "value", "date": "test_date", "test_col": "test_name",
                      "test_value": "HbA1c", "aggregation": "mean", "window_days": [-365, -1]}],
    }
    m.update(over)
    return m


def test_valid_mapping_has_no_problems():
    assert mp.validate_mapping(_mapping()) == []


def test_view_keeps_local_labels_and_never_invents_codes():
    sql = mp.build_view_sql(_mapping(), f"{S}.cohort_input")
    assert "'LOCAL'" in sql and "condition_name" in sql
    assert "E11" not in sql and "ICD" not in sql


def test_missing_reading_stays_null_not_zero():
    sql = mp.build_view_sql(_mapping(), f"{S}.cohort_input")
    assert "AVG(r.value)" in sql and "LEFT JOIN (" in sql
    assert "COALESCE" not in sql.upper()


def test_window_is_relative_to_index_date():
    sql = mp.build_view_sql(_mapping(), f"{S}.cohort_input")
    assert "datediff(r.test_date, x.enrollment_date) BETWEEN -365 AND -1" in sql
    assert "r.test_name = 'HbA1c'" in sql


def test_aggregation_must_be_chosen():
    m = _mapping()
    m["measures"][0]["aggregation"] = None
    assert any("aggregation" in p for p in mp.validate_mapping(m))


def test_window_requires_index():
    m = _mapping()
    del m["index"]
    assert any("index" in p for p in mp.validate_mapping(m))


def test_latest_uses_date():
    m = _mapping()
    m["measures"][0].update(aggregation="latest", window_days=None)
    assert "max_by(r.value, r.test_date)" in mp.build_view_sql(m, f"{S}.v")


def test_schema_check_reports_missing_columns():
    cols = {f"{S}.master_patient": ["patient_id", "date_of_birth"],
            f"{S}.program_members": ["patient_id", "enrollment_date"],
            f"{S}.chronic_conditions": ["patient_id", "condition_name"],
            f"{S}.lab_results": ["patient_id", "value", "test_date", "test_name"]}
    probs = mp.validate_mapping(_mapping(), cols)
    assert probs == [f"Table {S}.master_patient has no column(s): gender."]


@pytest.mark.parametrize("bad", ["x; DROP TABLE y", "a b", "1col"])
def test_rejects_unsafe_identifiers(bad):
    m = _mapping()
    m["conditions"]["code"] = bad
    assert any("invalid" in p for p in mp.validate_mapping(m))
    with pytest.raises(ValueError):
        mp.build_view_sql(m, f"{S}.v")


def test_label_value_is_escaped():
    m = _mapping()
    m["measures"][0]["test_value"] = "O'Neil"
    assert "'O''Neil'" in mp.build_view_sql(m, f"{S}.v")


def test_describe_mentions_no_zero_fill():
    text = mp.describe_mapping(_mapping())
    assert "never 0" in text and "no codes invented" in text
