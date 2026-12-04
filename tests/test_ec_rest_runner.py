"""REST Engine B runner: combined beans, empty-200 date-split, no MailEC, no live calls."""

from __future__ import annotations

import base64
import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

import pytest

from engines.engine_b.ec_constants import EC_ROUTE_REST, EC_ROUTE_WEBSITE, normalize_ec_route
from engines.engine_b.ec_rest_http import RestEcClient
from engines.engine_b.ec_rest_runner import (
    REASON_DAILY_LIMIT,
    REASON_REPEATED_ERROR,
    REASON_UNREACHABLE,
    STATUS_FAILED,
    STATUS_FALLBACK,
    STATUS_OK,
    official_village_units,
    rest_stage_allowed,
    run_rest_union_queries,
    sro_id_from_plan,
)

FIXTURE_PDF = Path(__file__).resolve().parent / "fixtures" / "ec_rest" / "footer_count_42.pdf"
VILLAGE_IDS = {
    "K-Abishekapuram": "17908",
    "Ward -AG (K.Abishekapuram)": "700545855",
}

UNION = {
    "query_id": "UNION_SRO_20445",
    "sro_name": "Trichy Joint 1",
    "sro_id": "20445:1",
    "deed_villages": ["K-Abishekapuram", "K.Abishekapuram", "Ward -AG (K.Abishekapuram)"],
    "village_meta": [
        {"village": "K-Abishekapuram", "portal_option": "K-Abishekapuram", "provenance": "from_deed"},
        {"village": "K.Abishekapuram", "portal_option": "K.Abishekapuram", "provenance": "portal_spelling_of_deed_village"},
        {"village": "Ward -AG (K.Abishekapuram)", "portal_option": "Ward -AG (K.Abishekapuram)", "provenance": "from_deed"},
    ],
    "surveys": [["173", "2"], ["173", "2H"]],
    "date_start": "01-Jan-1975",
    "date_end": "01-Dec-2026",
}


def _pdf_json(start: str = "01-Jan-1975", end: str = "01-Dec-2026", count: int = 42, header: bool = True) -> bytes:
    """A small official-style certificate: header with the search period, footer with the entry count."""
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    pdf.drawString(40, 800, "Certificate of Encumbrance on Property")
    pdf.drawString(40, 785, "S.R.O /: Trichy Joint 1    Date /: 02-Dec-2026")
    if header:
        pdf.drawString(40, 770, "Search Period: %s - %s" % (start, end))
    pdf.drawString(40, 755, "Number of Entries: %s" % count)
    pdf.save()
    return json.dumps({"base64String": base64.b64encode(buf.getvalue()).decode("ascii")}).encode()


class RecordingTransport:
    def __init__(self, behavior="split"):
        self.behavior = behavior
        self.calls: List[Dict[str, Any]] = []

    def __call__(self, url: str, body: Dict[str, Any], headers: Mapping[str, str]) -> Tuple[int, dict, bytes]:
        self.calls.append({"url": url, "body": body, "header_names": sorted(headers.keys())})
        assert "deviceUUID" in headers
        start = body.get("ecPeriodStartDate")
        end = body.get("ecPeriodEndDate")
        if self.behavior == "unreachable":
            from engines.engine_b.ec_rest_http import RestHttpError, KIND_UNREACHABLE
            raise RestHttpError(KIND_UNREACHABLE, "connection refused")
        if self.behavior == "daily_limit":
            return 200, {"Content-Type": "application/json"}, json.dumps({"errorcode": 1015}).encode()
        if self.behavior == "split":
            if start == "01-Jan-1975" and end == "01-Dec-2026":
                return 200, {"Content-Type": "application/json;char=utf-8; charset=UTF-8"}, b""
            return 200, {"Content-Type": "application/json;char=utf-8; charset=UTF-8"}, _pdf_json(start, end)
        if self.behavior == "small":
            return 200, {"Content-Type": "application/json"}, _pdf_json(start, end, 42)
        if self.behavior == "over_limit_pdf":
            count = 200 if (start, end) == ("01-Jan-1975", "01-Dec-2026") else 60
            return 200, {"Content-Type": "application/json"}, _pdf_json(start, end, count)
        if self.behavior == "wrong_header":
            return 200, {"Content-Type": "application/json"}, _pdf_json("01-Jan-1999", "01-Dec-2001", 5)
        raise AssertionError("unknown behavior")


