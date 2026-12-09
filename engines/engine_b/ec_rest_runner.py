"""Engine B REST EC runner: combined surveyWise, date-split, official PDFs.

Captcha-free REST is the main Engine B route. This module:

* takes Engine A union queries (full PR-chain villages + surveys, verbatim)
* sends one combined ``frmECSurveyBeans`` surveyWise body
* treats empty HTTP 200 / official overflow as overflow-without-count
* date-splits under 180 via ``ec_rest_split.plan_windows``
* never calls MailEC
* writes the official PDF untouched, plus a ``_fullwidth.pdf`` copy when the
  server drew columns past the MediaBox
* falls back to the website+captcha path only when REST is unreachable or
  keeps erroring (not for overflow, and not for the daily 1015 limit)

No live HTTP happens unless the supplied client uses a live transport.
"""

from __future__ import annotations

import os
import random
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from engines.engine_b.ec_constants import (
    ec_system_start_date,
    rest_cooldown_jitter_s,
    rest_cooldown_s,
    rest_max_download_records,
)
from engines.engine_b.ec_rest_footer import (
    FooterCountError,
    extract_pdf_text,
    parse_data_availability_from_text,
    parse_entry_count_from_text,
    parse_search_period_from_text,
)
from engines.engine_b.ec_rest_http import (
    KIND_DAILY_LIMIT,
    KIND_DOC_LIST,
    KIND_EMPTY_200,
    KIND_ERROR,
    KIND_NIL,
    KIND_OVERFLOW,
    KIND_PDF,
    KIND_UNREACHABLE,
    ClassifiedRestResponse,
    RestEcClient,
)
from engines.engine_b.ec_rest_pdf_fit import write_fullwidth_copy
from engines.engine_b.ec_rest_query import (
    SurveyRef,
    VillageUnit,
    expand_union,
    iter_beans,
    split_sro_id,
    survey_wise_body,
)
from engines.engine_b.ec_website_counter import CountConsistency, CountSourceUnavailable, WebsiteDailyLimit
from engines.engine_b.ec_rest_split import (
    KIND_COUNT as KIND_COUNT_RESULT,
    KIND_OVERFLOW_NO_COUNT,
    CountResult,
    RestSplitError,
    coverage_has_no_gaps,
    plan_verified_windows,
)

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_FALLBACK = "fallback"
STATUS_FAILED = "failed"

REASON_UNREACHABLE = "REST_UNREACHABLE"
REASON_REPEATED_ERROR = "REST_REPEATED_ERROR"
REASON_EMPTY_200_UNPROVEN = "EMPTY_200_UNPROVEN"
REASON_DAILY_LIMIT = "DAILY_LIMIT"
REASON_HARD_OVERFLOW = "HARD_OVERFLOW"
REASON_SPLIT = "SPLIT_FAILED"
REASON_NO_UNITS = "NO_RESOLVED_VILLAGES"

_DATE_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")

LogFn = Callable[[str], None]

try:
    import progress_events as _progress
except Exception:  # pragma: no cover - the runner also works without the customer page
    _progress = None


def _pe_set_captcha(purpose: str, item: str = "") -> None:
    if _progress is not None:
        _progress.set_captcha_context(purpose, item)


def _pe_clear_captcha() -> None:
    if _progress is not None:
        _progress.clear_captcha_context()


def _pe_step(number: int, message: str) -> None:
    if _progress is not None:
        _progress.step(number, message)


def _period_row(window: Any, status: str) -> Dict[str, Any]:
    return {
        "date_start": window.date_start,
        "date_end": window.date_end,
        "count": int(window.count or 0),
        "status": status,
    }


def _pe_periods(windows: Sequence[Any], status: str) -> None:
    """Tell the customer page which record periods will be collected (newest first)."""
    if _progress is None:
        return
    rows = []
    for w in windows:
        rows.append(_period_row(w, "none" if (w.status == "nil" or int(w.count or 0) == 0) else status))
    _progress.emit("periods", periods=rows)


