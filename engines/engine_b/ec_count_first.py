"""
ec_count_first.py - Count-first EC window planner / executor (deterministic, no LLM)
=====================================================================================
Agreed design (user, Nov 2026; confirmed t70u — two strict phases):

  Phase 1 COUNT (session may be reused across counts; no certificate is printed):
    1. ONE combined EC query per SRO. Villages go 3 per query; survey rows are unlimited.
    2. Search the full period WITHOUT a PDF and read countNoRecords.
    3. While a window's count > threshold (default 190) halve the period and count each half.
       Child counts must sum to the parent (else a coverage warning). A window that cannot
       be halved below the minimum span is marked OVERFLOW_AT_MIN_SPAN.
    4. Every counted leaf is saved in ec_query_plan.json and reused on resume (no recount).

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
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from ec_date_splitter import ECDateSplitter
from ec_constants import overflow_threshold, PRINT_MAX_ATTEMPTS, print_backoffs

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
OK_STATUSES = (CERTIFIED, NIL_VERIFIED)
COUNTED_REUSE_STATUSES = (
    CERTIFIED, NIL_VERIFIED, COUNTED, PRINT_FAILED, IDENTITY_MISMATCH,
    INCOMPLETE_COUNT_MISMATCH, OVERFLOW_AT_MIN_SPAN, PORTAL_ERROR,
)
DOWNLOAD_RETRY_STATUSES = (
    COUNTED, PRINT_FAILED, IDENTITY_MISMATCH, INCOMPLETE_COUNT_MISMATCH, PORTAL_ERROR,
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
            "date_start": rec.get("date_start") or "01-Jan-1975",
            "date_end": rec.get("date_end") or "",
            "search_mode": rec.get("search_mode") or "SURVEY_WISE",
            "rationale": rec.get("rationale") or "Resumed count-first query; verified windows are reused.",
            "signature": sig,
            "resumed": True,
        }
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
        sro_k = str(sro).strip().casefold()
        dates = (uq.get("date_start") or "01-Jan-1975", uq.get("date_end") or "")
        bucket = missing_by_sro.setdefault(sro_k, {"sro_name": sro, "dates": dates,
                                                  "villages": OrderedDict(), "surveys": []})
        if not bucket.get("sro_name") and sro:
            bucket["sro_name"] = sro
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
            out.append({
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
            })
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
    """EC transactions extracted from a certificate PDF: {"unique": distinct document ids,
    "rows": extracted entries} (None if unreadable). Live-test open question: whether the portal's
    countNoRecords counts documents or schedule rows, so a match on either is accepted."""
    try:
        from pdf_deterministic_extractor import PDFDeterministicExtractor
        res = PDFDeterministicExtractor.extract_from_pdf(pdf_path)
    except Exception:
        return None
    entries = res.get("entries") or []
    ids = set()
    for e in entries:
        reg = e.get("registration_particulars", {}) or {}
        d_id = reg.get("document_id") or f"{reg.get('document_number')}/{reg.get('registration_year')}"
        ids.add(str(d_id))
    return {"unique": len(ids) if ids else len(entries), "rows": len(entries)}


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
    ):
        self.search_fn = search_fn
        self.download_fn = download_fn
        self.threshold = int(threshold if threshold is not None else default_threshold())
        self.min_span_days = int(min_span_days if min_span_days is not None else default_min_span_days())
        self.max_searches = int(max_searches if max_searches is not None else default_max_searches())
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
        self.plan = load_plan(plan_path)
        self.plan.setdefault("settings", {})
        self.plan["settings"].update({"threshold": self.threshold, "min_span_days": self.min_span_days,
                                      "max_searches": self.max_searches})

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _span_days(start: str, end: str) -> int:
        return (ECDateSplitter.parse_date(end) - ECDateSplitter.parse_date(start)).days + 1

    def _stopped(self) -> bool:
        if self._is_daily_limited():
            self.daily_limit_hit = True
        return self.daily_limit_hit

    def _pdf_path(self, qid: str, start: str, end: str) -> str:
        return os.path.join(self.pdf_dir, f"EC_{qid}_{start}_to_{end}.pdf") if self.pdf_dir else ""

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

    # ------------------------------------------------------------------ main
    def run_query(self, query: Dict[str, Any]) -> Dict[str, Any]:
        """
        query: {query_id, sro_name, villages: [names], surveys: [[s, sub], ...], date_start, date_end}
        Returns the stored query record (with final `windows`, `warnings`, `stats`).
        """
        sig = query_signature(query.get("sro_name", ""), query.get("villages") or [], query.get("surveys") or [])
        qid = query.get("query_id") or f"UQ_{sig}"
        prev = self.plan["queries"].get(sig) or {}
        done = {(w["date_start"], w["date_end"]): w for w in prev.get("windows", []) if self._resumable(w)}
        # Internal nodes already counted over the threshold on a previous run: split again without
        # spending a new count search on them.
        self._prev_split = {(n["date_start"], n["date_end"]): n["search_count"] for n in prev.get("split_tree", [])
                            if isinstance(n.get("search_count"), int) and n["search_count"] > self.threshold}
        rec = {
            "query_id": qid,
            "signature": sig,
            "sro_name": query.get("sro_name", ""),
            "villages": list(query.get("villages") or []),
            "surveys": [list(p) for p in (query.get("surveys") or [])],
            "date_start": query["date_start"],
            "date_end": query["date_end"],
            "threshold": self.threshold,
            "windows": [],      # final (leaf) windows
            "split_tree": [],   # every counted node, for audit
            "warnings": [],
            "resumed_windows": 0,
        }
        self.plan["queries"][sig] = rec
        if done:
            self.log(f"      [↺] Resume: {len(done)} counted window(s) of {qid} reused from {PLAN_FILENAME}.")

        self.user_log("Phase 1: counting...")
        self._process(rec, qid, query["date_start"], query["date_end"], done, depth=0)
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
        inside = sorted((w for (a, b), w in done.items()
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
        w = {"date_start": start, "date_end": end, "status": status, "search_count": count,
             "villages": rec["villages"], "surveys": rec["surveys"], "reason": reason}
        w.update(extra)
        rec["windows"].append(w)
        self._save()
        return w

    def _process(self, rec, qid, start, end, done, depth) -> Optional[int]:
        """Returns the window's search count when known (for the parent sum check)."""
        tiled = self._covered_by_resume(done, start, end)
        if tiled:
            for w in tiled:
                w2 = dict(w, resumed=True)
                rec["windows"].append(w2)
                rec["resumed_windows"] += 1
            counts = [w.get("search_count") for w in tiled]
            return sum(counts) if all(isinstance(c, int) for c in counts) else None

        prev_cnt = getattr(self, "_prev_split", {}).get((start, end))
        if prev_cnt is not None and self._span_days(start, end) > self.min_span_days:
            rec["split_tree"].append({"date_start": start, "date_end": end, "depth": depth, "search_count": prev_cnt,
                                      "pdf_status": "OVERFLOW", "session": "resumed_count"})
            return self._split(rec, qid, start, end, done, depth, prev_cnt, reason=f"resumed count {prev_cnt} > threshold {self.threshold}")

        if self._stopped():
            self._leaf(rec, start, end, PORTAL_DAILY_LIMIT, reason="daily limit reached earlier in this run; not searched")
            return None
        if self.searches_used >= self.max_searches:
            self.user_log(f"BUDGET_EXHAUSTED  {qid}  {start} .. {end}  (not searched)")
            self._leaf(rec, start, end, BUDGET_EXHAUSTED, reason=f"search budget {self.max_searches} exhausted; not searched")
            return None

        out_pdf = self._pdf_path(qid, start, end)
        self.log(f"      [Count] {qid} {start} .. {end} (depth={depth}, threshold={self.threshold})")
        res = self.search_fn(start=start, end=end, out_pdf_path=out_pdf, print_attempts=0,
                             count_only=True) or {}
        self.searches_used += int(res.get("_searches_used") or 1)
        count = res.get("portal_record_count")
        count = int(count) if isinstance(count, (int, float)) or (isinstance(count, str) and count.isdigit()) else None
        node = {"date_start": start, "date_end": end, "depth": depth, "search_count": count,
                "pdf_status": res.get("pdf_status"), "session": res.get("_session_mode")}
        rec["split_tree"].append(node)

        if res.get("daily_limit"):
            self.daily_limit_hit = True
            self._on_daily_limit()
            self.log("      [!] PORTAL_DAILY_LIMIT: stopping all portal calls. Window is NOT 'no records'.")
            self._leaf(rec, start, end, PORTAL_DAILY_LIMIT, count, reason="'Maximum Limit of 100 request' page")
            return count

        span = self._span_days(start, end)
        if res.get("split_needed") or res.get("overflow"):
            if span <= self.min_span_days:
                self.log(f"      [!] {count} records in {start}..{end} (> {self.threshold}) but span {span}d <= minimum {self.min_span_days}d.")
                self._leaf(rec, start, end, OVERFLOW_AT_MIN_SPAN, count,
                           reason=f"count {count} > threshold {self.threshold} at minimum span {span} days")
                return count
            self.user_log(f"OVERFLOW  {qid}  {start} .. {end}  count={count}  — split")
            return self._split(rec, qid, start, end, done, depth, count, reason=f"count {count} > threshold {self.threshold}")

        if res.get("nil"):
            if res.get("count_field_present") and (count or 0) == 0:
                self.user_log(f"NIL  {qid}  {start} .. {end}  count=0")
                self._leaf(rec, start, end, NIL_VERIFIED, 0, reason="countNoRecords=0")
                return 0
            self._leaf(rec, start, end, FAILED, count, reason="NIL_UNVERIFIED (count field not rendered)")
            return None

        # Phase 1 never prints. A clean count at or below the threshold is saved
        # and downloaded later in a fresh session.
        blocked = res.get("transient") or res.get("daily_limit") or res.get("session_rejected") or res.get("unrendered") or (
            res.get("pdf_status") in (
                "PORTAL_TRANSIENT_ERROR", "ERROR_PAGE", "PRINT_FAILED", "IDENTITY_MISMATCH",
                "SESSION_REJECTED", "SEARCH_FAILED", "SESSION_INIT_FAILED", "UNRENDERED_SEARCH",
                "PORTAL_DAILY_LIMIT",
            )
        )
        if count is not None and count <= self.threshold and not blocked and (
            res.get("count_field_present") or res.get("count_only") or res.get("success")
            or res.get("pdf_status") in ("COUNT_ONLY", "COUNTED", None)
        ):
            self.user_log(f"COUNTED  {qid}  {start} .. {end}  count={count}")
            self._leaf(rec, start, end, COUNTED, count, reason="Phase 1 count; download deferred")
            return count

        self._leaf(rec, start, end, FAILED, count, reason=str(res.get("pdf_status") or res.get("error") or "SEARCH_FAILED"))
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
        self._save()

    def _apply_pdf_count(self, rec, qid, w, pdf, count, identity, print_meta) -> None:
        n_raw = self.count_pdf_fn(pdf) if pdf else None
        if isinstance(n_raw, dict):
            cands = [v for v in (n_raw.get("unique"), n_raw.get("rows")) if isinstance(v, int)]
            n_pdf = n_raw.get("unique")
            if count is not None and count in cands:
                n_pdf = count
        else:
            n_pdf = n_raw
        w["pdf_saved"] = pdf
        w["pdf_record_count"] = n_pdf
        w["identity"] = identity or {}
        w["print_meta"] = print_meta or {}
        if count is not None and n_pdf is not None and n_pdf == count:
            w["status"] = CERTIFIED
            w["reason"] = "OK"
            self.user_log(f"CERTIFIED  {qid}  {w['date_start']} .. {w['date_end']}  count={count}  {os.path.basename(pdf)}")
        else:
            w["status"] = INCOMPLETE_COUNT_MISMATCH
            w["reason"] = f"PDF has {n_pdf} record(s), Phase-1 count {count}"
            self.log(f"      [!] PDF record count {n_pdf} != Phase-1 count {count} for {w['date_start']}..{w['date_end']}: window INCOMPLETE.")
            self.user_log(f"COUNT_MISMATCH  {qid}  {w['date_start']} .. {w['date_end']}  pdf={n_pdf} search={count}")
        self._save()

    def _download_window(self, rec: Dict[str, Any], qid: str, w: Dict[str, Any]) -> None:
        start, end = w["date_start"], w["date_end"]
        count = w.get("search_count")
        out_pdf = self._pdf_path(qid, start, end)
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
                          count_only=False, expected_count=count, attempt=attempt) or {}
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
            # open one — this loop does not reuse a download session).
            if attempt < n_try:
                delay = backoffs[min(attempt - 1, len(backoffs) - 1)] if backoffs else 0
                if delay:
                    time.sleep(delay)
        status = IDENTITY_MISMATCH if last.get("pdf_status") == "IDENTITY_MISMATCH" else PRINT_FAILED
        reason = str(last.get("error") or last.get("pdf_status") or "print failed")
        ident = last.get("identity") or {}
        if ident.get("mismatches"):
            reason = f"{reason}; identity {ident.get('reason')}"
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

    def _split(self, rec, qid, start, end, done, depth, count, reason) -> Optional[int]:

        (l0, l1), (r0, r1) = ECDateSplitter.split_interval(start, end)
        self.log(f"      [⇄] Split {start}..{end} ({reason}) -> {l0}..{l1} | {r0}..{r1}")
        c_left = self._process(rec, qid, l0, l1, done, depth + 1)
        c_right = self._process(rec, qid, r0, r1, done, depth + 1)
        if count is not None and c_left is not None and c_right is not None:
            if c_left + c_right != count:
                rec["warnings"].append({"type": "SPLIT_COUNT_SUM_MISMATCH", "date_start": start, "date_end": end,
                                        "parent_count": count, "children_counts": [c_left, c_right]})
                self.log(f"      [!] Split sum check: {c_left} + {c_right} != {count} for {start}..{end} (coverage warning).")
        elif count is not None:
            rec["warnings"].append({"type": "SPLIT_COUNT_SUM_UNVERIFIED", "date_start": start, "date_end": end,
                                    "parent_count": count, "children_counts": [c_left, c_right]})
        return count
