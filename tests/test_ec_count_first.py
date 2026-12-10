"""Count-first EC fetch (Engine B), daily-limit detection (A + B), bare-survey harvesting and the
30-35 year EC coverage policy (Engine C). All offline with mocked portal responses."""
import json
import os
from datetime import datetime, timedelta

import pytest

import ec_count_first as CF
from ec_count_first import ECCountFirstRunner
from ec_date_splitter import ECDateSplitter as D
from ec_portal_client import ECPortalClient
import ec_portal_client as portal_mod
from ec_matrix_planner import ECMatrixPlanner
from engine_a_core import EngineACore
import ec_engine_orchestrator as orch_mod
from ec_engine_orchestrator import phase1_session_should_rotate, ECEngineOrchestrator
import ec_property_tracer as T
from title_scrutiny_engine import TitleScrutinyEngine, TitleRiskStatus

LIMIT_HTML = "<html><div class='smoke alert'>Maximum Limit of 100 request for 1 day has been exceeded</div></html>"


@pytest.fixture(autouse=True)
def _reset_daily_limit(monkeypatch):
    monkeypatch.setattr(EngineACore, "DAILY_LIMIT_HIT", False)
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(orch_mod.time, "sleep", lambda s: None)
    # These scenarios pin FakePortal windows to the archival 1975 span; product
    # default floor is 1990 (see test_ec_floor_1990_and_ts_fold.py).
    monkeypatch.setenv("AI_LEGAL_EC_START_DATE", "01-Jan-1975")


# ------------------------------------------------------------------ fake portal model
def _dates(n, start="01-Jan-1975", end="14-Nov-2026", dense=None):
    """n documents spread evenly over the period (+ optional dense cluster [(date, k)])."""
    s, e = D.parse_date(start), D.parse_date(end)
    step = (e - s) / max(n, 1)
    out = [(s + step * i).replace(hour=0, minute=0, second=0, microsecond=0) for i in range(n)]
    for d, k in (dense or []):
        out += [D.parse_date(d)] * k
    return out


class FakePortal:
    """Phase-aware fake: count_only=True never writes a PDF; downloads write one.
    error_windows apply only to the download phase (Phase 1 must still obtain the count)."""
    def __init__(self, docs, threshold=200, error_windows=(), pdf_count_delta=None, daily_limit_after=None, count_bias=None, pdf_out_of_window=None):
        self.docs = docs
        self.threshold = threshold
        self.error_windows = set(error_windows)
        self.pdf_count_delta = pdf_count_delta or {}
        self.daily_limit_after = daily_limit_after
        self.count_bias = count_bias or {}
        self.pdf_out_of_window = pdf_out_of_window or {}
        self.calls = []
        self.count_calls = []
        self.download_calls = []
        self.download_sessions = []
        self.pdf_counts = {}

    def _recorded_count(self, start, end, recorded):
        extra = int(self.pdf_out_of_window.get((start, end), 0) or 0)
        if extra:
            return {"unique": recorded + extra, "in_window_unique": recorded,
                    "out_window_unique": extra, "entries": recorded + extra}
        return recorded

    def count(self, start, end):
        s, e = D.parse_date(start), D.parse_date(end)
        return sum(1 for d in self.docs if s <= d <= e) + self.count_bias.get((start, end), 0)

    def __call__(self, start, end, out_pdf_path="", print_attempts=None, count_only=False,
                 expected_count=None, attempt=1, **kw):
        self.calls.append((start, end))
        optimistic = bool(kw.get("optimistic"))
        if self.daily_limit_after is not None and len(self.calls) > self.daily_limit_after:
            return ECPortalClient.daily_limit_result("test")
        c = self.count(start, end)
        if optimistic:
            if c > self.threshold:
                self.count_calls.append((start, end))
                return {"success": False, "overflow": True, "split_needed": True, "portal_record_count": c,
                        "count_field_present": True, "pdf_status": "OVERFLOW", "count_only": True}
            if c == 0:
                self.count_calls.append((start, end))
                return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True,
                        "count_only": True, "pdf_status": "COUNT_ONLY"}
            # Fits in one session: this first search is also the print.
            self.download_calls.append((start, end))
            self.download_sessions.append(id(self) + attempt + len(self.download_calls))
            if (start, end) in self.error_windows:
                return {"success": False, "transient": True, "pdf_status": "PORTAL_TRANSIENT_ERROR",
                        "portal_record_count": c, "count_field_present": True}
            with open(out_pdf_path, "wb") as fp:
                fp.write(b"%PDF-1.4 " + (start + ".." + end).encode() + b"x" * 2000)
            recorded = (expected_count if expected_count is not None else c) + self.pdf_count_delta.get((start, end), 0)
            self.pdf_counts[out_pdf_path] = self._recorded_count(start, end, recorded)
            return {"success": True, "pdf_saved": out_pdf_path, "pdf_status": "CERTIFIED", "portal_record_count": c,
                    "count_field_present": True}
        if count_only:
            self.count_calls.append((start, end))
        else:
            self.download_calls.append((start, end))
            self.download_sessions.append(id(self) + attempt + len(self.download_calls))
        if count_only:
            if c > self.threshold:
                return {"success": False, "overflow": True, "split_needed": True, "portal_record_count": c,
                        "count_field_present": True, "pdf_status": "OVERFLOW", "count_only": True}
            if c == 0:
                return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True,
                        "count_only": True, "pdf_status": "COUNT_ONLY"}
            return {"success": True, "count_only": True, "overflow": False, "split_needed": False,
                    "portal_record_count": c, "count_field_present": True, "pdf_status": "COUNT_ONLY"}
        if c > self.threshold:
            return {"success": False, "overflow": True, "split_needed": True, "portal_record_count": c, "count_field_present": True}
        if c == 0:
            return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True}
        if (start, end) in self.error_windows:
            return {"success": False, "transient": True, "pdf_status": "PORTAL_TRANSIENT_ERROR", "portal_record_count": c,
                    "count_field_present": True}
        with open(out_pdf_path, "wb") as fp:
            fp.write(b"%PDF-1.4 " + (start + ".." + end).encode() + b"x" * 2000)
        # Identity target is the Phase-1 count when provided.
        recorded = (expected_count if expected_count is not None else c) + self.pdf_count_delta.get((start, end), 0)
        self.pdf_counts[out_pdf_path] = self._recorded_count(start, end, recorded)
        return {"success": True, "pdf_saved": out_pdf_path, "pdf_status": "CERTIFIED", "portal_record_count": c,
                "count_field_present": True}


