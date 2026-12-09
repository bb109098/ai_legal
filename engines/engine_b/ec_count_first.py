"""
ec_count_first.py - Count-first EC window planner / executor (deterministic, no LLM)
=====================================================================================
Agreed design (user, Nov 2026; confirmed t70u — two strict phases):

  Phase 1 COUNT (session may be reused across counts; no certificate is printed):
    1. ONE combined EC query per SRO. Villages go 3 per query; survey rows are unlimited.
    2. Search the full period WITHOUT a PDF and read countNoRecords.
    3. While a window's count > threshold (default 190) split the period into
       k = ceil(C/160) date-proportional pieces and count each piece. Child counts
       must sum to the parent (else a coverage warning). Date splitting stays at a
       31-day floor first, then escalates below 31 days down to 1 day, then a
       survey-row split; a single survey still overflowing on one day is
       OVERFLOW_AT_MIN_SPAN (a visible hole).
    4. Every counted leaf is saved in ec_query_plan.json (with as_on_date) and
       reused on resume (no recount of certified immutable windows).
    0. Optimistic first contact: a fresh session searches the full period and, if
       the count is ≤190, prints immediately in that same session (it is the
       session's first search). Only an overflow continues into the Phase 1
       counting tree (the overflow search is reused as the root count) and
       Phase 2 fresh-session downloads.

  Phase 2 DOWNLOAD (one brand-new portal session per window; never a second search in it):
    5. For each counted leaf with 0 < count <= threshold, open a fresh session (new cookies,
       new captcha), do exactly ONE search for that period, and print immediately.
    6. The saved Phase-1 count is the identity/serial target. A same-window retry opens
       another fresh session (one search + one print). Print failure is never date-split.
    7. NIL windows (count 0) are not downloaded.

  8. 'Maximum Limit of 100 request' stops everything: PORTAL_DAILY_LIMIT, never "no records".

`search_fn` is the Phase-1 count transport (`count_only=True`). `download_fn` (optional;
falls back to `search_fn` with `count_only=False` and `expected_count`) is Phase 2.
Both return an execute_ec_search-style dict. Fully testable offline.
"""

import os
import json
import hashlib
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from ec_date_splitter import ECDateSplitter
from ec_constants import (
    overflow_threshold, PRINT_MAX_ATTEMPTS, print_backoffs,
    split_target_records, print_max_attempts, print_circuit_breaker,
    MIN_DATE_SPAN_DAYS, ABSOLUTE_MIN_SPAN_DAYS,
    print_scope, rows_first, PRINT_SCOPE_FULL_PERIOD, PRINT_SCOPE_WINDOW,
    ec_system_start_date,
)
from ec_timing import pin_as_on_date, now_ist
from ec_window_cache import ECWindowCache

PLAN_FILENAME = "ec_query_plan.json"

# Final window statuses
CERTIFIED = "CERTIFIED"                      # authentic PDF, PDF count == Phase-1 search count
NIL_VERIFIED = "NIL_VERIFIED"                # countNoRecords explicitly 0
COUNTED = "COUNTED"                          # Phase 1 done, awaiting Phase 2 download
SPLIT = "SPLIT"                              # internal node (count > threshold or adaptive split)
INCOMPLETE_COUNT_MISMATCH = "INCOMPLETE_PDF_COUNT_MISMATCH"
OVERFLOW_AT_MIN_SPAN = "OVERFLOW_AT_MIN_SPAN"
PORTAL_ERROR = "PORTAL_ERROR_PAGE"
PRINT_FAILED = "PRINT_FAILED"
IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
PORTAL_DAILY_LIMIT = "PORTAL_DAILY_LIMIT"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
FAILED = "FAILED"
PORTAL_UNHEALTHY = "PORTAL_UNHEALTHY"
TAIL_GREW = "TAIL_GREW"
PDF_EXCEEDS_COUNT = "PDF_EXCEEDS_COUNT"      # in-window entries exceed the Phase-1/portal count
OUT_OF_WINDOW_EXTRA = "OUT_OF_WINDOW_EXTRA"  # extras dated outside the requested window (kept, not counted)
MAX_EXCEED_SPLITS = 2                        # cap split-and-refetch when in-window still exceeds
OK_STATUSES = (CERTIFIED, NIL_VERIFIED, TAIL_GREW)
COUNTED_REUSE_STATUSES = (
    CERTIFIED, NIL_VERIFIED, COUNTED, PRINT_FAILED, IDENTITY_MISMATCH,
    INCOMPLETE_COUNT_MISMATCH, OVERFLOW_AT_MIN_SPAN, PORTAL_ERROR,
    PORTAL_UNHEALTHY, TAIL_GREW, PDF_EXCEEDS_COUNT,
)
DOWNLOAD_RETRY_STATUSES = (
    COUNTED, PRINT_FAILED, IDENTITY_MISMATCH, INCOMPLETE_COUNT_MISMATCH, PORTAL_ERROR,
    PORTAL_UNHEALTHY,
)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def default_threshold() -> int:
    return overflow_threshold()


def default_max_searches() -> int:
    return _env_int("AI_LEGAL_EC_MAX_SEARCHES", 60)


def default_min_span_days() -> int:
    # Stay at 31 days first. Escalation below 31 (down to 1 day, then survey-row
    # split, then OVERFLOW_AT_MIN_SPAN) is handled in the runner, not by lowering
    # this default.
    return _env_int("AI_LEGAL_EC_MIN_SPAN_DAYS", 31)


def query_signature(sro_name: str, villages: List[Any], surveys: List[Any]) -> str:
    """Stable key of a combined query (SRO + sorted villages + sorted survey pairs)."""
    v = sorted(str(x if not isinstance(x, (list, tuple)) else x[-1]).strip().lower() for x in villages)
    s = sorted(f"{a}/{b}" if b else str(a) for a, b in ((p[0], p[1] if len(p) > 1 else "") for p in surveys))
    raw = json.dumps([str(sro_name).strip().lower(), v, s], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def load_plan(path: str) -> Dict[str, Any]:
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict):
                data.setdefault("queries", {})
                return data
        except Exception:
            pass
    return {"version": 1, "queries": {}}


