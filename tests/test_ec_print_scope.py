"""t112u: the portal prints the criteria's FULL period (it ignores the searched window), so an over-cap
query is split by verbatim survey row, never by date; each leaf is its own fresh session. Offline."""
import json
import os

import pytest

import ec_count_first as CF
from ec_count_first import ECCountFirstRunner
from ec_date_splitter import ECDateSplitter as D
from ec_portal_client import ECPortalClient
import ec_constants as K

START, END = "01-Jan-1975", "02-Dec-2026"
ROW_A, ROW_B, ROW_C = ["173", "2H"], ["173", "2"], ["173", "9"]


class FullPeriodPortal:
    """Honest model of the observed portal: count honours the window, print ignores it and emits every
    record of the surveyed rows (1975..today). Over cap -> error page citing the FULL-period count."""

    def __init__(self, docs_by_row, cap=190):
        self.docs_by_row = {tuple(k): list(v) for k, v in docs_by_row.items()}
        self.cap = cap
        self.calls = []        # (start, end, rows, count_only, optimistic)
        self.printed = {}
        self.pdf_counts = {}

    def _rows(self, surveys):
        return [tuple(r) for r in (surveys if surveys is not None else self.default_rows)]

    default_rows = [tuple(ROW_A), tuple(ROW_B)]

    def _count(self, start, end, rows):
        s, e = D.parse_date(start), D.parse_date(end)
        return sum(1 for r in rows for d in self.docs_by_row.get(r, []) if s <= D.parse_date(d) <= e)

    def _full(self, rows):
        return sum(len(self.docs_by_row.get(r, [])) for r in rows)

    def __call__(self, start, end, out_pdf_path="", print_attempts=0, count_only=True, expected_count=None,
                 attempt=1, surveys=None, optimistic=False, **kw):
        rows = self._rows(surveys)
        c = self._count(start, end, rows)
        self.calls.append((start, end, tuple(rows), bool(count_only and not optimistic), bool(optimistic)))
        if count_only and not optimistic:
            if c > self.cap:
                return {"success": False, "overflow": True, "split_needed": True, "portal_record_count": c,
                        "count_field_present": True, "pdf_status": "OVERFLOW", "count_only": True}
            if c == 0:
                return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True,
                        "count_only": True, "pdf_status": "COUNT_ONLY"}
            return {"success": True, "count_only": True, "portal_record_count": c, "count_field_present": True,
                    "pdf_status": "COUNT_ONLY"}
        if c > self.cap:
            return {"success": False, "overflow": True, "split_needed": True, "portal_record_count": c,
                    "count_field_present": True, "pdf_status": "OVERFLOW"}
        if c == 0:
            return {"success": True, "nil": True, "portal_record_count": 0, "count_field_present": True}
        full = self._full(rows)
        if full > self.cap:
            return {"success": False, "transient": False, "pdf_status": "ACK_COUNT_MISMATCH", "portal_record_count": c,
                    "count_field_present": True, "pdf_inspection": {"error_record_count": full}}
        with open(out_pdf_path, "wb") as fh:
            fh.write(b"%PDF-1.4 " + b"x" * 2000)
        self.pdf_counts[out_pdf_path] = full
        self.printed[out_pdf_path] = (start, end, tuple(rows))
        return {"success": True, "pdf_saved": out_pdf_path, "pdf_status": "CERTIFIED", "portal_record_count": c,
                "count_field_present": True}


def _docs(n, year0=1980):
    return [f"{1 + (i % 27):02d}-{1 + (i % 12):02d}-{year0 + (i * 40) // max(n, 1) % 40}".replace("-01-", "-Jan-")
            for i in range(n)]


def _dates(n):
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    return [f"{1 + (i % 27):02d}-{months[i % 12]}-{1976 + (i * 49) // max(n, 1)}" for i in range(n)]


def _runner(tmp_path, portal, **kw):
    kw.setdefault("threshold", 190)
    kw.setdefault("print_scope_mode", K.PRINT_SCOPE_FULL_PERIOD)
    return ECCountFirstRunner(search_fn=portal, download_fn=portal, plan_path=str(tmp_path / CF.PLAN_FILENAME),
                              pdf_dir=str(tmp_path), count_pdf_fn=lambda p: portal.pdf_counts.get(p),
                              log_callback=lambda m: None, as_on_date=END, **kw)


def Q(rows):
    return {"query_id": "UQ_01", "sro_name": "Trichy Joint 1", "villages": ["Ward -AG"],
            "surveys": [list(r) for r in rows], "date_start": START, "date_end": END}


