"""Device-side session: captcha prompt interface, ledger budget, window cache, ingest, extractor flags.

All offline. No portal calls. Test fixtures never represent real session secrets.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from ec_captcha import (
    CAPTCHA_UNSOLVED,
    FixedSolver,
    OCR_MAX_ATTEMPTS,
    captcha_mode,
    fetch_captcha_image,
    sanitize_captcha_text,
    set_captcha_solver,
    solve_and_verify_session_captcha,
    verify_captcha,
)
from ec_count_first import CERTIFIED, ECCountFirstRunner, INCOMPLETE_COUNT_MISMATCH
from ec_ingest import ingest_client_windows
from ec_portal_client import ECPortalClient
from ec_request_ledger import RequestLedger
from ec_window_cache import ECWindowCache, build_key, is_immutable_past_window
from pdf_deterministic_extractor import PDFDeterministicExtractor as PX

from test_ec_final_output import _min_pdf


class _Resp:
    def __init__(self, content=b"", text="", status_code=200):
        self.content = content
        self.text = text
        self.status_code = status_code


class _Sess:
    def __init__(self, image=b"\x89PNG-fake-image", accept=True):
        self.image = image
        self.accept = accept
        self.gets = []
        self.posts = []

    def get(self, url, **kwargs):
        self.gets.append(url)
        return _Resp(content=self.image, status_code=200)

    def post(self, url, data=None, **kwargs):
        self.posts.append({"url": url, "data": data})
        return _Resp(text="#true#" if self.accept else "#false#")


def test_sanitize_captcha_and_mode(monkeypatch):
    assert sanitize_captcha_text("ab12cd") == "AB12CD"   # portal captcha is always capitals
    assert sanitize_captcha_text("ab") == ""
    assert sanitize_captcha_text("ab-12-cd") == "AB12CD"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "ocr")
    assert captcha_mode() == "ocr"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "")
    assert captcha_mode() == "auto"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "human")
    assert captcha_mode() == "manual"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "human_then_ocr")
    assert captcha_mode() == "auto"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "manual")
    assert captcha_mode() == "manual"


def test_verify_captcha_does_not_require_logging_the_code():
    sess = _Sess(accept=True)
    assert verify_captcha(sess, "csrf-token", "AB12CD") is True
    assert "AB12CD" in sess.posts[0]["url"]  # portal transport (not a log)
    sess2 = _Sess(accept=False)
    assert verify_captcha(sess2, "csrf-token", "AB12CD") is False
    assert fetch_captcha_image(sess) == b"\x89PNG-fake-image"


def test_pluggable_solver_and_no_code_in_logs(monkeypatch):
    logs = []
    solver = FixedSolver("AB12CD")
    set_captcha_solver(solver)
    try:
        sess = _Sess(image=b"\x89PNG-official", accept=True)
        monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "human")
        code = ECPortalClient._solve_session_captcha(sess, "csrf-token", log_callback=logs.append)
        assert code == "AB12CD"
        assert solver.calls == 1
        blob = "\n".join(logs)
        assert "AB12CD" not in blob
        assert "csrf-token" not in blob
        assert "accepted" in blob.lower()
    finally:
        set_captcha_solver(None)


def test_ledger_status_line_and_refuses_to_exceed(tmp_path):
    led = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=3)
    assert "0 / 3" in led.status_line()
    led.record("search")
    led.record("print")
    snap = led.record("download")
    assert snap["accepted"] is True and snap["total"] == 3 and snap["remaining"] == 0
    refused = led.record("session")
    assert refused["accepted"] is False and refused["refused"] is True
    assert refused["total"] == 3
    saved = json.loads((tmp_path / "ec_request_ledger.json").read_text(encoding="utf-8"))
    day = refused["day"]
    assert saved["days"][day]["total"] == 3
    assert saved["days"][day].get("session", 0) == 0


def test_window_cache_only_certified_past_and_sha256(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_LEGAL_EC_WINDOW_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("AI_LEGAL_EC_WINDOW_CACHE", "1")
    cache = ECWindowCache(str(tmp_path / "cache"))
    pdf = _min_pdf(tmp_path / "w.pdf", "Certificate of Encumbrance on Property")
    as_on = "01-Dec-2026"
    assert is_immutable_past_window("31-Dec-2020", as_on)
    assert not is_immutable_past_window("01-Dec-2026", as_on)

    miss_tail = cache.put(
        "20445:1", ["Kattur"], [["173", "2H"]],
        "01-Jan-2020", "01-Dec-2026", str(pdf),
        phase1_count=10, as_on_date=as_on, status="CERTIFIED",
    )
    assert miss_tail is None

    miss_status = cache.put(
        "20445:1", ["Kattur"], [["173", "2H"]],
        "01-Jan-2010", "31-Dec-2015", str(pdf),
        phase1_count=10, as_on_date=as_on, status="COUNTED",
    )
    assert miss_status is None

    stored = cache.put(
        "20445:1", ["Kattur"], [["173", "2H"]],
        "01-Jan-2010", "31-Dec-2015", str(pdf),
        phase1_count=10, as_on_date=as_on, status="CERTIFIED",
    )
    assert stored and stored["pdf_sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    dest = tmp_path / "out" / "copy.pdf"
    hit = cache.get(
        "20445:1", ["Kattur"], [["173", "2H"]],
        "01-Jan-2010", "31-Dec-2015", str(dest), as_on_date=as_on,
    )
    assert hit and hit["cache_hit"] is True
    assert dest.is_file()
    assert hit["pdf_sha256"] == hashlib.sha256(dest.read_bytes()).hexdigest()

    # Key is stable regardless of village/survey order
    assert build_key("A", ["b", "a"], [["2", "H"], ["1", ""]], "s", "e") == \
        build_key("A", ["a", "b"], [["1", ""], ["2", "H"]], "s", "e")


def test_count_first_reuses_certified_cache_without_portal(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_LEGAL_EC_WINDOW_CACHE", "1")
    monkeypatch.setenv("AI_LEGAL_EC_WINDOW_CACHE_DIR", str(tmp_path / "cache"))
    pdf = _min_pdf(tmp_path / "src.pdf", "Certificate of Encumbrance on Property")
    as_on = "01-Dec-2026"
    ECWindowCache(str(tmp_path / "cache")).put(
        "Trichy Joint 1", ["Kattur"], [["173", "2H"]],
        "01-Jan-2010", "31-Dec-2015", str(pdf),
        phase1_count=2, as_on_date=as_on, status="CERTIFIED",
    )
    calls = []

    def boom(**kwargs):
        calls.append(kwargs)
        raise AssertionError("portal download must not run on a cache hit")

    def count_fn(path):
        return {"unique": 2, "in_window_unique": 2, "out_window_unique": 0, "entries": 2}

    runner = ECCountFirstRunner(
        search_fn=boom,
        download_fn=boom,
        plan_path=str(tmp_path / "ec_query_plan.json"),
        pdf_dir=str(tmp_path / "pdfs"),
        count_pdf_fn=count_fn,
        as_on_date=as_on,
        log_callback=lambda m: None,
        user_log=lambda m: None,
    )
    runner.plan["as_on_date"] = as_on
    runner.as_on_date = as_on
    rec = {
        "sro_name": "Trichy Joint 1",
        "villages": ["Kattur"],
        "surveys": [["173", "2H"]],
        "warnings": [],
        "windows": [],
    }
    w = {"date_start": "01-Jan-2010", "date_end": "31-Dec-2015", "search_count": 2}
    rec["windows"].append(w)
    runner._download_window(rec, "UQ_01", w)
    assert calls == []
    assert w["status"] == CERTIFIED
    assert w.get("print_meta", {}).get("cache_hit") is True


def test_ingest_certifies_in_window_and_merges_master(tmp_path):
    w1 = _min_pdf(tmp_path / "a.pdf", "Certificate of Encumbrance on Property window A")
    w2 = _min_pdf(tmp_path / "b.pdf", "Certificate of Encumbrance on Property window B")
    run = tmp_path / "run_ingest"

    def count_fn(path):
        return {"unique": 3, "in_window_unique": 3, "out_window_unique": 0, "entries": 3}

    result = ingest_client_windows(
        run_dir=str(run),
        windows=[
            {
                "pdf": str(w1),
                "date_start": "01-Jan-2010",
                "date_end": "31-Dec-2015",
                "phase1_count": 3,
                "sro_name": "Trichy Joint 1",
                "villages": ["Kattur"],
                "surveys": [["173", "2H"]],
            },
            {
                "pdf": str(w2),
                "date_start": "01-Jan-2016",
                "date_end": "31-Dec-2018",
                "phase1_count": 3,
                "sro_name": "Trichy Joint 1",
                "villages": ["Kattur"],
                "surveys": [["173", "2H"]],
            },
        ],
        as_on_date="01-Dec-2026",
        sro_name="Trichy Joint 1",
        log_callback=lambda m: None,
        count_pdf_fn=count_fn,
    )
    assert result["certified_windows"] == 2
    assert all(row["status"] == CERTIFIED for row in result["windows"])
    assert result["master_ec"] and Path(result["master_ec"]).is_file()
    assert "Master_Property_EC_" in Path(result["master_ec"]).name
    assert Path(result["ledger"]).is_file()
    assert Path(result["ledger"]).name == "Final_EC_Ledger.json"


def test_ingest_mismatch_is_not_certified(tmp_path):
    pdf = _min_pdf(tmp_path / "c.pdf", "Certificate of Encumbrance on Property")
    result = ingest_client_windows(
        run_dir=str(tmp_path / "run_bad"),
        windows=[{
            "pdf": str(pdf),
            "date_start": "01-Jan-2010",
            "date_end": "31-Dec-2015",
            "phase1_count": 9,
        }],
        as_on_date="01-Dec-2026",
        log_callback=lambda m: None,
        count_pdf_fn=lambda p: {"unique": 2, "in_window_unique": 2, "out_window_unique": 0, "entries": 2},
    )
    assert result["windows"][0]["status"] == INCOMPLETE_COUNT_MISMATCH
    assert result["certified_windows"] == 0


def test_extractor_zwsp_sha256_parse_quality_and_nil_pr(tmp_path):
    # ZWSP / BOM stripped
    dirty = "\u200bமேற்கு\ufeff"
    assert "\u200b" not in PX.normalize_tamil_unicode(dirty)
    assert "\ufeff" not in PX.normalize_tamil_unicode(dirty)

    assert PX._parse_pr_string("NIL") == []
    assert PX._parse_pr_string("இல்லை") == []
    assert PX._parse_pr_string("none") == []
    assert PX._parse_pr_string("1572/2007")[0]["formatted"] == "1572/2007"

    empty = PX._parse_quality({"parties": {}, "schedules": [], "pr_lineage": {}})
    assert empty["all_parties_found"] is False
    assert empty["pr_found"] is False
    assert any("PARTIES_INCOMPLETE" in w for w in empty["warnings"])

    pdf = _min_pdf(tmp_path / "e.pdf", "Certificate of Encumbrance on Property")
    extracted = PX.extract_from_pdf(str(pdf))
    assert extracted["pdf_sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert len(extracted["pdf_sha256"]) == 64


def test_app_budget_line_reads_ledger(tmp_path, monkeypatch):
    import ai_legal_app as app
    # Point the helper at a temp repo-like output dir
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "OUTPUT_SUBDIR", "output")
    (tmp_path / "output").mkdir()
    (tmp_path / "engines" / "engine_b").mkdir(parents=True)
    line = app.portal_budget_line(tmp_path)
    assert "Portal hits today" in line
    assert "/ " in line


class _SessNth:
    """Accept checkCaptcha only after `fail_first` posts."""
    def __init__(self, image=b"\x89PNG-official", fail_first=0):
        self.image = image
        self.fail_first = fail_first
        self.posts = []
        self.gets = []

    def get(self, url, **kwargs):
        self.gets.append(url)
        return _Resp(content=self.image, status_code=200)

    def post(self, url, data=None, **kwargs):
        self.posts.append({"url": url, "data": data})
        ok = len(self.posts) > self.fail_first
        return _Resp(text="#true#" if ok else "#false#")


def test_auto_ocr_succeeds_on_first_attempt(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    logs = []
    sess = _SessNth(fail_first=0)
    code = solve_and_verify_session_captcha(
        sess, "csrf-token", log_callback=logs.append,
        ocr_fn=lambda img: "AB12CD",
        human=FixedSolver("SHOULDNOTUSE"),
    )
    assert code == "AB12CD"
    # refresh-first: one discarded GET (page-load image) + one fresh GET that is solved
    assert len(sess.gets) == 2 and len(sess.posts) == 1
    blob = "\n".join(logs)
    assert "AB12CD" not in blob and "csrf-token" not in blob
    assert "OCR" in blob and "accepted" in blob.lower()


def test_auto_five_ocr_then_human(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    logs = []
    ocr_calls = {"n": 0}

    def fake_ocr(img):
        ocr_calls["n"] += 1
        return "XXXXXX"

    human = FixedSolver("AB12CD")
    sess = _SessNth(fail_first=OCR_MAX_ATTEMPTS)
    led = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=20)
    code = solve_and_verify_session_captcha(
        sess, "csrf-token", log_callback=logs.append,
        ocr_fn=fake_ocr, human=human, ledger=led,
    )
    assert code == "AB12CD"
    assert ocr_calls["n"] == OCR_MAX_ATTEMPTS
    assert human.calls == 1
    assert led.get_breaker() is None
    assert led._failure_count() == 0
    blob = "\n".join(logs)
    assert "AB12CD" not in blob and "XXXXXX" not in blob
    assert "typed" in blob.lower() or "falling back" in blob.lower()


def test_auto_no_display_after_ocr_is_unsolved(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    monkeypatch.setattr("ec_captcha.display_available", lambda: False)
    logs = []
    led = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=20)
    sess = _SessNth(fail_first=99)
    set_captcha_solver(None)
    code = solve_and_verify_session_captcha(
        sess, "csrf-token", log_callback=logs.append,
        ocr_fn=lambda img: "XXXXXX", ledger=led,
    )
    assert code is None
    blob = "\n".join(logs)
    assert CAPTCHA_UNSOLVED in blob
    assert "XXXXXX" not in blob
    assert led.get_breaker() is None
    assert led._failure_count() == 0