def _runner(tmp_path, portal, **kw):
    kw.setdefault("threshold", 200)
    return ECCountFirstRunner(search_fn=portal, plan_path=str(tmp_path / CF.PLAN_FILENAME), pdf_dir=str(tmp_path),
                              count_pdf_fn=lambda p: portal.pdf_counts.get(p), log_callback=lambda m: None, **kw)


Q = {"query_id": "UQ_01", "sro_name": "Trichy Joint 1", "villages": ["K-Abishekapuram"],
     "surveys": [["173", "2H"], ["173", "2"], ["173", ""]], "date_start": "01-Jan-1975", "date_end": "14-Nov-2026"}


def _tiles(windows, start="01-Jan-1975", end="14-Nov-2026"):
    ws = sorted(windows, key=lambda w: D.parse_date(w["date_start"]))
    cur = D.parse_date(start)
    for w in ws:
        assert D.parse_date(w["date_start"]) == cur
        cur = D.parse_date(w["date_end"]) + timedelta(days=1)
    assert cur == D.parse_date(end) + timedelta(days=1)


# ------------------------------------------------------------------ 1. split recursion + sum
def test_count_first_split_recursion_and_sum(tmp_path):
    portal = FakePortal(_dates(700))
    rec = _runner(tmp_path, portal).run_query(Q)
    assert rec["status"] == "COMPLETE"
    assert all(w["status"] == CF.CERTIFIED and w["search_count"] <= 200 for w in rec["windows"])
    assert sum(w["search_count"] for w in rec["windows"]) == 700
    _tiles(rec["windows"])
    assert not rec["warnings"]
    # first search is the whole 1975..today window, counted without a PDF
    assert portal.calls[0] == ("01-Jan-1975", "14-Nov-2026")
    # only parts still > threshold were re-split: every internal node had count > 200
    leaves = {(w["date_start"], w["date_end"]) for w in rec["windows"]}
    assert all(n["search_count"] > 200 for n in rec["split_tree"] if (n["date_start"], n["date_end"]) not in leaves)


def test_split_sum_mismatch_is_a_coverage_warning(tmp_path):
    portal = FakePortal(_dates(300), count_bias={("01-Jan-1975", "14-Nov-2026"): 5})  # parent says 305
    rec = _runner(tmp_path, portal).run_query(Q)
    mism = [w for w in rec["warnings"] if w["type"] == "SPLIT_COUNT_SUM_MISMATCH"]
    assert mism and mism[0]["parent_count"] == 305 and sum(mism[0]["children_counts"]) == 300