def _client(behavior="split") -> tuple[RestEcClient, RecordingTransport]:
    transport = RecordingTransport(behavior)
    # UUID is a dummy for tests; never printed by the runner.
    client = RestEcClient(device_uuid="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", transport=transport)
    return client, transport


def test_skips_website_only_village_spelling():
    units, skipped = official_village_units(UNION, VILLAGE_IDS)
    names = [u.village_name for u in units]
    assert names == ["K-Abishekapuram", "Ward -AG (K.Abishekapuram)"]
    assert "K.Abishekapuram" in skipped
    beans = sum(len(u.surveys) for u in units)
    assert beans == 4  # two official villages x two surveys


def test_empty_200_date_splits_and_saves_official_pdfs(tmp_path):
    client, transport = _client("split")
    logs: List[str] = []
    summary = run_rest_union_queries(
        [UNION],
        downloads_dir=str(tmp_path),
        client=client,
        village_ids=VILLAGE_IDS,
        log=logs.append,
        today=date(2026, 12, 2),
    )
    assert summary["status"] == STATUS_OK
    assert len(summary["pdf_paths"]) >= 2
    for path in summary["pdf_paths"]:
        assert Path(path).is_file()
        assert Path(path).read_bytes().startswith(b"%PDF")
        assert path.endswith(".pdf")
        assert "_fullwidth" not in Path(path).name  # official files stay official
    # Tier 1 is the full period. It overflowed, so two halves were checked. Never MailEC.
    first = transport.calls[0]["body"]
    assert (first["ecPeriodStartDate"], first["ecPeriodEndDate"]) == ("01-Jan-1975", "01-Dec-2026")
    assert len(transport.calls) == 3
    right, left = transport.calls[1]["body"], transport.calls[2]["body"]  # newest half first
    assert left["ecPeriodStartDate"] == "01-Jan-1975" and right["ecPeriodEndDate"] == "01-Dec-2026"
    assert first["sroId"] == "20445"
    assert len(first["frmECSurveyBeans"]) == 4
    joined_log = "\n".join(logs)
    assert "TIER 0" in joined_log and "TIER 1" in joined_log and "TIER 2" in joined_log
    assert "TIER 3" in joined_log and "TIER 4" in joined_log
    villages = {b["villageName"] for b in first["frmECSurveyBeans"]}
    assert villages == {"K-Abishekapuram", "Ward -AG (K.Abishekapuram)"}
    assert "K.Abishekapuram" not in villages
    assert all("MailEC" not in (c["url"] + json.dumps(c["body"])) for c in transport.calls)
    joined = "\n".join(logs)
    assert "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee" not in joined
    assert "deviceUUID" not in joined
    assert "MailEC" not in joined or "never" in joined.lower()


def test_unreachable_falls_back(tmp_path):
    client, _ = _client("unreachable")
    summary = run_rest_union_queries(
        [UNION],
        downloads_dir=str(tmp_path),
        client=client,
        village_ids=VILLAGE_IDS,
        today=date(2026, 12, 2),
    )
    assert summary["status"] == STATUS_FALLBACK
    assert summary["reason"] == REASON_UNREACHABLE
    assert summary["pdf_paths"] == []


def test_daily_limit_does_not_fallback(tmp_path):
    client, _ = _client("daily_limit")
    summary = run_rest_union_queries(
        [UNION],
        downloads_dir=str(tmp_path),
        client=client,
        village_ids=VILLAGE_IDS,
        today=date(2026, 12, 2),
    )
    assert summary["status"] == STATUS_FAILED
    assert summary["reason"] == REASON_DAILY_LIMIT