def save_plan(path: str, plan: Dict[str, Any]) -> None:
    if not path:
        return
    plan["updated_at"] = datetime.now().isoformat()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(plan, fp, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _norm_village(name: Any) -> str:
    return str(name or "").strip()


def _norm_village_key(name: Any) -> str:
    return _norm_village(name).casefold()


def _norm_survey_pair(pair: Any) -> Tuple[str, str]:
    if isinstance(pair, (list, tuple)):
        a = str(pair[0]).strip() if pair else ""
        b = str(pair[1]).strip() if len(pair) > 1 else ""
        return (a, b)
    return (str(pair or "").strip(), "")


def _survey_key(pair: Any) -> Tuple[str, str]:
    a, b = _norm_survey_pair(pair)
    return (a, b)


def queries_for_resume(
    planned_union_queries: List[Dict[str, Any]],
    saved_plan: Optional[Dict[str, Any]] = None,
    max_villages_per_query: int = 3,
) -> List[Dict[str, Any]]:
    """Return the count-first queries to run, preserving already-started ones.

    A new planner run may add PR/parent villages (or surveys, or an old SRO) that
    were not in the saved `ec_query_plan.json`. Those become *additional* queries.
    Existing queries (e.g. WARD -AJ only) are returned unchanged so NIL_VERIFIED
    windows are not searched again. A fresh plan (no saved queries) is returned
    as-is, so a new run still puts up to `max_villages_per_query` villages in one
    search.
    """
    planned = [dict(q) for q in (planned_union_queries or [])]
    saved_qs = list(((saved_plan or {}).get("queries") or {}).values())
    if not saved_qs:
        return planned

    def surveys_of(q: Dict[str, Any]) -> List[List[str]]:
        return [list(_norm_survey_pair(p)) for p in (q.get("surveys") or [])]

    covered = set()
    out: List[Dict[str, Any]] = []
    seen_sig = set()
    for rec in saved_qs:
        sro = rec.get("sro_name") or ""
        villages = [_norm_village(v) for v in (rec.get("villages") or []) if _norm_village(v)]
        surveys = surveys_of(rec)
        sig = rec.get("signature") or query_signature(sro, villages, surveys)
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        q = {
            "query_id": rec.get("query_id") or f"UQ_{sig}",
            "track": rec.get("track") or "COUNT_FIRST_UNION",
            "sro_name": sro,
            "deed_villages": villages,
            "villages": villages,
            "surveys": surveys,
            "survey_meta": list(rec.get("survey_meta") or []),
            "village_meta": list(rec.get("village_meta") or []),
            "sro_meta": list(rec.get("sro_meta") or []),
            "unsourced_villages": list(rec.get("unsourced_villages") or []),
            "unsourced_sros": list(rec.get("unsourced_sros") or []),
            "date_start": rec.get("date_start") or ec_system_start_date(),
            "date_end": rec.get("date_end") or "",
            "search_mode": rec.get("search_mode") or "SURVEY_WISE",
            "rationale": rec.get("rationale") or "Resumed count-first query; verified windows are reused.",
            "signature": sig,
            "resumed": True,
        }
        if rec.get("sro_id") or rec.get("sroId"):
            q["sro_id"] = str(rec.get("sro_id") or rec.get("sroId")).strip()
        out.append(q)
        sro_k = str(sro).strip().casefold()
        for v in villages:
            for s in surveys:
                covered.add((sro_k, _norm_village_key(v), _survey_key(s)))

    # Planned coverage that is not already in a saved query -> additional queries.
    from collections import OrderedDict
    missing_by_sro: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for uq in planned:
        sro = uq.get("sro_name") or ""
        sro_id = str(uq.get("sro_id") or uq.get("sroId") or "").strip()
        sro_k = str(sro).strip().casefold()
        dates = (uq.get("date_start") or ec_system_start_date(), uq.get("date_end") or "")
        bucket = missing_by_sro.setdefault(sro_k, {"sro_name": sro, "sro_id": sro_id, "dates": dates,
                                                  "villages": OrderedDict(), "surveys": []})
        if not bucket.get("sro_name") and sro:
            bucket["sro_name"] = sro
        if not bucket.get("sro_id") and sro_id:
            bucket["sro_id"] = sro_id
        for v in (uq.get("deed_villages") or uq.get("villages") or []):
            name = _norm_village(v)
            if not name:
                continue
            for s in surveys_of(uq):
                if (sro_k, _norm_village_key(name), _survey_key(s)) not in covered:
                    bucket["villages"].setdefault(name, None)
                    pair = list(_norm_survey_pair(s))
                    if pair not in bucket["surveys"]:
                        bucket["surveys"].append(pair)

    extra_idx = 1
    for bucket in missing_by_sro.values():
        names = [v for v in bucket["villages"].keys()]
        surveys = bucket["surveys"]
        if not names or not surveys:
            continue
        sro = bucket["sro_name"]
        start, end = bucket["dates"]
        for i in range(0, len(names), max(1, int(max_villages_per_query))):
            batch = names[i:i + int(max_villages_per_query)]
            slug = sro.replace(" ", "_") or "SRO"
            qid = f"UQ_ADDED_{extra_idx:02d}_{slug}"
            extra_idx += 1
            extra_q = {
                "query_id": qid,
                "track": "COUNT_FIRST_UNION",
                "sro_name": sro,
                "deed_villages": batch,
                "villages": batch,
                "surveys": surveys,
                "date_start": start,
                "date_end": end,
                "search_mode": "SURVEY_WISE",
                "rationale": (
                    "Additional count-first query for villages/surveys harvested after the "
                    "saved plan (PR/parent portal data). Existing verified windows are not redone."
                ),
                "resumed": False,
            }
            if bucket.get("sro_id"):
                extra_q["sro_id"] = bucket["sro_id"]
            out.append(extra_q)
    return out


def apply_uncovered_queries_to_saved_plan(
    saved_plan: Dict[str, Any],
    planned_union_queries: List[Dict[str, Any]],
    max_villages_per_query: int = 3,
) -> List[Dict[str, Any]]:
    """Ensure additional queries exist in saved_plan['queries'] (empty windows, status PENDING).

    Returns the new query records that were inserted. Already-saved queries are left untouched
    (NIL_VERIFIED / split trees stay as they are).
    """
    saved_plan = saved_plan if isinstance(saved_plan, dict) else {"version": 1, "queries": {}}
    saved_plan.setdefault("queries", {})
    added = []
    for q in queries_for_resume(planned_union_queries, saved_plan, max_villages_per_query):
        if q.get("resumed"):
            continue
        sig = query_signature(q.get("sro_name", ""), q.get("villages") or q.get("deed_villages") or [], q.get("surveys") or [])
        if sig in saved_plan["queries"]:
            continue
        rec = {
            "query_id": q["query_id"],
            "signature": sig,
            "sro_name": q.get("sro_name", ""),
            "villages": list(q.get("villages") or q.get("deed_villages") or []),
            "surveys": [list(p) for p in (q.get("surveys") or [])],
            "survey_meta": list(q.get("survey_meta") or []),
            "village_meta": list(q.get("village_meta") or []),
            "sro_meta": list(q.get("sro_meta") or []),
            "unsourced_villages": list(q.get("unsourced_villages") or []),
            "unsourced_sros": list(q.get("unsourced_sros") or []),
            "date_start": q.get("date_start"),
            "date_end": q.get("date_end"),
            "threshold": saved_plan.get("settings", {}).get("threshold"),
            "windows": [],
            "split_tree": [],
            "warnings": [],
            "resumed_windows": 0,
            "status": "PENDING",
            "rationale": q.get("rationale"),
        }
        saved_plan["queries"][sig] = rec
        added.append(rec)
    return added


def count_pdf_records(pdf_path: str) -> Optional[Dict[str, int]]:
    """EC transactions extracted from a certificate PDF.

    Returns unique document ids, entry count, and property-row (schedule) count.
    Identity / CERTIFIED compares the portal count to property rows OR unique
    serials (a deed may be listed once per survey row).
    """
    try:
        from pdf_deterministic_extractor import PDFDeterministicExtractor
        res = PDFDeterministicExtractor.extract_from_pdf(pdf_path)
    except Exception:
        return None
    entries = res.get("entries") or []
    ids = set()
    property_rows = 0
    for e in entries:
        reg = e.get("registration_particulars", {}) or {}
        d_id = reg.get("document_id") or f"{reg.get('document_number')}/{reg.get('registration_year')}"
        ids.add(str(d_id))
        scheds = e.get("schedules") or []
        property_rows += max(len(scheds), 1) if e else 0
    if not entries:
        property_rows = 0
    return {
        "unique": len(ids) if ids else len(entries),
        "rows": property_rows if entries else 0,
        "entries": len(entries),
    }


class ECCountFirstRunner:
    """Executes one combined query with count-first recursive date halving. See module docstring."""

    def __init__(
        self,
        search_fn: Callable[..., Dict[str, Any]],
        threshold: Optional[int] = None,
        min_span_days: Optional[int] = None,
        max_searches: Optional[int] = None,
        plan_path: str = "",
        pdf_dir: str = "",
        count_pdf_fn: Callable[[str], Optional[int]] = count_pdf_records,
        log_callback: Optional[Callable[[str], None]] = None,
        error_print_attempts: int = PRINT_MAX_ATTEMPTS,
        is_daily_limited: Optional[Callable[[], bool]] = None,
        on_daily_limit: Optional[Callable[[], None]] = None,
        user_log: Optional[Callable[[str], None]] = None,
        download_fn: Optional[Callable[..., Dict[str, Any]]] = None,
        ledger: Any = None,
        as_on_date: Optional[str] = None,
        print_scope_mode: Optional[str] = None,
        rows_first_mode: Optional[bool] = None,
    ):
        self.search_fn = search_fn
        self.download_fn = download_fn
        self.ledger = ledger
        self._as_on_override = as_on_date
        self.threshold = int(threshold if threshold is not None else default_threshold())
        self.min_span_days = int(min_span_days if min_span_days is not None else default_min_span_days())
        self.max_searches = int(max_searches if max_searches is not None else default_max_searches())
        # Print scope (t112u): the portal prints the criteria's full period, not the window,
        # so an over-cap query is split by survey row, not by date. See ec_constants.print_scope.
        self.print_scope = print_scope_mode or print_scope()
        self.rows_first = bool(rows_first() if rows_first_mode is None else rows_first_mode)
        self._scope_blocked_qids: set = set()
        self.plan_path = plan_path
        self.pdf_dir = pdf_dir
        self.count_pdf_fn = count_pdf_fn
        self.log = log_callback or print
        self.user_log = user_log or (lambda m: None)
        self.error_print_attempts = int(error_print_attempts)
        self._is_daily_limited = is_daily_limited or (lambda: False)
        self._on_daily_limit = on_daily_limit or (lambda: None)
        self.searches_used = 0
        self.daily_limit_hit = False
        self.portal_unhealthy = False
        self.plan = load_plan(plan_path)
        self.plan.setdefault("settings", {})
        self.plan["settings"].update({"threshold": self.threshold, "min_span_days": self.min_span_days,
                                      "max_searches": self.max_searches,
                                      "absolute_min_span_days": ABSOLUTE_MIN_SPAN_DAYS,
                                      "print_scope": self.print_scope,
                                      "rows_first": self.rows_first,
                                      "split_target_records": split_target_records()})
        # self.ledger already set from the constructor argument
        self.as_on_date = None  # set in run_query
        self._pdf_hashes: Dict[str, Tuple[str, str]] = {}
        self._tail_old: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._root_optimistic_done = False

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _span_days(start: str, end: str) -> int:
        return (ECDateSplitter.parse_date(end) - ECDateSplitter.parse_date(start)).days + 1

    def _stopped(self) -> bool:
        if self._is_daily_limited():
            self.daily_limit_hit = True
        return self.daily_limit_hit

    def _pdf_path(self, qid: str, start: str, end: str, rec: Optional[Dict[str, Any]] = None,
                  surveys: Optional[List[Any]] = None) -> str:
        """Survey-row leaves share the same dates, so a strict-subset leaf gets its own file name."""
        if not self.pdf_dir:
            return ""
        tag = ""
        if rec is not None and surveys and self._surveys_key(surveys) != self._surveys_key(rec.get("surveys")):
            tag = "_R" + hashlib.sha256(repr(self._surveys_key(surveys)).encode("utf-8")).hexdigest()[:8]
        return os.path.join(self.pdf_dir, f"EC_{qid}{tag}_{start}_to_{end}.pdf")

    def _save(self) -> None:
        try:
            save_plan(self.plan_path, self.plan)
        except Exception as e:
            self.log(f"      [!] Could not save {PLAN_FILENAME}: {e}")

    # ------------------------------------------------------------------ resume
    def _certified_pdf_present(self, w: Dict[str, Any]) -> bool:
        p = w.get("pdf_saved") or ""
        return bool(p) and os.path.exists(p) and os.path.getsize(p) > 1000

    def _resumable(self, w: Dict[str, Any]) -> bool:
        """Phase-1 resume: the window already has a saved count (or is a verified NIL)."""
        if w.get("status") == NIL_VERIFIED:
            return True
        if w.get("status") not in COUNTED_REUSE_STATUSES:
            return False
        if w.get("status") == CERTIFIED and self._certified_pdf_present(w):
            return True
        return isinstance(w.get("search_count"), int)

    def _needs_download(self, w: Dict[str, Any]) -> bool:
        if w.get("status") == CERTIFIED and not self._certified_pdf_present(w):
            return isinstance(w.get("search_count"), int) and int(w["search_count"]) > 0
        if w.get("status") in DOWNLOAD_RETRY_STATUSES:
            return isinstance(w.get("search_count"), int) and int(w["search_count"]) > 0
        return False


    def _surveys_key(self, surveys: Optional[List[Any]] = None) -> Tuple[Tuple[str, str], ...]:
        return tuple(_survey_key(s) for s in (surveys or []))

    def _survey_kw(self, rec, surveys) -> Dict[str, Any]:
        """Pass `surveys` to the transport only for a strict subset of the query's rows."""
        full = self._surveys_key(rec.get("surveys"))
        sub = self._surveys_key(surveys)
        if surveys and sub != full:
            return {"surveys": [list(p) for p in surveys]}
        return {}

    def _call_search(self, **kwargs) -> Dict[str, Any]:
        try:
            return self.search_fn(**kwargs) or {}
        except TypeError:
            # Older fakes / transports may not accept every keyword.
            kwargs.pop("optimistic", None)
            kwargs.pop("surveys", None)
            kwargs.pop("expected_count", None)
            kwargs.pop("attempt", None)
            kwargs.pop("count_only", None)
            try:
                return self.search_fn(**kwargs) or {}
            except TypeError:
                return self.search_fn(
                    start=kwargs.get("start"), end=kwargs.get("end"),
                    out_pdf_path=kwargs.get("out_pdf_path", ""),
                    print_attempts=kwargs.get("print_attempts", 0),
                ) or {}

    def _pin_as_on(self) -> str:
        pinned = self._as_on_override or pin_as_on_date()
        self.as_on_date = pinned
        if not self.plan.get("as_on_date"):
            self.plan["as_on_date"] = pinned
            self.plan["as_on_pinned_at"] = now_ist().isoformat()
        return pinned

    def _breaker_blocks(self) -> bool:
        led = self.ledger
        if self.portal_unhealthy:
            return True
        if led is not None and hasattr(led, "breaker_blocks") and led.breaker_blocks():
            self.portal_unhealthy = True
            return True
        return False

    def _note_sp_success(self) -> None:
        led = self.ledger
        if led is not None and hasattr(led, "note_search_print_success"):
            led.note_search_print_success()

    def _note_sp_failure(self, reason: str) -> bool:
        """Return True if the circuit breaker has now tripped."""
        led = self.ledger
        if led is None or not hasattr(led, "note_search_print_failure"):
            return False
        info = led.note_search_print_failure(reason)
        if info.get("tripped"):
            self.portal_unhealthy = True
        return bool(info.get("tripped"))

    def _prepare_tail(self, query: Dict[str, Any], done: Dict[Tuple[str, str], Dict[str, Any]]):
        """On resume, keep old as-on for certified immutable windows; re-count the tail."""
        old = self.plan.get("as_on_date")
        new = self.as_on_date
        if not old or not new or old == new:
            return query, done, None
        try:
            old_dt = ECDateSplitter.parse_date(old)
            new_dt = ECDateSplitter.parse_date(new)
        except Exception:
            return query, done, None
        if new_dt <= old_dt:
            return query, done, None
        immutable: Dict[Tuple[str, str], Dict[str, Any]] = {}
        tails = []
        for (s, e, *_sk), w in done.items():
            w.setdefault("as_on_date", old)
            try:
                end_dt = ECDateSplitter.parse_date(e)
            except Exception:
                immutable[(s, e, *_sk)] = w
                continue
            if end_dt < old_dt and w.get("status") in (CERTIFIED, NIL_VERIFIED, TAIL_GREW):
                immutable[(s, e, *_sk)] = w
            elif end_dt >= old_dt:
                tails.append(dict(w))
            else:
                immutable[(s, e, *_sk)] = w
        if not tails:
            # Query itself ended on the old as-on: extend and recount the open end.
            try:
                q_end = ECDateSplitter.parse_date(query.get("date_end") or "")
            except Exception:
                q_end = None
            if q_end == old_dt:
                q = dict(query)
                q["date_end"] = new
                self.plan["prior_as_on_date"] = old
                self.plan["as_on_date"] = new
                return q, immutable, {"old_as_on": old, "new_as_on": new, "tails": []}
            return query, done, None
        q = dict(query)
        q["date_end"] = new
        self.plan["prior_as_on_date"] = old
        self.plan["as_on_date"] = new
        # Re-count each tail with its start .. new as-on (windows that ended on the old as-on).
        for w in tails:
            new_end = new if ECDateSplitter.parse_date(w["date_end"]) >= old_dt else w["date_end"]
            self._tail_old[(w["date_start"], new_end)] = w
        return q, immutable, {"old_as_on": old, "new_as_on": new, "tails": tails}

    def _overflow_action(self, rec, qid, start, end, done, depth, count, surveys) -> Optional[int]:
        """31-day floor, then escalate to 1 day, then survey-row split, then hole."""
        span = self._span_days(start, end)
        reason = f"count {count} > threshold {self.threshold}"
        if self.print_scope == PRINT_SCOPE_FULL_PERIOD:
            # The portal prints the criteria's full period whatever window was searched, so a
            # date split cannot make this print smaller. Split by verbatim survey row only.
            if len(surveys or []) > 1:
                self.user_log(f"OVERFLOW  {qid}  {start} .. {end}  count={count}  — survey-row split "
                              f"(print emits the full period; date split cannot shrink it)")
                return self._split_surveys(rec, qid, start, end, done, depth, count, surveys)
            self.log(
                f"      [!] {count} records (> {self.threshold}) for a single survey row; the portal prints the full "
                f"period, so a date split cannot help. Marking {OVERFLOW_AT_MIN_SPAN} (needs another criterion split)."
            )
            self._leaf(rec, start, end, OVERFLOW_AT_MIN_SPAN, count,
                       reason=f"count {count} > threshold {self.threshold} for one survey row; print scope is "
                              f"full period so date windows do not reduce a print",
                       surveys=list(surveys or rec.get("surveys") or []))
            return count
        if span > self.min_span_days:
            self.user_log(f"OVERFLOW  {qid}  {start} .. {end}  count={count}  — proportional split")
            return self._split(rec, qid, start, end, done, depth, count, reason, surveys)
        if span > ABSOLUTE_MIN_SPAN_DAYS:
            self.user_log(
                f"OVERFLOW  {qid}  {start} .. {end}  count={count}  — escalate below "
                f"{self.min_span_days}d toward {ABSOLUTE_MIN_SPAN_DAYS}d"
            )
            return self._split(rec, qid, start, end, done, depth, count, reason + " (escalation <31d)", surveys)
        if len(surveys or []) > 1:
            self.user_log(f"OVERFLOW  {qid}  {start} .. {end}  count={count}  — survey-row split")
            return self._split_surveys(rec, qid, start, end, done, depth, count, surveys)
        self.log(
            f"      [!] {count} records in {start}..{end} (> {self.threshold}) at minimum "
            f"span {span}d with a single survey row. Marking {OVERFLOW_AT_MIN_SPAN}."
        )
        self._leaf(rec, start, end, OVERFLOW_AT_MIN_SPAN, count,
                   reason=f"count {count} > threshold {self.threshold} at minimum span {span} days "
                          f"after survey-row split",
                   surveys=list(surveys or rec.get("surveys") or []))
        return count

    # ------------------------------------------------------------------ main
    def run_query(self, query: Dict[str, Any]) -> Dict[str, Any]:
        """
        query: {query_id, sro_name, villages: [names], surveys: [[s, sub], ...], date_start, date_end}
        Returns the stored query record (with final `windows`, `warnings`, `stats`).
        """
        sig = query_signature(query.get("sro_name", ""), query.get("villages") or [], query.get("surveys") or [])
        qid = query.get("query_id") or f"UQ_{sig}"
        try:
            legal_start, legal_end, date_note = ECDateSplitter.clamp_search_period(
                query.get("date_start") or "", query.get("date_end") or "")
        except ValueError as exc:
            self.user_log(f"DATE_CHECK  {qid}  {exc}. No portal search was made.")
            self.log(f"      [!] {qid}: {exc}. No portal search was made.")
            rec = {
                "query_id": qid, "signature": sig, "sro_name": query.get("sro_name", ""),
                "villages": list(query.get("villages") or []),
                "surveys": [list(p) for p in (query.get("surveys") or [])],
                "date_start": query.get("date_start") or "", "date_end": query.get("date_end") or "",
                "threshold": self.threshold, "windows": [], "split_tree": [],
                "warnings": [{"type": "DATE_OUT_OF_RANGE", "reason": str(exc)}],
                "status": "INCOMPLETE", "stats": {"searches_used_total": self.searches_used, "final_windows": 0},
            }
            rec["windows"].append({
                "date_start": query.get("date_start") or "", "date_end": query.get("date_end") or "",
                "status": FAILED, "reason": str(exc), "search_count": None,
            })
            self.plan["queries"][sig] = rec
            self._save()
            return rec
        if date_note:
            self.user_log(
                f"DATE_CHECK  {qid}  {date_note}. Searching {legal_start} .. {legal_end} "
                f"(the illegal date was not sent to the portal)."
            )
            self.log(f"      [i] {qid}: {date_note}. Searching {legal_start} .. {legal_end}.")
            query = dict(query, date_start=legal_start, date_end=legal_end)
        prev = self.plan["queries"].get(sig) or {}
        prev_sk = self._surveys_key(prev.get("surveys"))
        done = {(w["date_start"], w["date_end"],
                 self._surveys_key(w.get("surveys")) if w.get("surveys") is not None else prev_sk): w
                for w in prev.get("windows", []) if self._resumable(w)}
        # Internal nodes already counted over the threshold on a previous run: split again without
        # spending a new count search on them.
        self._prev_split = {(n["date_start"], n["date_end"],
                             self._surveys_key(n.get("surveys")) if n.get("surveys") is not None else prev_sk): n["search_count"]
                            for n in prev.get("split_tree", [])
                            if isinstance(n.get("search_count"), int) and n["search_count"] > self.threshold}
        self._pin_as_on()
        if self._breaker_blocks():
            br = self.ledger.get_breaker() if self.ledger is not None and hasattr(self.ledger, "get_breaker") else {}
            rec = {
                "query_id": qid,
                "signature": sig,
                "sro_name": query.get("sro_name", ""),
                "villages": list(query.get("villages") or []),
                "surveys": [list(p) for p in (query.get("surveys") or [])],
                "survey_meta": list(query.get("survey_meta") or []),
                "village_meta": list(query.get("village_meta") or []),
                "sro_meta": list(query.get("sro_meta") or []),
                "unsourced_villages": list(query.get("unsourced_villages") or []),
                "unsourced_sros": list(query.get("unsourced_sros") or []),
                "date_start": query["date_start"],
                "date_end": query["date_end"],
                "threshold": self.threshold,
                "windows": [],
                "split_tree": [],
                "warnings": [{"type": PORTAL_UNHEALTHY, "reason": (br or {}).get("reason"),
                              "earliest_retry": (br or {}).get("earliest_retry")}],
                "resumed_windows": 0,
                "status": PORTAL_UNHEALTHY,
                "as_on_date": self.plan.get("as_on_date"),
            }
            rec["windows"].append({
                "date_start": query["date_start"], "date_end": query["date_end"],
                "status": PORTAL_UNHEALTHY,
                "reason": (br or {}).get("reason") or "circuit breaker open",
                "search_count": None,
            })
            self.plan["queries"][sig] = rec
            self._save()
            self.user_log(f"{PORTAL_UNHEALTHY}  {qid}  breaker open until {(br or {}).get('earliest_retry')}")
            return rec

        query, done, tail_info = self._prepare_tail(query, done)
        rec = {
            "query_id": qid,
            "signature": sig,
            "sro_name": query.get("sro_name", ""),
            "villages": list(query.get("villages") or []),
            "surveys": [list(p) for p in (query.get("surveys") or [])],
            "survey_meta": list(query.get("survey_meta") or []),
            "village_meta": list(query.get("village_meta") or []),
            "sro_meta": list(query.get("sro_meta") or []),
            "unsourced_villages": list(query.get("unsourced_villages") or []),
            "unsourced_sros": list(query.get("unsourced_sros") or []),
            "date_start": query["date_start"],
            "date_end": query["date_end"],
            "threshold": self.threshold,
            "windows": [],      # final (leaf) windows
            "split_tree": [],   # every counted node, for audit
            "warnings": [],
            "resumed_windows": 0,
            "as_on_date": self.plan.get("as_on_date"),
        }
        if tail_info:
            rec["prior_as_on_date"] = tail_info.get("old_as_on")
        self.plan["queries"][sig] = rec
        if done:
            self.log(f"      [↺] Resume: {len(done)} counted window(s) of {qid} reused from {PLAN_FILENAME}.")

        self.user_log("Phase 1: counting...")
        if tail_info and tail_info.get("tails"):
            # Prefix already certified under the old as-on stays; only the tail is re-counted.
            for w in done.values():
                rec["windows"].append(dict(w, resumed=True, as_on_date=w.get("as_on_date") or tail_info.get("old_as_on")))
                rec["resumed_windows"] += 1
            for w in tail_info["tails"]:
                new_end = rec["date_end"]
                self._process(rec, qid, w["date_start"], new_end, done={}, depth=0,
                              surveys=[list(p) for p in (w.get("surveys") or rec["surveys"])])
        elif (self.print_scope == PRINT_SCOPE_FULL_PERIOD and self.rows_first and len(rec["surveys"]) > 1):
            # Never make an over-cap full-range search first: count (and, if within cap, print)
            # each verbatim survey row over the full period; each row is its own leaf.
            self.user_log(f"ROWS_FIRST  {qid}  {len(rec['surveys'])} survey rows counted separately "
                          f"(no combined full-range count)")
            for row in rec["surveys"]:
                self._process(rec, qid, query["date_start"], query["date_end"], done, depth=0,
                              surveys=[list(row)])
        else:
            self._process(rec, qid, query["date_start"], query["date_end"], done, depth=0,
                          surveys=[list(p) for p in rec["surveys"]])
        self._save()

        self._download_leaves(rec, qid)

        ok = all(w["status"] in OK_STATUSES for w in rec["windows"]) and bool(rec["windows"])
        rec["status"] = "COMPLETE" if ok else (PORTAL_DAILY_LIMIT if self.daily_limit_hit else "INCOMPLETE")
        rec["stats"] = {"searches_used_total": self.searches_used, "final_windows": len(rec["windows"]),
                        "ok_windows": sum(1 for w in rec["windows"] if w["status"] in OK_STATUSES)}
        self._save()
        return rec

    def _covered_by_resume(self, done: Dict[Tuple[str, str], Dict[str, Any]], start: str, end: str) -> List[Dict[str, Any]]:
        """Resumed leaves exactly tiling [start, end] (contiguous, inside the window) or []."""
        try:
            s0, e0 = ECDateSplitter.parse_date(start), ECDateSplitter.parse_date(end)
        except Exception:
            return []
        inside = sorted((w for (a, b, *_k), w in done.items()
                         if ECDateSplitter.parse_date(a) >= s0 and ECDateSplitter.parse_date(b) <= e0),
                        key=lambda w: ECDateSplitter.parse_date(w["date_start"]))
        if not inside:
            return []
        cur = s0
        for w in inside:
            if ECDateSplitter.parse_date(w["date_start"]) != cur:
                return []
            cur = ECDateSplitter.parse_date(w["date_end"]) + timedelta(days=1)
        return inside if cur == e0 + timedelta(days=1) else []

    def _leaf(self, rec, start, end, status, count=None, reason="", **extra) -> Dict[str, Any]:
        surveys = extra.pop("surveys", None)
        w = {"date_start": start, "date_end": end, "status": status, "search_count": count,
             "villages": rec["villages"],
             "surveys": list(surveys if surveys is not None else rec["surveys"]),
             "reason": reason,
             "as_on_date": extra.pop("as_on_date", None) or self.plan.get("as_on_date")}
        w.update(extra)
        rec["windows"].append(w)
        self._save()
        return w

    def _process(self, rec, qid, start, end, done, depth, surveys=None) -> Optional[int]:
        """Returns the window's search count when known (for the parent sum check)."""
        surveys = [list(p) for p in (surveys if surveys is not None else rec.get("surveys") or [])]
        if done:
            want = self._surveys_key(surveys)
            done = {k: w for k, w in done.items()
                    if self._surveys_key(w.get("surveys") if w.get("surveys") is not None else rec.get("surveys")) == want}
        tiled = self._covered_by_resume(done, start, end)
        if tiled:
            for w in tiled:
                w2 = dict(w, resumed=True)
                rec["windows"].append(w2)
                rec["resumed_windows"] += 1
            counts = [w.get("search_count") for w in tiled]
            return sum(counts) if all(isinstance(c, int) for c in counts) else None

        prev_cnt = getattr(self, "_prev_split", {}).get((start, end, self._surveys_key(surveys)))
        if prev_cnt is not None and self._span_days(start, end) > ABSOLUTE_MIN_SPAN_DAYS:
            rec["split_tree"].append({"date_start": start, "date_end": end, "depth": depth, "search_count": prev_cnt,
                                      "pdf_status": "OVERFLOW", "session": "resumed_count"})
            return self._overflow_action(rec, qid, start, end, done, depth, prev_cnt, surveys)

        if self._stopped() or self._breaker_blocks():
            status = PORTAL_UNHEALTHY if self._breaker_blocks() and not self._is_daily_limited() else PORTAL_DAILY_LIMIT
            self._leaf(rec, start, end, status, reason="stopped before search", surveys=surveys)
            return None
        if self.searches_used >= self.max_searches:
            self.user_log(f"BUDGET_EXHAUSTED  {qid}  {start} .. {end}  (not searched)")
            self._leaf(rec, start, end, BUDGET_EXHAUSTED, reason=f"search budget {self.max_searches} exhausted; not searched",
                       surveys=surveys)
            return None

        out_pdf = self._pdf_path(qid, start, end, rec, surveys)
        optimistic = (depth == 0 and not self._root_optimistic_done and not done
                      and start == rec.get("date_start") and end == rec.get("date_end")
                      and not self._tail_old)
        if optimistic:
            self._root_optimistic_done = True
            self.log(f"      [First contact] {qid} {start} .. {end} (print immediately if count <= {self.threshold})")
            self.user_log(f"FIRST_CONTACT  {qid}  {start} .. {end}")
            res = self._call_search(start=start, end=end, out_pdf_path=out_pdf, print_attempts=1,
                                    count_only=False, optimistic=True, **self._survey_kw(rec, surveys))
        else:
            self.log(f"      [Count] {qid} {start} .. {end} (depth={depth}, threshold={self.threshold})")
            res = self._call_search(start=start, end=end, out_pdf_path=out_pdf, print_attempts=0,
                                    count_only=True, **self._survey_kw(rec, surveys))
        self.searches_used += int(res.get("_searches_used") or 1)
        count = res.get("portal_record_count")
        count = int(count) if isinstance(count, (int, float)) or (isinstance(count, str) and count.isdigit()) else None
        node = {"date_start": start, "date_end": end, "depth": depth, "search_count": count,
                "surveys": [list(p) for p in surveys],
                "pdf_status": res.get("pdf_status"), "session": res.get("_session_mode"),
                "optimistic": bool(optimistic)}
        rec["split_tree"].append(node)

        if res.get("daily_limit"):
            self.daily_limit_hit = True
            self._on_daily_limit()
            self.log("      [!] PORTAL_DAILY_LIMIT: stopping all portal calls. Window is NOT 'no records'.")
            self._leaf(rec, start, end, PORTAL_DAILY_LIMIT, count, reason="'Maximum Limit of 100 request' page",
                       surveys=surveys)
            return count

        if res.get("split_needed") or res.get("overflow"):
            return self._overflow_action(rec, qid, start, end, done, depth, count, surveys)

        if res.get("nil"):
            if res.get("count_field_present") and (count or 0) == 0:
                self.user_log(f"NIL  {qid}  {start} .. {end}  count=0")
                self._leaf(rec, start, end, NIL_VERIFIED, 0, reason="countNoRecords=0", surveys=surveys)
                return 0
            self._leaf(rec, start, end, FAILED, count, reason="NIL_UNVERIFIED (count field not rendered)",
                       surveys=surveys)
            return None

        blocked = res.get("transient") or res.get("daily_limit") or res.get("session_rejected") or res.get("unrendered") or (
            res.get("pdf_status") in (
                "PORTAL_TRANSIENT_ERROR", "ERROR_PAGE", "PRINT_FAILED", "IDENTITY_MISMATCH",
                "SESSION_REJECTED", "SEARCH_FAILED", "SESSION_INIT_FAILED", "UNRENDERED_SEARCH",
                "PORTAL_DAILY_LIMIT",
            )
        )
        # Optimistic first contact printed in the same session.
        pdf = res.get("pdf_saved")
        if optimistic and count is not None and count <= self.threshold and res.get("success") and pdf and os.path.exists(pdf):
            w = self._leaf(rec, start, end, COUNTED, count, reason="optimistic first contact printed",
                           surveys=surveys)
            self._apply_pdf_count(rec, qid, w, pdf, count, res.get("identity") or {}, res.get("print_meta") or {})
            return count

        if optimistic and count is not None and count <= self.threshold and blocked:
            # Count is known but the first-contact print failed; Phase 2 retries in a fresh session.
            self.user_log(f"COUNTED  {qid}  {start} .. {end}  count={count}  (print deferred after first-contact failure)")
            self._leaf(rec, start, end, COUNTED, count, reason="first-contact print failed; Phase 2 will retry",
                       surveys=surveys)
            return count
        if count is not None and count <= self.threshold and not blocked and (
            res.get("count_field_present") or res.get("count_only") or res.get("success")
            or res.get("pdf_status") in ("COUNT_ONLY", "COUNTED", None, "CERTIFIED")
        ):
            self.user_log(f"COUNTED  {qid}  {start} .. {end}  count={count}")
            self._leaf(rec, start, end, COUNTED, count, reason="Phase 1 count; download deferred", surveys=surveys)
            return count

        # Search/print error (not a captcha OCR retry).
        if blocked:
            self._note_sp_failure(str(res.get("pdf_status") or res.get("error") or "SEARCH_FAILED"))
        self._leaf(rec, start, end, FAILED, count, reason=str(res.get("pdf_status") or res.get("error") or "SEARCH_FAILED"),
                   surveys=surveys)
        return count


    def _download_leaves(self, rec: Dict[str, Any], qid: str) -> None:
        pending = [w for w in rec["windows"] if self._needs_download(w)]
        n = len(pending)
        if not n:
            return
        for i, w in enumerate(pending, 1):
            if self._stopped():
                w["status"] = PORTAL_DAILY_LIMIT
                w["reason"] = "daily limit reached before download"
                continue
            self.user_log(
                f"Phase 2: downloading window {i}/{n}  {w['date_start']} .. {w['date_end']}  "
                f"count={w.get('search_count')}"
            )
            self._download_window(rec, qid, w)
            # A PDF_EXCEEDS_COUNT split may have appended new COUNTED leaves.
            if rec.pop("_refetch_pending", False):
                extra = [nw for nw in rec["windows"] if self._needs_download(nw) and nw not in pending]
                pending.extend(extra)
                n = len(pending)
        self._save()

    def _apply_pdf_count(self, rec, qid, w, pdf, count, identity, print_meta) -> None:
        n_raw = self.count_pdf_fn(pdf) if pdf else None
        if isinstance(n_raw, dict):
            n_pdf = n_raw.get("unique")
            w["pdf_counts"] = n_raw
        else:
            n_pdf = n_raw
        w["pdf_saved"] = pdf
        w["pdf_record_count"] = n_pdf
        w["identity"] = identity or {}
        w["print_meta"] = print_meta or {}
        # PDF guards (hash, monotonicity, dates inside the window).
        guards = self._pdf_guards(w, pdf, n_raw if isinstance(n_raw, dict) else None)
        w["pdf_guards"] = guards
        if guards.get("duplicate_hash"):
            w["status"] = IDENTITY_MISMATCH
            w["reason"] = f"PDF sha256 identical to another window ({guards['duplicate_hash']})"
            rec["warnings"].append({"type": "PDF_HASH_COLLISION", "date_start": w["date_start"],
                                    "date_end": w["date_end"], "other": guards["duplicate_hash"]})
            self.user_log(f"IDENTITY_MISMATCH  {qid}  {w['date_start']} .. {w['date_end']}  duplicate PDF hash")
            self._save()
            return
        unique, rows, n_entries, reported = self._pdf_size_metrics(n_raw, n_pdf)
        w["pdf_record_count"] = unique if unique is not None else n_pdf
        in_win, out_win, classified = self._window_entry_metrics(
            n_raw, unique if unique is not None else n_pdf, pdf,
            w.get("date_start") or "", w.get("date_end") or "",
        )
        w["pdf_size_metrics"] = {
            "unique": unique, "property_rows": rows, "entries": n_entries, "reported": reported,
            "in_window_unique": in_win, "out_window_unique": out_win,
        }
        if classified:
            w["window_counts"] = classified
        if out_win:
            w["out_of_window_extra"] = {
                "count": out_win,
                "docs": (classified or {}).get("out_window_docs") or [],
                "min_reg_date": (classified or {}).get("min_reg_date"),
                "max_reg_date": (classified or {}).get("max_reg_date"),
                "date_sorted": (classified or {}).get("date_sorted"),
            }
            rec["warnings"].append({
                "type": OUT_OF_WINDOW_EXTRA,
                "date_start": w["date_start"], "date_end": w["date_end"],
                "phase1_count": count, "in_window_unique": in_win,
                "out_window_unique": out_win,
                "date_sorted": (classified or {}).get("date_sorted"),
            })
            self.user_log(
                f"OUT_OF_WINDOW_EXTRA  {qid}  {w['date_start']} .. {w['date_end']}  "
                f"in={in_win} extra={out_win} search={count}"
            )

        # Certify on in-window unique == Phase-1 count. Extras outside the window
        # are flagged (kept for dedupe) and do not block CERTIFIED.
        # PDF_EXCEEDS_COUNT only when the *in-window* set is larger than the count.
        # Split only when in-window >= the overflow threshold, and cap retries so
        # a print that ignores the window (same long tail every time) cannot loop.
        exceeds = count is not None and isinstance(in_win, int) and in_win > count
        too_big = isinstance(in_win, int) and in_win >= self.threshold
        already = int(rec.get("exceed_splits") or 0)
        will_split = bool(exceeds and too_big and already < MAX_EXCEED_SPLITS)
        if exceeds:
            w["status"] = PDF_EXCEEDS_COUNT
            w["reason"] = (
                f"PDF_EXCEEDS_COUNT: {in_win} in-window record(s) > Phase-1/portal count {count}"
                + (f" ({out_win} out-of-window extra)" if out_win else "")
            )
            rec["warnings"].append({
                "type": PDF_EXCEEDS_COUNT,
                "date_start": w["date_start"], "date_end": w["date_end"],
                "phase1_count": count, "pdf_reported": reported,
                "in_window_unique": in_win, "out_window_unique": out_win,
                "metrics": w["pdf_size_metrics"],
                "will_split": will_split,
                "exceed_splits": already,
            })
            self.log(f"      [!] {w['reason']} for {w['date_start']}..{w['date_end']}.")
            self.user_log(f"PDF_EXCEEDS_COUNT  {qid}  {w['date_start']} .. {w['date_end']}  in={in_win} search={count}")
            if will_split:
                rec["exceed_splits"] = already + 1
                self._split_exceeded_window(rec, qid, w, in_win)
            elif too_big and already >= MAX_EXCEED_SPLITS:
                rec["warnings"].append({
                    "type": "PDF_EXCEEDS_COUNT_SPLIT_CAPPED",
                    "date_start": w["date_start"], "date_end": w["date_end"],
                    "in_window_unique": in_win, "cap": MAX_EXCEED_SPLITS,
                })
                self.user_log(f"PDF_EXCEEDS_COUNT  {qid}  split cap {MAX_EXCEED_SPLITS} reached; not splitting")
            self._save()
            return

        tail_old = self._tail_old.get((w["date_start"], w["date_end"]))
        if tail_old and count is not None and n_pdf is not None and n_pdf > (tail_old.get("search_count") or count):
            # Re-counted tail under a later as-on: extras dated after the old as-on → TAIL_GREW.
            # (Current Phase-1 count already matches the PDF; this is not an exceed.)
            w["prior_search_count"] = tail_old.get("search_count")
            w["status"] = TAIL_GREW
            w["reason"] = (
                f"TAIL_GREW: PDF has {n_pdf} record(s) after recount under as-on "
                f"{self.plan.get('as_on_date')}; prior count {tail_old.get('search_count')} "
                f"as-on {tail_old.get('as_on_date') or self.plan.get('prior_as_on_date')}"
            )
            self.user_log(f"TAIL_GREW  {qid}  {w['date_start']} .. {w['date_end']}  pdf={n_pdf} prior={tail_old.get('search_count')}")
            self._note_sp_success()
            self._save()
            return
        compare = in_win if isinstance(in_win, int) else n_pdf
        if count is not None and compare is not None and compare == count:
            w["status"] = CERTIFIED
            w["reason"] = "OK"
            if out_win:
                w["reason"] = f"OK with {out_win} OUT_OF_WINDOW_EXTRA"
            if guards.get("flags"):
                extra = ("; " if out_win else " with flags: ") + ",".join(guards["flags"])
                w["reason"] = ("OK" if not out_win else w["reason"]) + extra
            self.user_log(
                f"CERTIFIED  {qid}  {w['date_start']} .. {w['date_end']}  "
                f"in={compare} search={count}  {os.path.basename(pdf)}"
            )
            self._note_sp_success()
            self._cache_store(rec, w, pdf, count, identity)
        else:
            w["status"] = INCOMPLETE_COUNT_MISMATCH
            w["reason"] = f"PDF in-window {compare} != Phase-1 count {count} (pdf unique={n_pdf})"
            self.log(f"      [!] {w['reason']} for {w['date_start']}..{w['date_end']}: window INCOMPLETE.")
            self.user_log(f"COUNT_MISMATCH  {qid}  {w['date_start']} .. {w['date_end']}  in={compare} pdf={n_pdf} search={count}")
        self._save()


    @staticmethod
    def _pdf_size_metrics(n_raw, n_pdf):
        unique = n_pdf if isinstance(n_pdf, int) else None
        rows = None
        n_entries = None
        if isinstance(n_raw, dict):
            if isinstance(n_raw.get("unique"), int):
                unique = n_raw["unique"]
            if isinstance(n_raw.get("property_rows"), int):
                rows = n_raw["property_rows"]
            elif isinstance(n_raw.get("rows"), int):
                rows = n_raw["rows"]
            if isinstance(n_raw.get("entries"), int):
                n_entries = n_raw["entries"]
        reported_vals = [x for x in (unique, rows, n_entries, n_pdf if isinstance(n_pdf, int) else None) if isinstance(x, int)]
        reported = max(reported_vals) if reported_vals else unique
        return unique, rows, n_entries, reported

    def _window_entry_metrics(self, n_raw, unique, pdf, start, end):
        """Return (in_window_unique, out_window_unique, classified).

        If the count function already classified the PDF, use that. Otherwise
        try to extract dates from the file. If neither is possible (stub PDFs
        in tests), treat the reported unique count as in-window (no extras).
        """
        classified = {}
        in_w = out_w = None
        if isinstance(n_raw, dict):
            if isinstance(n_raw.get("in_window_unique"), int):
                in_w = n_raw["in_window_unique"]
            if isinstance(n_raw.get("out_window_unique"), int):
                out_w = n_raw["out_window_unique"]
        if in_w is None and pdf:
            try:
                from ec_pdf_guards import classify_pdf_window
                classified = classify_pdf_window(pdf, start, end) or {}
                if isinstance(classified.get("in_window_unique"), int):
                    in_w = classified["in_window_unique"]
                    out_w = classified.get("out_window_unique") or 0
            except Exception:
                classified = {}
        if in_w is None:
            in_w = unique if isinstance(unique, int) else None
            out_w = out_w if isinstance(out_w, int) else 0
        return in_w, (out_w or 0), classified

    def _split_exceeded_window(self, rec, qid, w, reported) -> None:
        """In-window unique >= 190 (or the overflow threshold) and larger than the Phase-1 count: split and re-fetch.

        Children are re-counted rather than trusted. A window already at the
        1-day / one-survey floor stays PDF_EXCEEDS_COUNT (visible hole).
        Split attempts are capped (MAX_EXCEED_SPLITS) so a print that ignores
        the date window cannot loop.
        """
        start, end = w["date_start"], w["date_end"]
        surveys = [list(p) for p in (w.get("surveys") or rec.get("surveys") or [])]
        span = self._span_days(start, end)
        if span <= 1 and len(surveys) <= 1:
            rec["warnings"].append({
                "type": "PDF_EXCEEDS_COUNT_AT_MIN_SPAN",
                "date_start": start, "date_end": end,
                "pdf_reported": reported,
            })
            self.user_log(f"PDF_EXCEEDS_COUNT  {qid}  {start} .. {end}  at minimum span; not splitting")
            return
        # Demote this leaf; children become the new leaves.
        if w in rec["windows"]:
            rec["windows"].remove(w)
        rec["split_tree"].append({
            "date_start": start, "date_end": end, "search_count": w.get("search_count"),
            "pdf_status": PDF_EXCEEDS_COUNT, "pdf_reported": reported,
            "session": "split_after_exceed",
        })
        self.user_log(
            f"PDF_EXCEEDS_COUNT  {qid}  {start} .. {end}  pdf={reported} >= {self.threshold}  — split and re-fetch"
        )
        # Count children against the *PDF* size so k = ceil(reported/160) is meaningful.
        self._overflow_action(rec, qid, start, end, done={}, depth=0,
                              count=int(reported) if isinstance(reported, int) else w.get("search_count"),
                              surveys=surveys)
        rec.setdefault("_refetch_pending", True)

    def _pdf_guards(self, w: Dict[str, Any], pdf: str, extracted: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        info: Dict[str, Any] = {"flags": []}
        try:
            from ec_pdf_guards import sha256_file, serial_monotonicity, dates_inside_window
        except Exception:
            return info
        try:
            digest = sha256_file(pdf)
            info["sha256"] = digest
            prev = self._pdf_hashes.get(digest)
            key = (w["date_start"], w["date_end"])
            if prev and prev != key:
                info["duplicate_hash"] = f"{prev[0]} .. {prev[1]}"
                info["flags"].append("PDF_HASH_COLLISION")
            else:
                self._pdf_hashes[digest] = key
        except Exception:
            pass
        entries = None
        if isinstance(extracted, dict) and isinstance(extracted.get("entries"), list):
            entries = extracted["entries"]
        if entries:
            mono = serial_monotonicity(entries)
            info["serial_monotonicity"] = mono
            info["flags"].extend(mono.get("flags") or [])
            inside = dates_inside_window(entries, w.get("date_start") or "", w.get("date_end") or "")
            info["dates_inside_window"] = inside
            info["flags"].extend(inside.get("flags") or [])
        return info

    def _print_scope_signal(self, last: Dict[str, Any], count: Any) -> Optional[int]:
        """Record count the portal tried to print when it exceeds the cap although the window did not."""
        if str(last.get("pdf_status") or "") not in ("ACK_COUNT_MISMATCH", "PORTAL_ERROR_AT_DOWNLOAD", "ERROR_PAGE",
                                                      "NOT_A_PDF", "PORTAL_TRANSIENT_ERROR"):
            return None
        n = (last.get("pdf_inspection") or {}).get("error_record_count")
        if n is None:
            n = (last.get("print_meta") or {}).get("ack_record_count")
        if isinstance(n, int) and isinstance(count, int) and n > self.threshold >= count:
            return n
        return None

    def _download_window(self, rec: Dict[str, Any], qid: str, w: Dict[str, Any]) -> None:
        start, end = w["date_start"], w["date_end"]
        count = w.get("search_count")
        if qid in self._scope_blocked_qids:
            w["status"] = PRINT_FAILED
            w["reason"] = ("SKIPPED_PRINT_SCOPE_FULL_PERIOD: an earlier window of this query showed the portal prints "
                           "the full period (> cap); date windows cannot print. No hits spent.")
            self.user_log(f"{PRINT_FAILED}  {qid}  {start} .. {end}  skipped (print scope = full period)")
            self._save()
            return
        if self._breaker_blocks():
            br = self.ledger.get_breaker() if self.ledger is not None and hasattr(self.ledger, "get_breaker") else {}
            w["status"] = PORTAL_UNHEALTHY
            w["reason"] = (br or {}).get("reason") or "circuit breaker open"
            self._save()
            return
        out_pdf = self._pdf_path(qid, start, end, rec, w.get("surveys"))
        cached = self._cache_lookup(rec, start, end, out_pdf, w.get("surveys"))
        if cached and os.path.exists(out_pdf):
            self.user_log(f"CACHE_HIT  {qid}  {start} .. {end}  (0 portal hits)")
            self._apply_pdf_count(
                rec, qid, w, out_pdf, count,
                cached.get("identity") or {"pdf_sha256": cached.get("pdf_sha256", "")},
                {"cache_hit": True, "pdf_sha256": cached.get("pdf_sha256", "")},
            )
            return
        fn = self.download_fn or self.search_fn
        backoffs = print_backoffs()
        n_try = max(1, int(self.error_print_attempts or 1))
        last: Dict[str, Any] = {}
        for attempt in range(1, n_try + 1):
            if self._stopped():
                w["status"] = PORTAL_DAILY_LIMIT
                w["reason"] = "daily limit reached during download"
                self._save()
                return
            if self.searches_used >= self.max_searches:
                w["status"] = BUDGET_EXHAUSTED
                w["reason"] = f"search budget {self.max_searches} exhausted; counted window not downloaded"
                self.user_log(f"BUDGET_EXHAUSTED  {qid}  {start} .. {end}  (not downloaded)")
                self._save()
                return
            try:
                last = fn(start=start, end=end, out_pdf_path=out_pdf, print_attempts=1,
                          count_only=False, expected_count=count, attempt=attempt,
                          **self._survey_kw(rec, w.get("surveys"))) or {}
            except TypeError:
                last = fn(start=start, end=end, out_pdf_path=out_pdf, print_attempts=1) or {}
            self.searches_used += int(last.get("_searches_used") or 1)
            if last.get("daily_limit"):
                self.daily_limit_hit = True
                self._on_daily_limit()
                w["status"] = PORTAL_DAILY_LIMIT
                w["reason"] = "'Maximum Limit of 100 request' page"
                self._save()
                return
            pdf = last.get("pdf_saved")
            if last.get("success") and pdf and os.path.exists(pdf):
                self._apply_pdf_count(rec, qid, w, pdf, count, last.get("identity") or {}, last.get("print_meta") or {})
                return
            # Never split a download window. Retry in a brand-new session (caller must
            # open one — this loop does not reuse a download session). Do not retry
            # when the generate/download count is the wrong window (saves hits).
            status_now = str(last.get("pdf_status") or "")
            if status_now in ("ACK_COUNT_MISMATCH", "SESSION_ALREADY_SEARCHED"):
                break
            if attempt < n_try:
                delay = backoffs[min(attempt - 1, len(backoffs) - 1)] if backoffs else 0
                if delay:
                    time.sleep(delay)
        if last.get("pdf_status") == "IDENTITY_MISMATCH":
            status = IDENTITY_MISMATCH
        elif last.get("pdf_status") in ("ACK_COUNT_MISMATCH", "SESSION_ALREADY_SEARCHED"):
            status = PRINT_FAILED
        else:
            status = PRINT_FAILED
        reason = str(last.get("error") or last.get("pdf_status") or "print failed")
        scope_n = self._print_scope_signal(last, count)
        if scope_n is not None:
            reason = (f"PRINT_SCOPE_FULL_PERIOD: portal print covered {scope_n} records (> cap {self.threshold}) "
                      f"for a window counted {count}; print ignores the date window. {reason}")
            rec["warnings"].append({"type": "PRINT_SCOPE_FULL_PERIOD", "date_start": start, "date_end": end,
                                    "window_count": count, "print_record_count": scope_n,
                                    "threshold": self.threshold, "print_scope": self.print_scope})
            if self.print_scope == PRINT_SCOPE_WINDOW:
                self._scope_blocked_qids.add(qid)
        ident = last.get("identity") or {}
        if ident.get("mismatches"):
            reason = f"{reason}; identity {ident.get('reason')}"
        tripped = self._note_sp_failure(reason)
        if tripped:
            status = PORTAL_UNHEALTHY
            reason = f"{PORTAL_UNHEALTHY}: {reason}"
        w["status"] = status
        w["reason"] = reason
        w["identity"] = ident
        w["print_meta"] = last.get("print_meta") or {}
        self.log(f"      [!] Print failed for {start}..{end} at Phase-1 count {count} (<= {self.threshold}); "
                 f"not splitting. Marking {status}.")
        self.user_log(f"{status}  {qid}  {start} .. {end}  count={count}  {reason}")
        rec["warnings"].append({"type": "PRINT_FAILED_NO_SPLIT", "date_start": start, "date_end": end,
                                "failed_at_count": count, "threshold": self.threshold, "status": status})
        self._save()


    def _cache_lookup(self, rec, start, end, dest_pdf, surveys=None):
        try:
            cache = ECWindowCache()
            return cache.get(
                rec.get("sro_id") or rec.get("sro_name") or "",
                rec.get("villages") or [],
                surveys or rec.get("surveys") or [],
                start, end, dest_pdf,
                as_on_date=self.plan.get("as_on_date") or self.as_on_date or "",
            )
        except Exception:
            return None

    def _cache_store(self, rec, w, pdf, count, identity):
        try:
            ECWindowCache().put(
                rec.get("sro_id") or rec.get("sro_name") or "",
                rec.get("villages") or w.get("villages") or [],
                w.get("surveys") or rec.get("surveys") or [],
                w.get("date_start") or "",
                w.get("date_end") or "",
                pdf,
                phase1_count=count,
                as_on_date=self.plan.get("as_on_date") or self.as_on_date or "",
                identity=identity or {},
                status=w.get("status") or "",
            )
        except Exception:
            return None

    def _split(self, rec, qid, start, end, done, depth, count, reason, surveys=None) -> Optional[int]:
        surveys = [list(p) for p in (surveys if surveys is not None else rec.get("surveys") or [])]
        target = split_target_records()
        pieces = ECDateSplitter.split_proportional(start, end, count if count is not None else 2, target=target)
        shown = " | ".join(f"{a}..{b}" for a, b in pieces)
        self.log(f"      [⇄] Split {start}..{end} ({reason}) -> {shown}")
        child_counts = []
        for a, b in pieces:
            child_counts.append(self._process(rec, qid, a, b, done, depth + 1, surveys=surveys))
        if count is not None and all(isinstance(c, int) for c in child_counts):
            if sum(child_counts) != count:
                rec["warnings"].append({"type": "SPLIT_COUNT_SUM_MISMATCH", "date_start": start, "date_end": end,
                                        "parent_count": count, "children_counts": child_counts})
                self.log(f"      [!] Split sum check: {child_counts} != {count} for {start}..{end} (coverage warning).")
        elif count is not None:
            rec["warnings"].append({"type": "SPLIT_COUNT_SUM_UNVERIFIED", "date_start": start, "date_end": end,
                                    "parent_count": count, "children_counts": child_counts})
        return count

    def _split_surveys(self, rec, qid, start, end, done, depth, count, surveys) -> Optional[int]:
        surveys = [list(p) for p in (surveys or [])]
        if len(surveys) <= 1:
            self._leaf(rec, start, end, OVERFLOW_AT_MIN_SPAN, count,
                       reason=f"count {count} > threshold {self.threshold} at 1-day span with one survey row",
                       surveys=surveys)
            return count
        mid = (len(surveys) + 1) // 2
        groups = [surveys[:mid], surveys[mid:]]
        groups = [g for g in groups if g]
        self.log(f"      [⇄] Survey-row split {start}..{end} ({len(surveys)} rows) -> "
                 + " | ".join(str(len(g)) for g in groups) + " row group(s)")
        child_counts = []
        for g in groups:
            child_counts.append(self._process(rec, qid, start, end, done, depth + 1, surveys=g))
        if count is not None and all(isinstance(c, int) for c in child_counts):
            # Survey subsets can overlap in portal counts; sum may exceed the parent.
            if sum(child_counts) != count:
                rec["warnings"].append({"type": "SPLIT_COUNT_SUM_MISMATCH", "date_start": start, "date_end": end,
                                        "parent_count": count, "children_counts": child_counts,
                                        "split": "survey-row"})
        return count