def test_small_window_needs_one_search_only(tmp_path):
    portal = FakePortal(_dates(26))
    rec = _runner(tmp_path, portal).run_query(Q)
    # Optimistic first contact: one search that also prints when count <= 190.
    assert portal.count_calls == []
    assert portal.download_calls == [("01-Jan-1975", "14-Nov-2026")]
    assert len(portal.calls) == 1 and rec["windows"][0]["status"] == CF.CERTIFIED


# ------------------------------------------------------------------ 2. threshold
def test_threshold_is_configurable(tmp_path, monkeypatch):
    docs = _dates(300)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    n200 = len(_runner(tmp_path / "a", FakePortal(docs), threshold=200).run_query(Q)["windows"])
    w50 = _runner(tmp_path / "b", FakePortal(docs, threshold=50), threshold=50).run_query(Q)["windows"]
    assert len(w50) > n200 and all(w["search_count"] <= 50 for w in w50)
    monkeypatch.setenv("AI_LEGAL_EC_MAX_RECORDS", "120")
    assert ECCountFirstRunner(search_fn=lambda **k: {}).threshold == 120


class _Resp:
    def __init__(self, text="", content=b""):
        self.text = text
        self.content = content or text.encode()
        self.status_code = 200


class _CountSession:
    def __init__(self, count=150, html=None):
        self.count, self.html, self.posts = count, html, 0

    def post(self, url, data=None, **kw):
        self.posts += 1
        if self.html is not None:
            return _Resp(self.html)
        return _Resp(f'<input type="hidden" value="{self.count}" name="countNoRecords"/> {self.count} items found')

    def get(self, url, **kw):
        return _Resp("<html></html>")


_KW = dict(auth_token="t", csrf_token="c", captcha_code="x",
           sro_info={"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"},
           survey_items=[{"village_id": "1", "survey_no": "173", "subdivision_no": "2H"},
                         {"village_id": "1", "survey_no": "173", "subdivision_no": "2"}],
           start_date="01-Jan-1975", end_date="14-Nov-2026", base_form_fields=[("x", "y")], log_callback=lambda m: None)


def test_portal_client_max_records_and_count_only():
    res = ECPortalClient.execute_ec_search(session=_CountSession(150), max_records=100, **_KW)
    assert res["split_needed"] is True and res["portal_record_count"] == 150   # value-before-name order parsed
    s = _CountSession(150)
    res = ECPortalClient.execute_ec_search(session=s, count_only=True, **_KW)
    assert res["count_only"] and res["portal_record_count"] == 150 and not res["split_needed"] and s.posts == 2
    res = ECPortalClient.execute_ec_search(session=_CountSession(212), **_KW)   # default cap 190
    assert res["split_needed"] is True
    res = ECPortalClient.execute_ec_search(session=_CountSession(190), count_only=True, **_KW)
    assert res["count_only"] and res["portal_record_count"] == 190 and not res["split_needed"]
    res = ECPortalClient.execute_ec_search(session=_CountSession(191), **_KW)
    assert res["split_needed"] is True and res["portal_record_count"] == 191


def test_min_span_overflow_is_marked(tmp_path):
    portal = FakePortal(_dates(10, dense=[("15-Mar-2021", 450)]))
    rec = _runner(tmp_path, portal, min_span_days=31).run_query(Q)
    bad = [w for w in rec["windows"] if w["status"] == CF.OVERFLOW_AT_MIN_SPAN]
    assert bad and bad[0]["search_count"] > 200 and rec["status"] == "INCOMPLETE"


# ------------------------------------------------------------------ 3. plan save + resume
def test_plan_saved_and_resume_skips_verified_windows(tmp_path):
    docs = _dates(700)
    p1 = FakePortal(docs)
    r1 = _runner(tmp_path, p1)
    first = r1.run_query(Q)
    leaves = sorted(first["windows"], key=lambda w: D.parse_date(w["date_start"]))
    # simulate one failed leaf: mark it failed in the saved plan
    plan = json.load(open(tmp_path / CF.PLAN_FILENAME, encoding="utf-8"))
    sig = next(iter(plan["queries"]))
    stored = plan["queries"][sig]
    for k in ("villages", "surveys", "date_start", "date_end", "status", "search_count"):
        assert k in stored["windows"][0]
    stored["windows"][-1]["status"] = CF.PORTAL_ERROR
    json.dump(plan, open(tmp_path / CF.PLAN_FILENAME, "w", encoding="utf-8"))
    p2 = FakePortal(docs)
    second = _runner(tmp_path, p2).run_query(Q)
    last = (stored["windows"][-1]["date_start"], stored["windows"][-1]["date_end"])
    assert p2.count_calls == []                    # Phase-1 counts are all reused
    assert p2.calls == p2.download_calls == [last]  # only the failed window is re-downloaded
    assert second["status"] == "COMPLETE"
    assert second["resumed_windows"] == len(leaves)  # every counted leaf was reused; last was re-downloaded