def _pe_period_status(window: Any, status: str, count: Optional[int] = None) -> None:
    if _progress is None:
        return
    row = _period_row(window, status)
    if count is not None:
        row["fetched"] = int(count)
    _progress.emit("period_status", **row)


def _ist_tzinfo():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Calcutta")
    except Exception:
        from datetime import timezone
        return timezone(timedelta(hours=5, minutes=30))


def yesterday_ist(today: Optional[date] = None) -> date:
    current = today if today is not None else datetime.now(_ist_tzinfo()).date()
    return current - timedelta(days=1)


def format_rest_date(d: date) -> str:
    return d.strftime("%d-%b-%Y")


def parse_rest_date(text: str) -> date:
    return datetime.strptime(text.strip(), "%d-%b-%Y").date()


def cap_end_date(date_end: str, *, today: Optional[date] = None) -> str:
    """Official app caps the EC end date at yesterday."""
    end = parse_rest_date(date_end)
    cap = yesterday_ist(today)
    return format_rest_date(min(end, cap))


def sro_id_from_plan(union: Mapping[str, Any], envelope: Optional[Mapping[str, Any]] = None) -> str:
    """Office number for a union query.

    The planner often stores only the office name. The number is taken from the
    query, the harvested envelope, or the official SRO master (exact name).
    A name that is not on that list stays blank; it is never guessed.
    """
    for key in ("sro_id", "sroId"):
        if union.get(key):
            return split_sro_id(str(union[key]))
    for meta in union.get("sro_meta") or []:
        if isinstance(meta, dict) and meta.get("sro_id"):
            return split_sro_id(str(meta["sro_id"]))
    envelope = envelope or {}
    search = envelope.get("search_sro") or {}
    if search.get("sro_id"):
        return split_sro_id(str(search["sro_id"]))
    wanted = str(union.get("sro_name") or search.get("sro_name") or "").strip().lower()
    for era in envelope.get("sros_by_era") or []:
        if not isinstance(era, dict) or not era.get("sro_id"):
            continue
        if not wanted or str(era.get("sro_name") or "").strip().lower() == wanted:
            return split_sro_id(str(era["sro_id"]))
    name = str(union.get("sro_name") or search.get("sro_name") or "").strip()
    if name:
        from sro_availability import official_sro_id
        found = official_sro_id(name)
        if found:
            return split_sro_id(found)
    return ""


def official_village_units(
    union: Mapping[str, Any],
    village_ids: Mapping[str, str],
) -> Tuple[List[VillageUnit], List[str]]:
    """Build combined-search units from the Engine A union, official IDs only.

    Website-only spellings (e.g. ``K.Abishekapuram``) that are not in the
    REST ``loadVillage`` map are skipped, not invented.
    """
    surveys: List[SurveyRef] = []
    for pair in union.get("surveys") or []:
        if isinstance(pair, (list, tuple)) and len(pair) >= 1:
            surveys.append(SurveyRef(str(pair[0]).strip(), str(pair[1]).strip() if len(pair) > 1 else ""))
        elif isinstance(pair, str) and pair.strip():
            if "/" in pair:
                no, sub = pair.split("/", 1)
                surveys.append(SurveyRef(no.strip(), sub.strip()))
            else:
                surveys.append(SurveyRef(pair.strip(), ""))
    if not surveys:
        for meta in union.get("survey_meta") or []:
            surveys.append(SurveyRef(str(meta.get("survey") or "").strip(), str(meta.get("subdivision") or "").strip()))
    surveys = [s for s in surveys if s.survey_no]
    if not surveys:
        return [], list(union.get("deed_villages") or [])

    names: List[str] = []
    skipped: List[str] = []
    lower_lookup: Dict[str, str] = {}
    for k in village_ids:
        kl = (k or "").strip().lower()
        if kl and kl not in lower_lookup:
            lower_lookup[kl] = k

    def _consider(name: str) -> None:
        label = (name or "").strip()
        if not label:
            return
        matched_key = None
        if label in village_ids:
            matched_key = label
        elif label.lower() in lower_lookup:
            matched_key = lower_lookup[label.lower()]
        if matched_key is not None:
            if matched_key not in names:
                names.append(matched_key)
        else:
            if label not in skipped:
                skipped.append(label)

    for meta in union.get("village_meta") or []:
        _consider(str(meta.get("portal_option") or meta.get("village") or ""))
    for name in union.get("deed_villages") or []:
        _consider(str(name))

    if not names:
        return [], skipped
    units = expand_union([(n, str(village_ids[n])) for n in names], surveys)
    return units, skipped


