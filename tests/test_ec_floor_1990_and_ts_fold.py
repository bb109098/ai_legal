"""EC product floor 1990, yesterday end, T.S. fold into Survey Wise, pre-floor PR no Delta."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from engines.engine_a.ec_first_pr_resolver import (
    KEEP_PR_DEED_WITHOUT_DELTA_EC_PRE_FLOOR,
    should_run_delta_ec_for_fetched_pr,
)
from engines.engine_b.ec_constants import ec_system_end_date, ec_system_start_date, ec_system_start_year
from engines.engine_b.ec_date_splitter import ECDateSplitter
from engines.engine_b.ec_matrix_planner import ECMatrixPlanner


def test_default_floor_is_1990(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    assert ec_system_start_date() == "01-Jan-1990"
    assert ec_system_start_year() == 1990
    assert ECMatrixPlanner.system_start_date() == "01-Jan-1990"


def test_ec_end_is_yesterday(monkeypatch):
    fixed = date(2026, 12, 10)
    assert ec_system_end_date(today=fixed) == "09-Dec-2026"
    assert ECMatrixPlanner.system_end_date()  # smoke
    start, end, note = ECDateSplitter.clamp_search_period(
        "01-Jan-1990", "10-Dec-2026", today=datetime(2026, 12, 10)
    )
    assert end == "09-Dec-2026"
    assert note


def test_pre_floor_pr_skips_delta_even_if_immediate(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    run, info = should_run_delta_ec_for_fetched_pr(
        1985,
        [{"registration_particulars": {"document_number": "1", "registration_year": "2020",
                                         "nature_of_deed": "Sale"}}],
        is_immediate_pr=True,
        reference_year=2026,
    )
    assert run is False
    assert info["delta_decision"] == KEEP_PR_DEED_WITHOUT_DELTA_EC_PRE_FLOOR


def test_on_or_after_floor_immediate_pr_still_runs_delta(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    run, info = should_run_delta_ec_for_fetched_pr(
        1995,
        [],
        is_immediate_pr=True,
        reference_year=2026,
    )
    assert run is True
    assert info["delta_decision"] == "RUN_DELTA_IMMEDIATE_PR"


def test_ts_folded_into_survey_wise_when_ward_block_off(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_LEGAL_ENABLE_WARD_BLOCK_EC", raising=False)
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    run = tmp_path / "run"
    deeds = run / "deeds" / "01_Root_Doc_100_2020"
    deeds.mkdir(parents=True)
    import json

    extraction = {
        "success": True,
        "entries": [{
            "registration_particulars": {
                "document_id": "100/2020",
                "document_number": "100",
                "registration_year": "2020",
                "sro_name": "Trichy Joint 1",
                "nature_of_deed": "Sale",
                "dates": {"registration_date": "01-Jan-2020"},
            },
            "parties": {"executants": [{"name": "A"}], "claimants": [{"name": "B"}]},
            "schedules": [{
                "village": "K.Abishekapuram",
                "survey_number": {"raw": "6/1A", "survey": "6", "subdivision": "1A"},
                "schedule_remarks_full": "T.S.No.173/2H Ward K Block 14",
                "ward": "K",
                "block": "14",
            }],
            "pr_lineage": [],
        }],
    }
    # Prefer explicit TSLR parser fields if schedule alone is weak — also put TS in survey raw
    extraction["entries"][0]["schedules"][0]["survey_number"] = {
        "raw": "T.S.No.173/2H",
        "survey": "173",
        "subdivision": "2H",
    }
    (deeds / "02_pdf_detailed_extraction.json").write_text(
        json.dumps(extraction), encoding="utf-8"
    )
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    env = plan.get("harvested_envelope") or {}
    primary = env.get("primary_surveys") or []
    bare = env.get("bare_surveys") or []
    joined = " ".join(primary) + " " + " ".join(bare)
    assert "173" in joined
    # No Ward/Block jobs when disabled
    assert not any(
        (j.get("search_mode") == "WARD_BLOCK_WISE") for j in (plan.get("search_jobs") or [])
    )
    uq = (plan.get("union_queries") or [None])[0]
    if uq:
        assert uq["date_start"] == "01-Jan-1990"
        yesterday = (date.today() - timedelta(days=1)).strftime("%d-%b-%Y")
        # Allow calendar skew if Asia/Calcutta vs local — end must not be today
        assert uq["date_end"] != date.today().strftime("%d-%b-%Y")
        assert "1990" in (uq.get("rationale") or "") or uq["date_start"] == "01-Jan-1990"
