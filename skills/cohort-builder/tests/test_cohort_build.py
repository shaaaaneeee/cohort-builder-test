"""Preview and build end to end, offline: cohort_run's SQL runs on a small DuckDB table whose
right answers are known."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cohort_run as cr  # noqa: E402

# p1 diabetes 9.5 | p2 diabetes 8.5 | p3 diabetes 7.5 | p4 diabetes, no reading (NULL)
# p5 hypertension 10.0 | p6 diabetes 9.0, aged 15 | p7 diabetes with a quote in its label
# p2 also has cancer diagnosed BEFORE its index date; p1 has cancer diagnosed AFTER it
I, BEFORE, AFTER = "2023-06-01", "2020-01-01", "2024-01-01"
ROWS = [
    ("p1", "LOCAL", "diabetes", 9.5, 60, "F", BEFORE, I),
    ("p1", "LOCAL", "cancer", 9.5, 60, "F", AFTER, I),
    ("p2", "LOCAL", "diabetes", 8.5, 55, "M", BEFORE, I),
    ("p2", "LOCAL", "cancer", 8.5, 55, "M", BEFORE, I),
    ("p3", "LOCAL", "diabetes", 7.5, 70, "F", BEFORE, I),
    ("p4", "LOCAL", "diabetes", None, 65, "M", BEFORE, I),
    ("p5", "LOCAL", "hypertension", 10.0, 50, "F", BEFORE, I),
    ("p6", "LOCAL", "diabetes", 9.0, 15, "M", BEFORE, I),
    ("p7", "LOCAL", "o'brien diabetes", 9.9, 40, "F", BEFORE, I),
]


@pytest.fixture()
def q(monkeypatch):
    monkeypatch.setattr(cr, "allowed_output_schemas", lambda: ["cat.sch"])
    con = duckdb.connect()
    con.execute("CREATE TABLE cohort_input (patient_id VARCHAR, condition_vocab VARCHAR, "
                "condition_code VARCHAR, hba1c_value DOUBLE, age INTEGER, sex VARCHAR, "
                "condition_date DATE, index_date DATE)")
    con.executemany("INSERT INTO cohort_input VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ROWS)

    def run(sql: str):
        cur = con.execute(sql)
        return cur.fetchall() if cur.description else []
    return run


T = "cat.sch.cohort_input"
DX = [("LOCAL", "diabetes")]


def test_preview_surfaces_every_option_with_its_n(q):
    p = cr.preview_cohort(q, T, DX + [("ICD10CM", "E11.9")], intent_text="uncontrolled hba1c")
    assert p.grounded_codes == DX and p.missing_codes == [("ICD10CM", "E11.9")]
    assert p.base_condition_n == 5
    ns = {o["value"]: o["cohort_n"] for o in p.ambiguity["options"]}
    assert ns == {7.0: 4, 8.0: 3, 9.0: 2}  # missing reading never counted as 0


def test_build_and_verify(q):
    d = cr.CohortDefinition(condition_codes=DX, obs_op=">", obs_value=8.0)
    res = cr.build_cohort(q, T, d, cohort_table="c1")
    assert res.verified and res.n_patients == 3
    assert {r[0] for r in q("SELECT patient_id FROM c1")} == {"p1", "p2", "p6"}


def test_age_filter_applied_and_verified(q):
    p = cr.preview_cohort(q, T, DX, intent_text="diabetes", age_min=18)
    d = cr.CohortDefinition(condition_codes=DX, obs_op=">", obs_value=8.0,
                            demographic_filters=[f.to_dict() for f in p.demographics])
    res = cr.build_cohort(q, T, d, cohort_table="c2")
    assert res.verified and res.n_patients == 2


def test_label_with_a_quote_is_escaped(q):
    d = cr.CohortDefinition(condition_codes=[("LOCAL", "o'brien diabetes")])
    res = cr.build_cohort(q, T, d, cohort_table="c3")
    assert res.verified and res.n_patients == 1


def test_conversation_delivery_saves_nothing(q):
    d = cr.CohortDefinition(condition_codes=DX, obs_op=">", obs_value=8.0,
                            output_delivery="conversation")
    res = cr.build_cohort(q, T, d, cohort_table="c4")
    assert res.n_patients == 3 and res.inline_members == ["p1", "p2", "p6"]
    assert not q("SELECT * FROM information_schema.tables WHERE table_name = 'c4'")


def test_notebook_rebuilds_with_the_stored_definition(q):
    d = cr.CohortDefinition(condition_codes=DX, obs_op=">", obs_value=8.0, output_delivery="notebook")
    res = cr.build_cohort(q, T, d, cohort_table="c5", intent_text="uncontrolled hba1c")
    assert "build_confirmed_cohort(" in res.notebook_source
    assert json.loads(res.definition_json)["obs_value"] == 8.0


def test_exclusion_any_time_and_before_index(q):
    p = cr.preview_cohort(q, T, DX, intent_text="diabetes", exclude_codes=[("LOCAL", "cancer")])
    assert p.base_condition_n == 5 and p.after_exclusion_n == 3      # p1 and p2 out
    p = cr.preview_cohort(q, T, DX, intent_text="diabetes", exclude_codes=[("LOCAL", "cancer")],
                          exclude_before_index=True)
    assert p.after_exclusion_n == 4                                   # only p2 (before index) out
    d = cr.CohortDefinition(condition_codes=DX, exclude_codes=[("LOCAL", "cancer")],
                            exclude_before_index=True)
    res = cr.build_cohort(q, T, d, cohort_table="c6")
    assert res.verified and "p2" not in {r[0] for r in q("SELECT patient_id FROM c6")}


def test_exclusion_code_not_in_data_excludes_no_one(q):
    p = cr.preview_cohort(q, T, DX, intent_text="diabetes", exclude_codes=[("LOCAL", "stroke")])
    assert p.exclude_missing == [("LOCAL", "stroke")] and p.after_exclusion_n == 5


def test_build_refuses_a_schema_outside_config(q):
    d = cr.CohortDefinition(condition_codes=DX)
    res = cr.build_cohort(q, T, d, cohort_table="prod.clinical.c7")
    assert not res.verified and "outside the schemas" in res.verification_note
    assert not q("SELECT * FROM information_schema.tables WHERE table_name = 'c7'")


def test_config_lists_the_allowed_schemas():
    assert cr.allowed_output_schemas() == ["workspace.cohort"]
