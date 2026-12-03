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


def _pdf_json() -> bytes:
    raw = FIXTURE_PDF.read_bytes()
    return json.dumps({"base64String": base64.b64encode(raw).decode("ascii")}).encode()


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
            return 200, {"Content-Type": "application/json;char=utf-8; charset=UTF-8"}, _pdf_json()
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
    # The full 1975–yesterday range is not sent. The first call is a short slice
    # that is already under the record limit. Never MailEC.
    first = transport.calls[0]["body"]
    assert first["sroId"] == "20445"
    assert first["ecPeriodStartDate"] == "01-Jan-1975"
    assert first["ecPeriodEndDate"] != "01-Dec-2026"
    assert len(first["frmECSurveyBeans"]) == 4
    assert all(c["body"]["ecPeriodEndDate"] != "01-Dec-2026" or c["body"]["ecPeriodStartDate"] != "01-Jan-1975"
               for c in transport.calls)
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
        return 200, {"Content-Type": "application/json"}, _pdf_json()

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
    assert search["ecPeriodEndDate"] != "04-Dec-2026"
    assert search["ecPeriodStartDate"] == "01-Jan-1975"
    assert all(c[1].get("ecPeriodEndDate") != "04-Dec-2026" for c in calls[1:])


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