def test_office_name_resolves_from_the_official_list_and_villages_load_before_search(tmp_path):
    calls = []

    def transport(url, body, headers):
        calls.append((url, dict(body)))
        if url.endswith("loadVillage"):
            payload = [{"optionText": "K-Abishekapuram", "optionValue": "17908"}]
            return 200, {"Content-Type": "application/json"}, json.dumps(payload).encode()
        return 200, {"Content-Type": "application/json"}, _pdf_json(body["ecPeriodStartDate"], body["ecPeriodEndDate"], 7)

    union = {
        "query_id": "UQ_01_Trichy_Joint_1",
        "sro_name": "Trichy Joint 1",
        "deed_villages": ["K-Abishekapuram"],
        "village_meta": [{"village": "K-Abishekapuram", "portal_option": "K-Abishekapuram"}],
        "surveys": [["173", "2"]],
        "date_start": "01-Jan-1975",
        "date_end": "04-Dec-2026",
    }
    assert sro_id_from_plan(union) == "20445"
    client = RestEcClient(device_uuid="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", transport=transport)
    summary = run_rest_union_queries(
        [union], downloads_dir=str(tmp_path), client=client, village_ids={},
        log=lambda m: None, today=date(2026, 12, 4),
    )
    assert summary["status"] == STATUS_OK
    assert calls[0][0].endswith("loadVillage") and calls[0][1]["sroId"] == "20445"
    search = calls[1][1]
    assert search["sroId"] == "20445"
    assert (search["ecPeriodStartDate"], search["ecPeriodEndDate"]) == ("01-Jan-1975", "03-Dec-2026")
    assert len(calls) == 2


def test_unknown_office_name_does_not_call_the_portal(tmp_path):
    calls = []

    def transport(url, body, headers):
        calls.append(url)
        raise AssertionError("must not call the portal for an unknown office")

    union = dict(UNION)
    union.pop("sro_id")
    union["sro_name"] = "Not A Real Office"
    client = RestEcClient(device_uuid="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", transport=transport)
    summary = run_rest_union_queries(
        [union], downloads_dir=str(tmp_path), client=client, village_ids=VILLAGE_IDS,
        today=date(2026, 12, 4),
    )
    assert summary["status"] == STATUS_FALLBACK
    assert summary["reason"] == REASON_REPEATED_ERROR
    assert calls == []


