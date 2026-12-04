"""The per-run urban TSLR step. Fake portal and a synthetic ruled PDF; no network and no real owner data."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
for p in (REPO, REPO / "engines", REPO / "engines" / "engine_r"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

pytest.importorskip("reportlab")
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A3, landscape  # noqa: E402
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle  # noqa: E402

from nilam_tslr_flow import (  # noqa: E402
    ERROR, FETCHED, NOT_FETCHED, REJECTED, SKIPPED_NOT_URBAN, fetch_urban_tslr_for_run, ward_matches_deed,
)
from engines.engine_r.nilam_tslr_http import NilamTslrClient  # noqa: E402
from test_nilam_tslr import FakeTransport  # noqa: E402
from test_nilam_tslr_parse import _row  # noqa: E402

TABLE = {"entries": [{"district": "Tiruchirappalli", "taluk": "Tiruchirappalli West", "ward_letters": "AG",
                      "village": "K.Abishekapuram",
                      "codes": {"district": "15", "taluk": "01", "town": "002", "ward": "017"}}]}


def _pdf_bytes(tmp_path, ward="AG K. ABISHEKAPURAM (P)", survey="13", sub="0"):
    path = tmp_path / "cert.pdf"
    style = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 6)])
    head = Table([["District: Tiruchirappalli", "Taluk: Tiruchirappalli West",
                   "Town: Tiruchirappalli City Corp. -Ponmalai Zone", "Ward: %s" % ward, "Block: 0014"]], style=style)
    row = [c.replace("\n", " ") for c in _row(survey=survey, sub=sub, old="173-2H")]
    SimpleDocTemplate(str(path), pagesize=landscape(A3)).build([head, Table([row], style=style)])
    return path.read_bytes()


def _run_dir(tmp_path, ward_text="Ward -AG (K.Abishekapuram)", raw="Ward AG, Block 14, T.S.No 13, Old S.F.No 173/2H"):
    run = tmp_path / "run"
    run.mkdir()
    extraction = {"entries": [{"registration_particulars": {"sro_name": "Tiruchirappalli Joint 1"}, "schedules": [{
        "district": "Trichy", "taluk": "Tiruchirappalli West", "village": ward_text, "raw_text": raw}]}]}
    (run / "02_pdf_detailed_extraction.json").write_text(json.dumps(extraction), encoding="utf-8")
    return run


@pytest.fixture
def ward_table(tmp_path, monkeypatch):
    path = tmp_path / "wards.json"
    path.write_text(json.dumps(TABLE), encoding="utf-8")
    monkeypatch.setenv("AI_LEGAL_NILAM_WARD_TABLE", str(path))
    return path


def _client(transport):
    return NilamTslrClient(transport, pause_s=0, sleep=lambda s: None)


def test_matching_certificate_is_handed_to_the_revenue_cross_check(tmp_path, ward_table):
    run = _run_dir(tmp_path)
    transport = FakeTransport(pdf=_pdf_bytes(tmp_path))
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == FETCHED, out
    assert out["header_check"] == "VERIFIED" and out["ward_matches_deed"] is True
    kept = list((run / "revenue_records").iterdir())
    assert len(kept) == 1 and kept[0].name.startswith("TSLR_EXTRACT__nilam_")
    assert json.loads((run / "revenue_fetch.json").read_text(encoding="utf-8"))["status"] == FETCHED
    assert len(transport.gets) == 1


def test_certificate_for_a_different_ward_is_rejected_and_not_used(tmp_path, ward_table):
    run = _run_dir(tmp_path)
    transport = FakeTransport(pdf=_pdf_bytes(tmp_path, ward="X K. ABISHEKAPURAM (P)"))
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == REJECTED and out["ward_matches_deed"] is False
    assert not (run / "revenue_records").exists()
    assert (run / "revenue_downloads").is_dir()


def test_certificate_with_wrong_survey_is_rejected(tmp_path, ward_table):
    run = _run_dir(tmp_path)
    transport = FakeTransport(pdf=_pdf_bytes(tmp_path, survey="14"))
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == REJECTED and out["mismatches"]


def test_unknown_town_asks_a_question_and_downloads_nothing(tmp_path, monkeypatch):
    empty = tmp_path / "none.json"
    empty.write_text(json.dumps({"entries": []}), encoding="utf-8")
    monkeypatch.setenv("AI_LEGAL_NILAM_WARD_TABLE", str(empty))
    run = _run_dir(tmp_path)
    transport = FakeTransport(pdf=_pdf_bytes(tmp_path))
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == NOT_FETCHED and out["reason"] == "needs_choice"
    assert out["question"]["field"] == "town" and out["question"]["candidates"]
    assert not transport.gets and not all(u.endswith("getTSLRExtractPdf") for u, _, _ in transport.posts)
    assert all(not u.endswith("getTSLRExtractPdf") for u, _, _ in transport.posts)


def test_an_answered_choice_is_remembered_after_a_verified_download(tmp_path, monkeypatch):
    empty = tmp_path / "wards.json"
    empty.write_text(json.dumps({"entries": []}), encoding="utf-8")
    monkeypatch.setenv("AI_LEGAL_NILAM_WARD_TABLE", str(empty))
    run = _run_dir(tmp_path)
    transport = FakeTransport(pdf=_pdf_bytes(tmp_path))
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport),
                                   choices={"town_code": "002", "ward_code": "17", "subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == FETCHED and out["request_source"] == "your choice"
    saved = json.loads(empty.read_text(encoding="utf-8"))["entries"]
    assert len(saved) == 1 and saved[0]["codes"]["ward"] == "017"


def test_rural_deed_is_skipped_without_any_portal_call(tmp_path, ward_table):
    run = _run_dir(tmp_path, ward_text="Karumandapam", raw="S.F.No 173/2H, Karumandapam village")
    transport = FakeTransport()
    out = fetch_urban_tslr_for_run(str(run), client=_client(transport), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == SKIPPED_NOT_URBAN and not transport.posts


def test_missing_deed_data_and_portal_failure_never_raise(tmp_path, ward_table):
    empty_run = tmp_path / "empty"
    empty_run.mkdir()
    assert fetch_urban_tslr_for_run(str(empty_run), client=_client(FakeTransport()), choices={})["reason"] == "no_deed_data"

    run = _run_dir(tmp_path)
    out = fetch_urban_tslr_for_run(str(run), client=_client(FakeTransport(pdf=b"not a pdf")), choices={"subdivno": "0"}, log=lambda *_: None)
    assert out["status"] == ERROR and "PDF" in out["message"]


def test_ward_matches_deed_rules():
    assert ward_matches_deed("AG K. ABISHEKAPURAM (P)", "AG", "K.Abishekapuram")
    assert not ward_matches_deed("X K. ABISHEKAPURAM (P)", "AG", "K.Abishekapuram")
    assert not ward_matches_deed("AG PIRATIYUR", "AG", "K.Abishekapuram")
    assert not ward_matches_deed("", "AG", "K.Abishekapuram")