def _safe_log(log: Optional[LogFn], message: str) -> None:
    if log:
        log(message)


def _filename_date(text: str) -> str:
    return (text or "").replace("-", "")


def official_pdf_filename(query_id: str, date_start: str, date_end: str) -> str:
    qid = re.sub(r"[^A-Za-z0-9_.-]+", "_", query_id or "union")
    return "ec_rest_%s_%s_to_%s.pdf" % (qid, _filename_date(date_start), _filename_date(date_end))


def _save_rejected_pdf(
    downloads_dir: str,
    query_id: str,
    date_start: str,
    date_end: str,
    reason: str,
    pdf_bytes: bytes,
) -> Optional[str]:
    if not downloads_dir or not pdf_bytes:
        return None
    try:
        rej_dir = os.path.join(downloads_dir, "rejected_rest")
        os.makedirs(rej_dir, exist_ok=True)
        qid = re.sub(r"[^A-Za-z0-9_.-]+", "_", query_id or "union")
        tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", reason or "rejected")
        fname = "rejected_%s_%s_to_%s_%s.pdf" % (qid, _filename_date(date_start), _filename_date(date_end), tag)
        path = os.path.join(rej_dir, fname)
        with open(path, "wb") as f:
            f.write(pdf_bytes)
        return path
    except Exception:
        return None


def _save_official_pdf(downloads_dir: str, query_id: str, date_start: str, date_end: str, pdf_bytes: bytes) -> str:
    os.makedirs(downloads_dir, exist_ok=True)
    path = os.path.join(downloads_dir, official_pdf_filename(query_id, date_start, date_end))
    with open(path, "wb") as fh:
        fh.write(pdf_bytes)
    return path


def _maybe_fullwidth(official_path: str, log: Optional[LogFn] = None) -> Optional[str]:
    try:
        result = write_fullwidth_copy(official_path)
    except Exception as exc:
        _safe_log(log, "      [!] fullwidth expand skipped: %s" % exc)
        return None
    dest = result.get("dest_path")
    if dest and result.get("expanded"):
        _safe_log(
            log,
            "      [+] wrote fullwidth copy (content x=%.1f, box %.1f -> %.1f); official PDF left untouched"
            % (result.get("content_max_x") or 0.0, result.get("original_width") or 0.0, result.get("new_width") or 0.0),
        )
        return str(dest)
    return None


_LAST_SEARCH_CALL = {"t": 0.0}


def _search_cooldown(log: Optional[LogFn]) -> None:
    """Pause so two EC searches are never fired back to back."""
    base = rest_cooldown_s()
    jitter = rest_cooldown_jitter_s()
    if base <= 0 and jitter <= 0:
        return
    wait = base + (random.uniform(0.0, jitter) if jitter > 0 else 0.0)
    elapsed = time.time() - _LAST_SEARCH_CALL["t"]
    remaining = wait - elapsed
    if remaining > 0:
        _safe_log(log, "      [wait] %.1f s pause before the next portal search" % remaining)
        time.sleep(remaining)


def _window_days(start: str, end: str) -> int:
    return (parse_rest_date(end) - parse_rest_date(start)).days + 1


class RestDailyLimit(Exception):
    """Official 1015 — stop this install for the IST day. Do not fallback."""