# ------------------------------------------------------------------ 4. PDF count mismatch
def test_pdf_count_mismatch_makes_window_incomplete(tmp_path):
    portal = FakePortal(_dates(26), pdf_count_delta={("01-Jan-1975", "14-Nov-2026"): -2})
    rec = _runner(tmp_path, portal).run_query(Q)
    w = rec["windows"][0]
    assert w["status"] == CF.INCOMPLETE_COUNT_MISMATCH and w["pdf_record_count"] == 24 and rec["status"] == "INCOMPLETE"


# ------------------------------------------------------------------ 5. adaptive split + budget
def test_error_page_below_threshold_is_print_failed_no_split(tmp_path):
    portal = FakePortal(_dates(98), error_windows={("01-Jan-1975", "14-Nov-2026")})
    rec = _runner(tmp_path, portal).run_query(Q)
    assert any(w["type"] == "PRINT_FAILED_NO_SPLIT" and w["failed_at_count"] == 98 for w in rec["warnings"])
    assert not any(w.get("type") == "ADAPTIVE_SPLIT_ON_ERROR_PAGE" for w in rec["warnings"])
    assert len(rec["windows"]) == 1
    assert rec["windows"][0]["status"] == CF.PRINT_FAILED
    assert rec["windows"][0]["search_count"] == 98
    assert rec["status"] == "INCOMPLETE"
    # A second run retries the same window (print-only resume: not treated as verified).
    p2 = FakePortal(_dates(98))  # print now succeeds
    rec2 = _runner(tmp_path, p2).run_query(Q)
    assert rec2["windows"][0]["status"] == CF.CERTIFIED
    assert rec2["windows"][0]["search_count"] == 98


def test_search_budget_is_bounded(tmp_path):
    portal = FakePortal(_dates(5000))
    rec = _runner(tmp_path, portal, max_searches=5).run_query(Q)
    assert len(portal.calls) == 5
    assert any(w["status"] == CF.BUDGET_EXHAUSTED for w in rec["windows"]) and rec["status"] == "INCOMPLETE"


# ------------------------------------------------------------------ 6. daily limit (B)
def test_daily_limit_in_engine_b_client_is_not_nil():
    res = ECPortalClient.execute_ec_search(session=_CountSession(html=LIMIT_HTML), **_KW)
    assert res["daily_limit"] is True and not res.get("nil") and res["pdf_status"] == "PORTAL_DAILY_LIMIT"
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"


def test_daily_limit_stops_runner(tmp_path):
    portal = FakePortal(_dates(700), daily_limit_after=2)
    hit = []
    rec = _runner(tmp_path, portal, on_daily_limit=lambda: hit.append(1)).run_query(Q)
    assert len(portal.calls) == 3 and hit
    assert rec["status"] == CF.PORTAL_DAILY_LIMIT
    assert any(w["status"] == CF.PORTAL_DAILY_LIMIT for w in rec["windows"])
    assert not any(w["status"] == CF.NIL_VERIFIED for w in rec["windows"])


# ------------------------------------------------------------------ 7. daily limit (A)
def test_daily_limit_in_engine_a_is_not_no_records(monkeypatch, tmp_path):
    class S:
        posts = 0

        def post(self, url, data=None, **kw):
            S.posts += 1
            return _Resp(LIMIT_HTML)
    monkeypatch.setattr(EngineACore, "create_session", classmethod(lambda cls: (S(), "csrf")))
    monkeypatch.setattr(EngineACore, "solve_captcha", classmethod(lambda cls, *a, **k: "12345"))
    r = EngineACore.fetch_portal_document("20445:1", "Trichy Joint 1", "8396", "2022", run_folder=str(tmp_path), log_callback=lambda m: None, doc_route="website")
    assert r["error"] == "PORTAL_DAILY_LIMIT" and r["daily_limit"] and not r["success"]
    assert EngineACore.DAILY_LIMIT_HIT is True and S.posts == 1          # no Book-4 fallback after the cap page
    r2 = EngineACore.fetch_portal_document("20445:1", "Trichy Joint 1", "1", "2020", log_callback=lambda m: None, doc_route="website")
    assert r2["error"] == "PORTAL_DAILY_LIMIT" and S.posts == 1          # later calls make no portal request