def test_normalize_ec_route_defaults_to_rest(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_ROUTE", raising=False)
    assert normalize_ec_route(None) == EC_ROUTE_REST
    assert normalize_ec_route("website") == EC_ROUTE_WEBSITE
    monkeypatch.setenv("AI_LEGAL_EC_ROUTE", "website")
    assert normalize_ec_route(None) == EC_ROUTE_WEBSITE


def test_rest_stage_not_started_under_pytest_without_client():
    assert rest_stage_allowed(simulate_live_portal=False, rest_client=None, in_pytest=True) is False
    assert rest_stage_allowed(simulate_live_portal=True, rest_client=None, in_pytest=False) is False
    assert rest_stage_allowed(simulate_live_portal=False, rest_client=object(), in_pytest=True) is True
    assert rest_stage_allowed(simulate_live_portal=False, rest_client=None, in_pytest=False) is True



def _run(tmp_path, behavior, **kw):
    client, transport = _client(behavior)
    logs: List[str] = []
    summary = run_rest_union_queries(
        [UNION], downloads_dir=str(tmp_path), client=client, village_ids=VILLAGE_IDS,
        log=logs.append, today=date(2026, 12, 2), **kw,
    )
    return summary, transport, logs


def test_under_the_limit_full_period_is_one_call_and_one_pdf(tmp_path):
    summary, transport, _ = _run(tmp_path, "small")
    assert summary["status"] == STATUS_OK
    assert len(transport.calls) == 1
    body = transport.calls[0]["body"]
    assert (body["ecPeriodStartDate"], body["ecPeriodEndDate"]) == ("01-Jan-1975", "01-Dec-2026")
    assert len(summary["pdf_paths"]) == 1
    query = summary["queries"][0]
    assert query["total_entries"] == 42 and query["portal_hits"] == 1
    assert query["windows"][0]["verification"] == "header period matches"


def test_a_pdf_over_the_limit_is_not_kept_and_the_period_is_halved(tmp_path):
    summary, transport, logs = _run(tmp_path, "over_limit_pdf")
    assert summary["status"] == STATUS_OK
    assert len(transport.calls) == 3
    assert len(summary["pdf_paths"]) == 2
    assert all("1975_to_01Dec2026" not in p and "01Jan1975_to_01Dec2026" not in p for p in summary["pdf_paths"])
    assert summary["queries"][0]["total_entries"] == 120


def test_a_pdf_for_the_wrong_dates_is_not_accepted(tmp_path):
    summary, transport, _ = _run(tmp_path, "wrong_header")
    assert summary["status"] == STATUS_FAILED
    assert summary["reason"] == "WINDOW_MISMATCH"
    assert summary["pdf_paths"] == []


def test_no_hits_left_stops_before_the_portal_is_called(tmp_path):
    from ec_request_ledger import RequestLedger
    ledger = RequestLedger(str(tmp_path / "ledger.json"), budget=0)
    summary, transport, _ = _run(tmp_path, "small", ledger=ledger)
    assert summary["status"] == STATUS_FAILED
    assert summary["reason"] == "BUDGET_EXHAUSTED"
    assert transport.calls == []


def test_each_search_is_counted_in_the_daily_ledger(tmp_path):
    from ec_request_ledger import RequestLedger
    ledger = RequestLedger(str(tmp_path / "ledger.json"), budget=100)
    summary, transport, _ = _run(tmp_path, "split", ledger=ledger)
    assert summary["status"] == STATUS_OK
    assert ledger.snapshot()["search"] == len(transport.calls) == 3


def test_planner_propagates_sro_id_for_dindugal_235_2021_and_rest_attempts_fetch(monkeypatch, tmp_path):
    """Regression for job 20261204_001534_0d0e65 (UQ_01_Dindugal_Joint_I has no sro_id)."""
    from engines.engine_b.ec_matrix_planner import ECMatrixPlanner

    fixture = json.loads(
        (Path(__file__).resolve().parent / "fixtures" / "ec_rest" / "dindugal_235_2021_sanitized.json")
        .read_text(encoding="utf-8")
    )
    run_dir = tmp_path / "run_235_2021"
    root_deed_dir = run_dir / "deeds" / "01_Root_Doc_235_2021"
    root_deed_dir.mkdir(parents=True)
    (run_dir / "01_portal_summary.json").write_text(
        json.dumps(fixture["root_portal_summary"]), encoding="utf-8"
    )
    (run_dir / "02_pdf_detailed_extraction.json").write_text(
        json.dumps(fixture["root_pdf_extraction"]), encoding="utf-8"
    )
    (root_deed_dir / "01_portal_summary.json").write_text(
        json.dumps(fixture["root_portal_summary"]), encoding="utf-8"
    )
    (root_deed_dir / "02_pdf_detailed_extraction.json").write_text(
        json.dumps(fixture["root_pdf_extraction"]), encoding="utf-8"
    )
    for pr in fixture["pr_pdf_extractions"]:
        pr_dir = run_dir / "deeds" / pr["folder"]
        pr_dir.mkdir(parents=True)
        pr_summary = dict(fixture["root_portal_summary"], doc_no=pr["doc_no"], year=pr["year"])
        (pr_dir / "01_portal_summary.json").write_text(json.dumps(pr_summary), encoding="utf-8")
        pr_extract = {
            "success": True,
            "document_metadata": {
                "sro_name": "Dindugal Joint I",
                "sro_name_provenance": "deed_header",
                "sro_names": ["Dindugal Joint I"],
            },
            "entries": [
                {
                    "entry_index": 1,
                    "registration_particulars": {
                        "document_number": pr["doc_no"],
                        "registration_year": pr["year"],
                        "document_id": f"{pr['doc_no']}/{pr['year']}",
                        "nature_of_deed": "Sale deed",
                        "dates": {"registration_date": f"01-Jan-{pr['year']}"},
                    },
                    "schedules": [
                        {
                            "schedule_id": "Schedule 1",
                            "property_type": "Agricultural Land",
                            "village": "Seelapadi",
                            "survey_number": {
                                "raw": f"{s}/{sub}",
                                "survey": s,
                                "subdivision": sub,
                            },
                        }
                        for s, sub in pr["surveys"]
                    ],
                }
            ],
        }
        (pr_dir / "02_pdf_detailed_extraction.json").write_text(json.dumps(pr_extract), encoding="utf-8")

    # Even if master-catalog lookup returned empty, portal sro_id must propagate from 01_portal_summary.json.
    monkeypatch.setattr("sro_availability.official_sro_id", lambda _name: "")

    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run_dir))
    assert len(plan["union_queries"]) == 1
    uq = plan["union_queries"][0]
    assert uq["query_id"] == "UQ_01_Dindugal_Joint_I"
    assert uq["sro_name"] == "Dindugal Joint I"
    assert uq["sro_id"] == "20257:1"
    assert plan["harvested_envelope"]["search_sro"]["sro_id"] == "20257:1"
    assert plan["harvested_envelope"]["sros_by_era"][0]["sro_id"] == "20257:1"
    assert sro_id_from_plan(uq, plan["harvested_envelope"]) == "20257"

    calls: List[Tuple[str, Dict[str, Any]]] = []

    def fake_transport(url: str, body: Dict[str, Any], headers: Mapping[str, str]):
        calls.append((url, dict(body)))
        if url.endswith("loadVillage"):
            return (
                200,
                {"Content-Type": "application/json"},
                json.dumps([{"optionText": "Seelapadi", "optionValue": "17777"}]).encode("utf-8"),
            )
        pdf_bytes = FIXTURE_PDF.read_bytes()
        return 200, {"Content-Type": "application/json"}, json.dumps(
            {"base64String": base64.b64encode(pdf_bytes).decode("ascii")}
        ).encode("utf-8")

    monkeypatch.setattr(
        "engines.engine_b.ec_rest_runner.parse_search_period_from_text",
        lambda _t: ("01-Jan-1975", "03-Dec-2026"),
    )
    client = RestEcClient(device_uuid="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", transport=fake_transport)
    logs: List[str] = []
    summary = run_rest_union_queries(
        plan["union_queries"],
        downloads_dir=str(tmp_path / "dl"),
        client=client,
        village_ids={},
        harvested_envelope=plan["harvested_envelope"],
        log=logs.append,
        today=date(2026, 12, 4),
    )

    assert summary["status"] == STATUS_OK
    assert not any("has no sro_id" in line for line in logs)
    assert len(summary["pdf_paths"]) == 1
    assert any(u.endswith("loadVillage") and b["sroId"] == "20257" for u, b in calls)
    assert any(u.endswith("surveyWise") and b["sroId"] == "20257" for u, b in calls)


def test_official_catalog_unwraps_zone_district_sro_hierarchy(monkeypatch):
    import engines.sro_availability as sa

    monkeypatch.setattr(sa, "_OFFICIAL_NAMES", None)
    monkeypatch.setattr(sa, "_OFFICIAL_IDS", None)
    assert sa.official_sro_id("Dindugal Joint I") == "20257:1"