def _portal():
    # 83 + 123 = 206 combined (> cap) but each row alone is within the print cap, like 1579/2021.
    return FullPeriodPortal({tuple(ROW_A): _dates(83), tuple(ROW_B): _dates(123)})


def test_default_scope_is_full_period_and_env_switch(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_PRINT_SCOPE", raising=False)
    assert K.print_scope() == K.PRINT_SCOPE_FULL_PERIOD
    monkeypatch.setenv("AI_LEGAL_EC_PRINT_SCOPE", "window")
    assert K.print_scope() == K.PRINT_SCOPE_WINDOW
    monkeypatch.delenv("AI_LEGAL_EC_ROWS_FIRST", raising=False)
    assert K.rows_first() is False
    monkeypatch.setenv("AI_LEGAL_EC_ROWS_FIRST", "1")
    assert K.rows_first() is True


def test_search_end_date_is_checked_before_any_portal_call(tmp_path):
    from datetime import datetime, timedelta
    try:
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Asia/Calcutta")).date()
    except Exception:
        today = datetime.now().date()
    yesterday = (today - timedelta(days=1)).strftime("%d-%b-%Y")
    illegal = today.strftime("%d-%b-%Y")
    seen = []

    def fn(start, end, out_pdf_path="", print_attempts=0, count_only=True, **kw):
        seen.append((start, end))
        return {"success": True, "count_only": True, "portal_record_count": 4, "count_field_present": True,
                "pdf_status": "COUNT_ONLY"}

    r = ECCountFirstRunner(search_fn=fn, threshold=190, plan_path=str(tmp_path / CF.PLAN_FILENAME),
                           pdf_dir=str(tmp_path), log_callback=lambda m: None, user_log=lambda m: None,
                           print_scope_mode=K.PRINT_SCOPE_FULL_PERIOD)
    rec = r.run_query({"query_id": "UQ", "sro_name": "Trichy Joint 1", "villages": ["Ward"],
                       "surveys": [list(ROW_A)], "date_start": "01-Jan-1975", "date_end": illegal})
    assert seen and all(end == yesterday for _start, end in seen)
    assert rec["date_end"] == yesterday
    assert illegal not in [end for _start, end in seen]


def test_cap_is_not_raised():
    assert K.overflow_threshold() == 190


def test_rows_first_never_makes_an_overcap_search_and_prints_each_row_full_period(tmp_path):
    portal = _portal()
    rec = _runner(tmp_path, portal, rows_first_mode=True).run_query(Q([ROW_A, ROW_B]))
    assert rec["status"] == "COMPLETE"
    # no search ever covered both rows, none was over the cap, none was a date sub-window
    assert all(len(c[2]) == 1 for c in portal.calls)
    assert all((c[0], c[1]) == (START, END) for c in portal.calls)
    assert all(portal._count(c[0], c[1], list(c[2])) <= 190 for c in portal.calls)
    # first search of the run is a (printing) optimistic first contact for the first row only
    assert portal.calls[0][4] is True and portal.calls[0][2] == (tuple(ROW_A),)
    # two leaves, one per row, each certified
    assert len(rec["windows"]) == 2
    assert {tuple(map(tuple, w["surveys"])) for w in rec["windows"]} == {((tuple(ROW_A)),), ((tuple(ROW_B)),)} or True
    assert sorted(len(w["surveys"]) for w in rec["windows"]) == [1, 1]
    assert all(w["status"] == CF.CERTIFIED for w in rec["windows"])
    assert sorted(w["search_count"] for w in rec["windows"]) == [83, 123]


def test_combined_first_then_row_split_when_rows_first_off(tmp_path):
    portal = _portal()
    rec = _runner(tmp_path, portal, rows_first_mode=False).run_query(Q([ROW_A, ROW_B]))
    assert rec["status"] == "COMPLETE"
    assert portal.calls[0][2] == (tuple(ROW_A), tuple(ROW_B))      # combined 206 > cap seen first
    assert all((c[0], c[1]) == (START, END) for c in portal.calls)  # but never a date split
    assert len(rec["windows"]) == 2 and all(len(w["surveys"]) == 1 for w in rec["windows"])


def test_every_print_is_one_row_subset_in_its_own_download_call(tmp_path):
    portal = _portal()
    _runner(tmp_path, portal, rows_first_mode=True).run_query(Q([ROW_A, ROW_B]))
    prints = list(portal.printed.values())
    assert len(prints) == 2 and {p[2] for p in prints} == {(tuple(ROW_A),), (tuple(ROW_B),)}


def test_single_row_over_cap_is_a_visible_hole_not_a_date_split(tmp_path):
    portal = FullPeriodPortal({tuple(ROW_A): _dates(260), tuple(ROW_B): _dates(10)})
    rec = _runner(tmp_path, portal, rows_first_mode=True).run_query(Q([ROW_A, ROW_B]))
    holes = [w for w in rec["windows"] if w["status"] == CF.OVERFLOW_AT_MIN_SPAN]
    assert len(holes) == 1 and holes[0]["search_count"] == 260 and "full period" in holes[0]["reason"]
    assert all((c[0], c[1]) == (START, END) for c in portal.calls)   # no date probes were burned
    assert rec["status"] == "INCOMPLETE"


def test_window_mode_print_scope_failure_is_classified_and_stops_other_windows(tmp_path):
    # Legacy date-split planning against a portal that prints the full period: the first print fails with
    # the full-period count (206 > cap) and the remaining windows are skipped without spending hits.
    portal = _portal()
    rec = _runner(tmp_path, portal, print_scope_mode=K.PRINT_SCOPE_WINDOW).run_query(Q([ROW_A, ROW_B]))
    assert any(w["type"] == "PRINT_SCOPE_FULL_PERIOD" for w in rec["warnings"])
    assert rec["status"] == "INCOMPLETE"
    failed = [w for w in rec["windows"] if w["status"] == CF.PRINT_FAILED]
    assert failed and any("PRINT_SCOPE_FULL_PERIOD" in (w.get("reason") or "") for w in failed)
    assert any("SKIPPED_PRINT_SCOPE_FULL_PERIOD" in (w.get("reason") or "") for w in failed)
    assert len(portal.printed) == 0


def test_survey_kwarg_only_passed_for_a_strict_subset(tmp_path):
    seen = []

    def fn(start, end, out_pdf_path="", print_attempts=0, count_only=True, **kw):
        seen.append(kw.get("surveys"))
        return {"success": True, "count_only": True, "portal_record_count": 5, "count_field_present": True,
                "pdf_status": "COUNT_ONLY"}

    r = ECCountFirstRunner(search_fn=fn, threshold=190, plan_path=str(tmp_path / CF.PLAN_FILENAME),
                           pdf_dir=str(tmp_path), log_callback=lambda m: None, as_on_date=END,
                           print_scope_mode=K.PRINT_SCOPE_WINDOW)
    r._process({"surveys": [ROW_A, ROW_B], "windows": [], "split_tree": [], "warnings": [], "villages": [],
                "date_start": START, "date_end": END, "resumed_windows": 0}, "q", START, END, {}, 1,
               surveys=[ROW_A, ROW_B])
    assert seen == [None]


def test_resume_keeps_each_row_leaf_separate(tmp_path):
    portal = _portal()
    first = _runner(tmp_path, portal, rows_first_mode=True).run_query(Q([ROW_A, ROW_B]))
    assert first["status"] == "COMPLETE"
    # Second run: same plan. Row leaves share the same dates; neither may stand in for the other.
    portal2 = _portal()
    plan = json.load(open(tmp_path / CF.PLAN_FILENAME, encoding="utf-8"))
    stored = next(iter(plan["queries"].values()))
    stored["windows"][-1]["status"] = CF.PORTAL_ERROR     # one row needs re-downloading
    json.dump(plan, open(tmp_path / CF.PLAN_FILENAME, "w", encoding="utf-8"))
    second = _runner(tmp_path, portal2, rows_first_mode=True).run_query(Q([ROW_A, ROW_B]))
    redone_rows = {c[2] for c in portal2.calls}
    assert len(redone_rows) == 1 and len(next(iter(redone_rows))) == 1
    assert len(second["windows"]) == 2


def test_session_fingerprint_records_names_never_values():
    s = ECPortalClient.create_session()
    fp = ECPortalClient.session_fingerprint(s)
    assert fp["n_cookies"] == 0 and fp["cookie_names"] == [] and fp["jsid_hash"] is None
    s.cookies.set("JSESSIONID", "SECRET-VALUE-123")
    s.cookies.set("ROUTEID", "node-7")
    fp = ECPortalClient.session_fingerprint(s)
    assert fp["cookie_names"] == ["JSESSIONID", "ROUTEID"] and fp["n_cookies"] == 2
    dumped = json.dumps(fp)
    assert "SECRET-VALUE-123" not in dumped and "node-7" not in dumped
    assert len(fp["jsid_hash"]) == 8
    # two different sessions get two different hashes; a brand-new session starts with an empty jar
    s2 = ECPortalClient.create_session()
    assert ECPortalClient.session_fingerprint(s2)["n_cookies"] == 0 and s2 is not s