# ------------------------------------------------------------------ 8. bare-survey harvesting
def _deed(doc_id, sro, scheds):
    no, yr = doc_id.split("/")
    return {"registration_particulars": {"document_id": doc_id, "document_number": no, "registration_year": yr, "sro_name": sro},
            "schedules": scheds}


def _sched(village, survey_raw, remarks=""):
    return {"village": village, "survey_number": {"raw": survey_raw}, "schedule_remarks_full": remarks,
            "ward_no": "", "block_no": "", "plot_no": "", "flat_no": "", "boundaries": {}}


def test_bare_survey_kept_in_union_query():
    plan = ECMatrixPlanner.plan_from_deeds([
        _deed("1579/2021", "Trichy Joint 1", [_sched("K-Abishekapuram", "173/2H")]),
        _deed("2776/1983", "Trichy Joint 1", [_sched("K-Abishekapuram", "173/2")]),
        _deed("4761/1975", "Trichy Joint 1", [_sched("Kattur", "173")]),
    ])
    uq = plan["union_queries"]
    assert len(uq) == 1
    assert {tuple(p) for p in uq[0]["surveys"]} == {("173", "2H"), ("173", "2"), ("173", "")}
    assert set(uq[0]["deed_villages"]) >= {"K-Abishekapuram", "Kattur"}
    assert uq[0]["date_start"] == "01-Jan-1975"
    assert plan["harvested_envelope"]["bare_surveys"] == ["173"]


def test_bare_parser_and_ts_fold_into_survey_wise():
    P = ECMatrixPlanner.parse_bare_survey_numbers
    assert P("173") == ["173"]
    assert P("45, 46/2") == ["45"]
    assert P("19,71/2,94/1,95/1", exclude={"19"}) == []
    assert P("2520 sq ft") == []
    plan = ECMatrixPlanner.plan_from_deeds([_deed("8396/2022", "Trichy Joint 1", [_sched(
        "WARD -AJ (Piratiyur East)", "19,71/2,94/1,95/1", "புதிய வார்டு ஏஜே, புதிய பிளாக் 2, புதிய டி.எஸ்.நெ.19 ஆகும்")])])
    surveys = {tuple(p) for p in plan["union_queries"][0]["surveys"]}
    assert ("71", "2") in surveys and ("94", "1") in surveys and ("95", "1") in surveys
    # Ward/Block off: T.S. No. 19 is folded into the same Survey Wise union (product rule).
    assert ("19", "") in surveys
    assert not any(j.get("search_mode") == "WARD_BLOCK_WISE" for j in plan.get("search_jobs") or [])