class RestFallback(Exception):
    """REST did not complete; the website+captcha path may run."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__("%s: %s" % (reason, message))
        self.reason = reason
        self.message = message


def run_rest_union_queries(
    union_queries: Sequence[Mapping[str, Any]],
    *,
    downloads_dir: str,
    client: RestEcClient,
    village_ids: Mapping[str, str],
    harvested_envelope: Optional[Mapping[str, Any]] = None,
    log: Optional[LogFn] = None,
    today: Optional[date] = None,
    ledger: Optional[Any] = None,
    count_source: Optional[Callable[[Mapping[str, Any]], Callable[[str, str], CountResult]]] = None,
) -> Dict[str, Any]:
    """Fetch official ECs for every union query. Never MailEC. Never log deviceUUID."""
    summary: Dict[str, Any] = {
        "enabled": True,
        "status": STATUS_OK,
        "reason": "",
        "pdf_paths": [],
        "fullwidth_paths": [],
        "covered_sros": [],
        "queries": [],
        "skipped_villages": [],
    }
    error_streak = 0
    pdf_seen = False

    try:
        for union in union_queries:
            rec = _run_one_union(
                union,
                downloads_dir=downloads_dir,
                client=client,
                village_ids=village_ids,
                envelope=harvested_envelope,
                log=log,
                today=today,
                ledger=ledger,
                count_source=count_source,
                error_streak_holder={"n": error_streak},
            )
            error_streak = rec.pop("_error_streak", error_streak)
            if rec.get("pdf_seen"):
                pdf_seen = True
            summary["queries"].append({k: v for k, v in rec.items() if k != "pdf_seen"})
            for path in rec.get("pdf_paths") or []:
                summary["pdf_paths"].append(path)
            for path in rec.get("fullwidth_paths") or []:
                summary["fullwidth_paths"].append(path)
            skipped = rec.get("skipped_villages") or []
            for name in skipped:
                if name not in summary["skipped_villages"]:
                    summary["skipped_villages"].append(name)
            if rec.get("status") == STATUS_OK and rec.get("sro_name"):
                summary["covered_sros"].append(rec["sro_name"])
            elif rec.get("status") == STATUS_FAILED:
                summary["status"] = STATUS_FAILED
                summary["reason"] = rec.get("reason") or REASON_SPLIT
                return summary
        if summary["pdf_paths"]:
            summary["status"] = STATUS_OK if all(
                q.get("status") == STATUS_OK for q in summary["queries"]
            ) else STATUS_PARTIAL
        elif not summary["queries"]:
            summary["status"] = STATUS_FAILED
            summary["reason"] = REASON_NO_UNITS
        return summary
    except RestFallback as exc:
        _safe_log(log, "[!] REST will fall back to website+captcha (%s): %s" % (exc.reason, exc.message))
        summary["status"] = STATUS_FALLBACK
        summary["reason"] = exc.reason
        if pdf_seen and summary["pdf_paths"]:
            # We already have some official PDFs; still report fallback so the
            # caller can decide, but keep the paths.
            summary["status"] = STATUS_PARTIAL
        return summary
    except (RestDailyLimit, WebsiteDailyLimit) as exc:
        _safe_log(log, "[!] REST daily search limit (1015). Not falling back to the website path.")
        summary["status"] = STATUS_FAILED
        summary["reason"] = REASON_DAILY_LIMIT
        summary["message"] = str(exc)
        return summary
    except RestSplitError as exc:
        _safe_log(log, "[!] REST date-split failed (%s): %s" % (exc.code, exc))
        summary["status"] = STATUS_FAILED
        summary["reason"] = exc.code or REASON_SPLIT
        return summary


def _load_village_ids(client: RestEcClient, sro_id: str, log: Optional[LogFn]) -> Dict[str, str]:
    """Official village list for one office. One REST call, no captcha."""
    _safe_log(log, "      [*] REST loadVillage for office %s, before the encumbrance search" % sro_id)
    resp = client.load_village({"sroId": split_sro_id(sro_id), "langId": 1})
    if resp.kind == KIND_DAILY_LIMIT:
        raise RestDailyLimit("official REST daily search limit during loadVillage")
    if resp.kind != KIND_DOC_LIST:
        raise RestFallback(REASON_UNREACHABLE, resp.message or "loadVillage did not return the village list")
    ids: Dict[str, str] = {}
    for item in resp.doc_list or ():
        text = str(item.get("optionText") or item.get("villageName") or "").strip()
        value = str(item.get("optionValue") or item.get("surVillageId") or "").strip()
        if text and value and text not in ids:
            ids[text] = value
    _safe_log(log, "      [+] REST loadVillage returned %s village(s)" % len(ids))
    return ids


def _run_one_union(
    union: Mapping[str, Any],
    *,
    downloads_dir: str,
    client: RestEcClient,
    village_ids: Mapping[str, str],
    envelope: Optional[Mapping[str, Any]],
    log: Optional[LogFn],
    today: Optional[date],
    error_streak_holder: Dict[str, int],
    ledger: Optional[Any] = None,
    count_source: Optional[Callable[[Mapping[str, Any]], Callable[[str, str], CountResult]]] = None,
) -> Dict[str, Any]:
    qid = str(union.get("query_id") or union.get("sro_name") or "union")
    sro_name = str(union.get("sro_name") or "")
    sro_id = sro_id_from_plan(union, envelope)
    if not sro_id:
        raise RestFallback(REASON_REPEATED_ERROR, "union query %s has no sro_id" % qid)
    if not (union.get("sro_id") or union.get("sroId")):
        _safe_log(log, "      [i] %s: office number %s for '%s' (the search plan had the name only)"
                  % (qid, sro_id, sro_name))

    ids = dict(village_ids or {})
    units, skipped = official_village_units(union, ids)
    if not units:
        loaded = _load_village_ids(client, sro_id, log)
        ids.update(loaded)
        units, skipped = official_village_units(union, ids)
    rec: Dict[str, Any] = {
        "query_id": qid,
        "sro_name": sro_name,
        "sro_id": sro_id,
        "skipped_villages": skipped,
        "status": STATUS_OK,
        "reason": "",
        "windows": [],
        "pdf_paths": [],
        "fullwidth_paths": [],
        "pdf_seen": False,
    }
    if skipped:
        _safe_log(log, "      [i] %s: skipped village spellings not in REST loadVillage: %s" % (qid, ", ".join(skipped)))
    if not units:
        raise RestFallback(
            REASON_NO_UNITS,
            "%s: no official REST village matched %s; not inventing a village"
            % (qid, ", ".join(skipped) or "(none)"),
        )

    from ec_date_splitter import ECDateSplitter
    try:
        date_start, date_end, date_note = ECDateSplitter.clamp_search_period(
            str(union.get("date_start") or ec_system_start_date()),
            str(union.get("date_end") or format_rest_date(yesterday_ist(today))),
            today=today,
        )
    except ValueError as exc:
        rec["status"] = STATUS_FAILED
        rec["reason"] = "DATE_OUT_OF_RANGE"
        _safe_log(log, "      [!] %s: %s. No portal call was made." % (qid, exc))
        return rec
    if date_note:
        _safe_log(log, "      [i] %s: date check before the portal call — %s. Searching %s to %s."
                  % (qid, date_note, date_start, date_end))
    beans = iter_beans(units)
    limit_n = rest_max_download_records() + 1
    hits_left = ""
    if ledger is not None:
        try:
            hits_left = ", %s portal hit(s) left today" % ledger.remaining()
        except Exception:
            hits_left = ""
    _safe_log(
        log,
        "      [TIER 0 | checks passed] %s: office %s, %s village(s), %s survey bean(s); dates %s to %s "
        "(end is yesterday or earlier); record limit is under %s%s. MailEC is never used."
        % (qid, sro_id, len(units), len(beans), date_start, date_end, limit_n, hits_left),
    )

    cache: Dict[Tuple[str, str], ClassifiedRestResponse] = {}
    header_check: Dict[Tuple[str, str], str] = {}
    data_avail_map: Dict[Tuple[str, str], Optional[Dict[str, str]]] = {}
    pdf_seen = {"n": 0}
    empty_child = {"n": 0}
    hits = {"n": 0}

    def _fetch(start: str, end: str) -> ClassifiedRestResponse:
        key = (start, end)
        if key in cache:
            return cache[key]
        if ledger is not None:
            if not ledger.can_afford(1):
                raise RestSplitError(
                    "BUDGET_EXHAUSTED",
                    "no portal hits left in today's budget; stopping before the search for %s to %s" % (start, end),
                    date_start=start,
                    date_end=end,
                )
        body = survey_wise_body(
            sro_id=sro_id,
            reg_sro_name=sro_name,
            beans=beans,
            date_start=start,
            date_end=end,
        )
        _search_cooldown(log)
        try:
            resp = client.survey_wise(body)
        finally:
            _LAST_SEARCH_CALL["t"] = time.time()
        hits["n"] += 1
        if ledger is not None:
            ledger.record("search", 1)
        cache[key] = resp
        return resp

    def count_fn(start: str, end: str) -> CountResult:
        resp = _fetch(start, end)
        if resp.kind == KIND_PDF:
            error_streak_holder["n"] = 0
            pdf_seen["n"] += 1
            try:
                text = extract_pdf_text(resp.pdf_bytes or b"")
                count = parse_entry_count_from_text(text)
            except FooterCountError as exc:
                _save_rejected_pdf(downloads_dir, qid, start, end, "FOOTER_COUNT", resp.pdf_bytes or b"")
                raise RestSplitError("FOOTER_COUNT", str(exc), date_start=start, date_end=end)
            data_avail = parse_data_availability_from_text(text)
            if data_avail:
                data_avail_map[(start, end)] = {"start": data_avail[0], "end": data_avail[1]}
            period = parse_search_period_from_text(text)
            if period is None:
                header_check[(start, end)] = "header period not readable"
                _safe_log(log, "      [!] %s to %s: the PDF header period could not be read; kept on the footer count only" % (start, end))
            else:
                try:
                    same = (
                        parse_rest_date(period[0]) == parse_rest_date(start)
                        and parse_rest_date(period[1]) == parse_rest_date(end)
                    )
                except ValueError:
                    same = False
                if not same:
                    rej_path = _save_rejected_pdf(downloads_dir, qid, start, end, "WINDOW_MISMATCH", resp.pdf_bytes or b"")
                    rej_note = (" (saved to %s)" % os.path.basename(rej_path)) if rej_path else ""
                    raise RestSplitError(
                        "WINDOW_MISMATCH",
                        "asked for %s to %s but the certificate header says %s to %s; reply not used%s"
                        % (start, end, period[0], period[1], rej_note),
                        date_start=start,
                        date_end=end,
                    )
                header_check[(start, end)] = "header period matches"
                if data_avail:
                    try:
                        if parse_rest_date(data_avail[1]) < parse_rest_date(end):
                            _safe_log(
                                log,
                                "      [i] %s to %s: portal village data availability ends %s; certificate Search Period matches requested range."
                                % (start, end, data_avail[1]),
                            )
                    except ValueError:
                        pass
            if int(count) > rest_max_download_records():
                _safe_log(
                    log,
                    "      [i] %s to %s has %s records, over the %s limit. Dates will be shortened. This reply is not used."
                    % (start, end, count, rest_max_download_records() + 1),
                )
            else:
                _safe_log(
                    log,
                    "      [TIER 3 | accepted] %s to %s is under the record limit (%s entries, %s). This same reply is the download."
                    % (start, end, count, header_check.get((start, end), "")),
                )
            return CountResult.of(count)
        if resp.kind == KIND_NIL:
            error_streak_holder["n"] = 0
            return CountResult.nil()
        if resp.kind in (KIND_EMPTY_200, KIND_OVERFLOW):
            error_streak_holder["n"] = 0
            if resp.kind == KIND_EMPTY_200 and pdf_seen["n"] == 0 and _window_days(start, end) <= 366:
                empty_child["n"] += 1
                if empty_child["n"] >= 2:
                    raise RestFallback(
                        REASON_EMPTY_200_UNPROVEN,
                        "windows of a year or less also returned empty HTTP 200 before any PDF; not burning the daily budget",
                    )
            _safe_log(
                log,
                "      [i] %s to %s is over the record limit. Dates will be shortened. This reply is not used."
                % (start, end),
            )
            return CountResult.overflow()
        if resp.kind == KIND_DAILY_LIMIT:
            raise RestDailyLimit("official REST daily search limit")
        if resp.kind == KIND_UNREACHABLE:
            error_streak_holder["n"] += 1
            raise RestFallback(REASON_UNREACHABLE, resp.message or "REST unreachable")
        error_streak_holder["n"] += 1
        if error_streak_holder["n"] >= 2:
            raise RestFallback(REASON_REPEATED_ERROR, resp.message or "repeated REST errors")
        raise RestFallback(REASON_REPEATED_ERROR, resp.message or "unexpected REST response")

    def on_split(parent_start: str, parent_end: str, left: Tuple[str, str], right: Tuple[str, str], depth: int) -> None:
        _safe_log(
            log,
            "      [TIER 2 | split] %s to %s was not usable. Checking two halves: %s to %s, then %s to %s."
            % (parent_start, parent_end, left[0], left[1], right[0], right[1]),
        )

    site_probe = None
    if count_source is not None:
        _pe_set_captcha(
            "To check how many records exist for your survey numbers, please type the security code shown.",
            "Record count check",
        )
        count_union = dict(union)
        count_union["official_villages"] = [(u.sur_village_id, u.village_name) for u in units]
        if units and units[0].surveys:
            count_union["surveys"] = [(s.survey_no, s.survey_subdiv) for s in units[0].surveys]
        try:
            site_probe = count_source(count_union)
        except CountSourceUnavailable as exc:
            _safe_log(log, "      [!] The website record count is not available (%s). Counting over REST instead." % exc.reason)
        except WebsiteDailyLimit as exc:
            raise RestDailyLimit(str(exc))

    site_counts: Dict[Tuple[str, str], int] = {}
    site_windows = None
    if site_probe is not None:
        rec["count_source"] = "website"
        consistency = CountConsistency()

        def site_on_split(parent_start, parent_end, left, right, depth) -> None:
            consistency.split((parent_start, parent_end), tuple(left), tuple(right))
            on_split(parent_start, parent_end, left, right, depth)

        def site_count_fn(start: str, end: str) -> CountResult:
            _search_cooldown(log)
            try:
                result = site_probe(start, end)
            except WebsiteDailyLimit as exc:
                raise RestDailyLimit(str(exc))
            finally:
                _LAST_SEARCH_CALL["t"] = time.time()
            if result.kind == KIND_COUNT_RESULT:
                consistency.observe((start, end), int(result.count or 0))
                site_counts[(start, end)] = int(result.count or 0)
                if int(result.count or 0) > rest_max_download_records():
                    _safe_log(log, "      [i] %s to %s: the website shows %s records, over the %s limit. Dates will be shortened."
                              % (start, end, result.count, limit_n))
                else:
                    _safe_log(log, "      [TIER 3 | website count ok] %s to %s shows %s records, under the %s limit. Nothing was printed."
                              % (start, end, result.count, limit_n))
            elif result.kind == KIND_OVERFLOW_NO_COUNT:
                _safe_log(log, "      [i] %s to %s: the website did not give a number; Dates will be shortened." % (start, end))
            else:
                consistency.observe((start, end), 0)
                _safe_log(log, "      [TIER 3 | website count ok] %s to %s shows no records (verified nil). No REST call is needed."
                          % (start, end))
            return result

        _safe_log(log, "      [TIER 1 | full period] Reading the website record count for %s to %s first (no printing, no REST)."
                  % (date_start, date_end))
        try:
            site_windows = plan_verified_windows(site_count_fn, date_start, date_end, on_split=site_on_split)
            consistency.verify()
        except CountSourceUnavailable as exc:
            site_windows = None
            rec["count_source"] = "rest"
            _safe_log(log, "      [!] The website count stopped working or did not add up (%s). "
                           "Website counts are not used for this case; counting over REST instead." % exc.reason)
            site_counts.clear()
    else:
        rec["count_source"] = "rest"
    _pe_clear_captcha()

    if site_windows is None:
        _safe_log(log, "      [TIER 1 | full period] Checking %s to %s first over REST." % (date_start, date_end))
        _pe_step(4, "Collecting your records")
        windows = plan_verified_windows(count_fn, date_start, date_end, on_split=on_split, latest_first=True)
        _pe_periods(windows, "done")
    else:
        _safe_log(
            log,
            "      [TIER 3 | plan] The website counts give %s window(s), each under the limit. Each one now gets one REST download, "
            "checked against the PDF footer count and header dates." % len(site_windows),
        )
        windows = []
        ordered = sorted(site_windows, key=lambda w: parse_rest_date(w.date_start), reverse=True)
        _pe_periods(ordered, "waiting")
        _pe_step(4, "Collecting your records, latest period first")
        for planned in ordered:
            if planned.status == "nil" or int(planned.count or 0) == 0:
                windows.append(planned)
                _pe_period_status(planned, "none")
                continue
            _pe_period_status(planned, "fetching")
            try:
                parts = plan_verified_windows(
                    count_fn, planned.date_start, planned.date_end, on_split=on_split, latest_first=True
                )
            except Exception:
                _pe_period_status(planned, "failed")
                raise
            windows.extend(parts)
            _pe_period_status(planned, "done", sum(int(p.count or 0) for p in parts))
    rec["pdf_seen"] = pdf_seen["n"] > 0
    if not coverage_has_no_gaps(windows, date_start, date_end):
        raise RestSplitError("COVERAGE_GAP", "accepted windows do not cover %s to %s" % (date_start, date_end))
    total_entries = sum(int(w.count or 0) for w in windows)
    _safe_log(
        log,
        "      [TIER 4 | verified] %s window(s) cover %s to %s with no gap or overlap; every kept window is under %s records; "
        "%s entries in total; %s portal search(es) used."
        % (len(windows), date_start, date_end, limit_n, total_entries, hits["n"]),
    )
    rec["total_entries"] = total_entries
    rec["portal_hits"] = hits["n"]

    for window in windows:
        item = {
            "date_start": window.date_start,
            "date_end": window.date_end,
            "count": window.count,
            "status": window.status,
            "pdf_saved": None,
            "fullwidth_pdf": None,
            "verification": header_check.get((window.date_start, window.date_end), ""),
            "data_availability": data_avail_map.get((window.date_start, window.date_end)),
            "website_count": site_counts.get((window.date_start, window.date_end)),
        }
        if window.status == "nil" or int(window.count or 0) == 0:
            rec["windows"].append(item)
            continue
        resp = cache.get((window.date_start, window.date_end))
        if resp is None or resp.kind != KIND_PDF or not resp.pdf_bytes:
            # Should not happen: plan_windows already counted this window as ok.
            resp = _fetch(window.date_start, window.date_end)
        if resp.kind != KIND_PDF or not resp.pdf_bytes:
            raise RestSplitError(
                "MISSING_PDF",
                "window %s to %s was planned as a download but no PDF was returned" % (window.date_start, window.date_end),
            )
        official = _save_official_pdf(downloads_dir, qid, window.date_start, window.date_end, resp.pdf_bytes)
        item["pdf_saved"] = official
        rec["pdf_paths"].append(official)
        _safe_log(log, "      [+] official REST EC saved (%s entries): %s" % (window.count, os.path.basename(official)))
        fullwidth = _maybe_fullwidth(official, log)
        if fullwidth:
            item["fullwidth_pdf"] = fullwidth
            rec["fullwidth_paths"].append(fullwidth)
        rec["windows"].append(item)
    return rec


def rest_stage_allowed(*, simulate_live_portal: bool, rest_client: Optional[Any], in_pytest: Optional[bool] = None) -> bool:
    """Live REST is not constructed under pytest or simulate unless a client is injected."""
    if rest_client is not None:
        return True
    if simulate_live_portal:
        return False
    if in_pytest is None:
        in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    if in_pytest:
        return False
    return True