# ------------------------------------------------------------------ 9. coverage policy (C)
def _run_with_failed_window(tmp_path, start, end, parent_year=None):
    run = tmp_path / "run"
    (run / "deeds" / "01_Root").mkdir(parents=True)
    root = {"registration_particulars": {"document_number": "1579", "registration_year": "2021", "document_id": "1579/2021",
                                         "nature_of_deed": "Sale", "dates": {"registration_date": "05-Apr-2021"}},
            "parties": {"executants": [{"name": "Venkatraman"}], "claimants": [{"name": "Balamurugan"}]},
            "pr_lineage": {"pr_raw": "", "pr_documents": [{"doc_no": "4761", "year": str(parent_year)}] if parent_year else []},
            "schedules": [{"plot_no": "26", "village": "Kattur", "survey_number": {"raw": "173/2H"},
                           "extent": {"raw": "2340 Sq.ft", "sqft": 2340.0}, "boundaries": {}, "property_type": "House Site"}]}
    (run / "deeds" / "01_Root" / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": [root]}), encoding="utf-8")
    (run / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": [root]}), encoding="utf-8")
    blockers = [{"type": "EC_WINDOW_NOT_CERTIFIED", "job_id": "UQ_01_B01", "date_start": start, "date_end": end, "reason": "PORTAL_ERROR_PAGE"}]
    (run / "04_unified_master_property_ledger_1975_2026.json").write_text(json.dumps(
        {"transactions": [root], "audit_status": "INCOMPLETE_UNRESOLVED_PARCEL", "audit_blockers": blockers}), encoding="utf-8")
    (run / "ec_engine_full_trace").mkdir()
    (run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json").write_text(json.dumps(
        {"audit_status": "INCOMPLETE_UNRESOLVED_PARCEL", "audit_blockers": blockers,
         "window_outcomes": [{"job_id": "UQ_01_B01", "date_start": start, "date_end": end, "outcome": "FAILED"},
                             {"job_id": "UQ_01_B01", "date_start": "01-Jan-1990", "date_end": "14-Nov-2026", "outcome": "CERTIFIED"}]}),
        encoding="utf-8")
    return str(run)


def test_old_failed_window_without_parent_is_non_blocking(tmp_path):
    run = _run_with_failed_window(tmp_path, "01-Jan-1975", "31-Dec-1980")
    a = TitleScrutinyEngine.scrutinize_run(run, log_callback=lambda m: None)["title_scrutiny_audit"]
    cov = a["coverage_assessment"]
    assert cov["coverage_verdict"] == "COMPLETE_WITHIN_POLICY"
    assert cov["policy"]["policy_exempt_windows"][0]["date_start"] == "01-Jan-1975"
    assert "non-blocking" in cov["policy"]["policy_exempt_windows"][0]["policy_note"]
    assert a["overall_title_risk"] != TitleRiskStatus.INCOMPLETE_EC_COVERAGE
    assert "30-35 year EC rule" in a["legal_opinion_summary"]


def test_old_failed_window_with_cited_parent_deed_is_blocking(tmp_path):
    run = _run_with_failed_window(tmp_path, "01-Jan-1975", "31-Dec-1980", parent_year=1975)
    a = TitleScrutinyEngine.scrutinize_run(run, log_callback=lambda m: None)["title_scrutiny_audit"]
    assert a["coverage_assessment"]["coverage_verdict"] == "INCOMPLETE"
    assert a["overall_title_risk"] == TitleRiskStatus.INCOMPLETE_EC_COVERAGE


def test_recent_failed_window_is_always_blocking():
    items = [{"job_id": "J", "date_start": "30-Jul-2019", "date_end": "20-May-2020"}, {"type": "UNRESOLVED_SRO"}]
    blocking, exempt = T.apply_ec_coverage_policy(items, [], today=datetime(2026, 11, 14), years=35)
    assert len(blocking) == 2 and not exempt


# ------------------------------------------------------------------ 10. orchestrator wiring
def _orch_env(monkeypatch, tmp_path, fake_exec, plan):
    run = tmp_path / "run"
    (run / "deeds" / "01_Root").mkdir(parents=True)
    (run / "deeds" / "01_Root" / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": []}))
    inits = []
    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run", classmethod(lambda cls, d: json.loads(json.dumps(plan))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "create_session", classmethod(lambda cls: object()))
    monkeypatch.setattr(orch_mod.ECPortalClient, "init_ec_session", classmethod(
        lambda cls, s, log_callback=None: inits.append(1) or {"auth_token": "a", "csrf_token": "c", "captcha_code": "x"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "resolve_sro_hierarchy", classmethod(
        lambda cls, n, return_details=False: ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, []) if return_details else {"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "match_villages_with_dual_registry", classmethod(
        lambda cls, **kw: {"matched_villages": [("1", "K-Abishekapuram")], "unresolved_villages": []}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "execute_ec_search", classmethod(lambda cls, **kw: fake_exec(**kw)))
    monkeypatch.setattr(orch_mod.ECPortalClient, "health_get", classmethod(lambda cls, *a, **k: {"ok": True, "status_code": 200, "skipped": True}))
    return run, inits


UNION_PLAN = {"harvested_envelope": {}, "total_search_jobs": 2, "search_jobs": [
    {"job_id": "JOB_01_MASTER", "track": "MASTER_SRO_BATCH", "sro_name": "Trichy Joint 1", "deed_villages": ["K-Abishekapuram"],
     "surveys": [["173", "2H"]], "search_mode": "SURVEY_WISE", "date_start": "01-Jan-1975", "date_end": "14-Nov-2026"},
    {"job_id": "JOB_02_PRIMARY_SF_173_2H", "track": "PRIMARY_SURVEY", "sro_name": "Trichy Joint 1", "village_name": "K-Abishekapuram",
     "search_mode": "SURVEY_WISE", "survey_no": "173", "subdivision_no": "2H", "date_start": "01-Jan-1975", "date_end": "14-Nov-2026"}],
    "union_queries": [{"query_id": "UQ_01_Trichy_Joint_1", "sro_name": "Trichy Joint 1", "deed_villages": ["K-Abishekapuram"],
                       "surveys": [["173", "2H"], ["173", "2"]], "date_start": "01-Jan-1975", "date_end": "14-Nov-2026"}]}


def test_orchestrator_count_first_union_and_session_reuse(monkeypatch, tmp_path):
    docs = _dates(300)
    portal = FakePortal(docs)
    seen_items = []

    def fake_exec(**kw):
        seen_items.append(len(kw["survey_items"]))
        assert kw["max_records"] == 190
        return portal(kw["start_date"], kw["end_date"], kw.get("output_pdf_path") or "",
                      kw.get("print_attempts"), count_only=kw.get("count_only", False),
                      expected_count=kw.get("expected_count"), attempt=kw.get("attempt", 1))

    monkeypatch.setattr(orch_mod, "ECCountFirstRunner", lambda **kw: ECCountFirstRunner(count_pdf_fn=lambda p: portal.pdf_counts.get(p), **kw))
    run, inits = _orch_env(monkeypatch, tmp_path, fake_exec, UNION_PLAN)
    ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None)
    out = json.load(open(next((p for p in (run / "_debug" / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json", run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json") if p.is_file())), encoding="utf-8"))
    assert os.path.exists(run / CF.PLAN_FILENAME)
    assert set(seen_items) == {2}                    # ONE query with both surveys
    outc = {o["job_id"]: o["outcome"] for o in out["window_outcomes"]}
    assert outc["JOB_01_MASTER"] == outc["JOB_02_PRIMARY_SF_173_2H"] == "COVERED_BY_UNION_QUERY"
    assert out["audit_status"] == "VERIFIED_EXHAUSTIVE"
    st = out["session_stats"]
    # Phase 1: overflow and child counts reuse the village-matching session.
    # Phase 2: one brand-new session per download window.
    assert st["reuse_ok"] >= 1
    assert st["phase1_counts"] >= 1 and st["phase2_downloads"] >= 1
    assert st["phase2_sessions"] == st["phase2_downloads"]
    assert st["captcha_sessions"] == len(inits)
    cf_plan = json.load(open(run / CF.PLAN_FILENAME, encoding="utf-8"))
    tree = next(iter(cf_plan["queries"].values()))["split_tree"]
    assert tree[0]["search_count"] and tree[0]["search_count"] > 190, tree
    # child COUNT in Phase 1 reuses the overflow session (printing is a later session)
    assert tree[1]["session"] == "reused", tree


def test_orchestrator_session_reuse_rejected_falls_back(monkeypatch, tmp_path):
    # Overflow now rotates the session, so this test uses two village batches in
    # one query: first batch is NIL (no rotate), second batch reuses and is rejected.
    portal = FakePortal(_dates(26))
    state = {"n": 0}

    def fake_exec(**kw):
        state["n"] += 1
        if state["n"] == 1:
            return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True}
        if state["n"] == 2:   # first search of the second village batch, reused session
            return {"success": False, "session_rejected": True, "pdf_status": "SESSION_REJECTED", "portal_record_count": None}
        return portal(kw["start_date"], kw["end_date"], kw.get("output_pdf_path") or "",
                      kw.get("print_attempts"), count_only=kw.get("count_only", False),
                      expected_count=kw.get("expected_count"), attempt=kw.get("attempt", 1))

    monkeypatch.setattr(orch_mod, "ECCountFirstRunner", lambda **kw: ECCountFirstRunner(count_pdf_fn=lambda p: portal.pdf_counts.get(p), **kw))
    plan = json.loads(json.dumps(UNION_PLAN))
    plan["union_queries"][0]["deed_villages"] = ["V1", "V2", "V3", "V4"]
    run, _ = _orch_env(monkeypatch, tmp_path, fake_exec, plan)
    monkeypatch.setattr(orch_mod.ECPortalClient, "match_villages_with_dual_registry", classmethod(
        lambda cls, **kw: {"matched_villages": [(str(i), f"V{i}") for i in range(1, 5)], "unresolved_villages": []}))
    ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None)
    out = json.load(open(next((p for p in (run / "_debug" / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json", run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json") if p.is_file())), encoding="utf-8"))
    assert out["session_stats"]["reuse_rejected"] == 1
    assert out["audit_status"] == "VERIFIED_EXHAUSTIVE"


def test_phase1_session_rotates_only_on_rejection():
    # Overflow no longer rotates the count session; downloads use a fresh session instead.
    assert phase1_session_should_rotate({"split_needed": True, "overflow": True, "portal_record_count": 206}) is False
    assert phase1_session_should_rotate({"pdf_status": "OVERFLOW"}) is False
    assert phase1_session_should_rotate({"pdf_status": "COUNT_ONLY", "portal_record_count": 83}) is False
    assert phase1_session_should_rotate({"session_rejected": True}) is True
    assert phase1_session_should_rotate({"unrendered": True}) is True
    assert phase1_session_should_rotate({"success": True, "nil": True, "portal_record_count": 0, "pdf_status": "NIL"}) is False


def test_two_phase_count_then_download_for_overflow_shape(tmp_path):
    """1579-shaped: 206 records split into two leaves = 3 count searches + 2 downloads."""
    logs = []
    portal = FakePortal(_dates(206), threshold=190)
    rec = ECCountFirstRunner(
        search_fn=portal, threshold=190, plan_path=str(tmp_path / CF.PLAN_FILENAME),
        pdf_dir=str(tmp_path), count_pdf_fn=lambda p: portal.pdf_counts.get(p),
        log_callback=lambda m: None, user_log=logs.append,
    ).run_query(Q)
    assert rec["status"] == "COMPLETE"
    assert len(portal.count_calls) == 3
    assert portal.count_calls[0] == ("01-Jan-1975", "14-Nov-2026")
    assert len(portal.download_calls) == 2
    assert sum(w["search_count"] for w in rec["windows"]) == 206
    assert all(w["status"] == CF.CERTIFIED and w["search_count"] <= 190 for w in rec["windows"])
    assert any(m.startswith("Phase 1: counting...") for m in logs)
    assert any("Phase 2: downloading window 1/2" in m for m in logs)
    assert any("Phase 2: downloading window 2/2" in m for m in logs)
    # resume reuses counts: only no downloads if already CERTIFIED
    p2 = FakePortal(_dates(206), threshold=190)
    rec2 = ECCountFirstRunner(
        search_fn=p2, threshold=190, plan_path=str(tmp_path / CF.PLAN_FILENAME),
        pdf_dir=str(tmp_path), count_pdf_fn=lambda p: p2.pdf_counts.get(p) or portal.pdf_counts.get(p),
        log_callback=lambda m: None,
    ).run_query(Q)
    assert rec2["status"] == "COMPLETE"
    assert p2.count_calls == [] and p2.download_calls == []


def test_orchestrator_daily_limit_marks_run(monkeypatch, tmp_path):
    def fake_exec(**kw):
        return ECPortalClient.daily_limit_result("test")
    run, _ = _orch_env(monkeypatch, tmp_path, fake_exec, UNION_PLAN)
    res = ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None)
    out = json.load(open(next((p for p in (run / "_debug" / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json", run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json") if p.is_file())), encoding="utf-8"))
    assert out["audit_status"] == "PORTAL_DAILY_LIMIT" and out["portal_daily_limit"] is True
    assert not any(o["outcome"] == "NIL_VERIFIED" for o in out["window_outcomes"])
    assert EngineACore.DAILY_LIMIT_HIT is True


def test_default_threshold_is_190():
    assert CF.default_threshold() == 190
    assert CF.ECCountFirstRunner(search_fn=lambda **k: {}).threshold == 190


def test_blank_sro_is_not_sent_to_resolver_and_blockers_are_deduped():
    from ec_engine_orchestrator import ECEngineOrchestrator
    b = ECEngineOrchestrator.sro_resolution_blocker("")
    assert b["type"] == "UNKNOWN_SEARCH_SRO"
    assert b["deed_sro"] == ""
    assert "blank" in b["reason"].lower() or "Blank" in b["reason"]
    nine = [dict(b) for _ in range(9)]
    assert len(ECEngineOrchestrator.dedupe_audit_blockers(nine)) == 1
    mixed = nine + [ECEngineOrchestrator.sro_resolution_blocker("Unknown Office", 0.1, ["A"])]
    assert len(ECEngineOrchestrator.dedupe_audit_blockers(mixed)) == 2
    info, score, top, blocker = ECEngineOrchestrator.resolve_search_sro("")
    assert info is None
    assert blocker["type"] == "UNKNOWN_SEARCH_SRO"
    assert top == []

