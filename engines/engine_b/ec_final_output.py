"""Write <run_dir>/FINAL_OUTPUT/ — the small set of files the user actually needs.

Offline only: reads existing run artefacts (query plan, certified EC PDFs, Engine A
deed copies, the unified ledger). Never talks to the portal. Safe to call at the
end of Engine B, on --resume_run, or standalone with --final-output-only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

_ENGINES_B = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_ENGINES_B)
_ROOT = os.path.dirname(_ENGINES)
for p in (_ENGINES_B, _ENGINES, _ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import ec_count_first as _cf  # noqa: E402
from ec_count_first import (  # noqa: E402
    PLAN_FILENAME,
    CERTIFIED,
    NIL_VERIFIED,
    BUDGET_EXHAUSTED,
    INCOMPLETE_COUNT_MISMATCH,
    FAILED,
    OVERFLOW_AT_MIN_SPAN,
)

PORTAL_DAILY_LIMIT = getattr(_cf, "PORTAL_DAILY_LIMIT", "PORTAL_DAILY_LIMIT")
PORTAL_ERROR = getattr(_cf, "PORTAL_ERROR", "PORTAL_ERROR")
PENDING = "PENDING"
MATCHED = "MATCHED"
MISMATCH = "MISMATCH"

FINAL_DIRNAME = "FINAL_OUTPUT"
LEDGER_JSON_NAME = "Final_EC_Ledger.json"
RECON_JSON_NAME = "EC_Coverage_Reconciliation.json"
RECON_TXT_NAME = "EC_Coverage_Reconciliation.txt"
README_NAME = "README.txt"
WINDOW_RE = re.compile(r"(\d{1,2}-[A-Za-z]{3}-\d{4})_to_(\d{1,2}-[A-Za-z]{3}-\d{4})")
ROOT_DEED_RE = re.compile(r"(?:01_Root_Doc|01_Target_Deed_Doc|Target_Deed).*?(\d+)_(\d+)", re.I)
PR_DEED_RE = re.compile(r"(?:02_PR_Doc|02_Parent_Deed_Doc|PR_Deed|Parent_Deed).*?(\d+)_(\d+)", re.I)
DOC_YEAR_RE = re.compile(r"(?:^|[_-])(\d{1,7})_(\d{4})(?:\b|_)")


def _ws(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _load_json(path: str) -> Optional[Dict[str, Any]]:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _parse_date(raw: str) -> Optional[datetime]:
    raw = _ws(raw)
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _fmt(dt: Optional[datetime], fallback: str = "") -> str:
    return dt.strftime("%d-%b-%Y") if dt else fallback


def _window_from_name(name: str) -> Optional[Tuple[str, str]]:
    m = WINDOW_RE.search(name or "")
    return (m.group(1), m.group(2)) if m else None


def _normalize_status(raw: str, portal_count: Any, pdf_count: Any, json_count: Any) -> str:
    st = _ws(raw) or PENDING
    if st == NIL_VERIFIED:
        return NIL_VERIFIED
    if st == BUDGET_EXHAUSTED:
        return BUDGET_EXHAUSTED
    if st in (PENDING, "", "INCOMPLETE") and portal_count is None and not pdf_count:
        return PENDING
    if st == CERTIFIED:
        counts = [c for c in (portal_count, pdf_count, json_count) if isinstance(c, int)]
        if len(counts) >= 2 and len(set(counts)) == 1:
            return MATCHED
        if len(counts) >= 2 and len(set(counts)) > 1:
            return MISMATCH
        return MATCHED if not counts or (isinstance(portal_count, int) and portal_count == (pdf_count or portal_count)) else MISMATCH
    if st in (INCOMPLETE_COUNT_MISMATCH, "INCOMPLETE_PDF_COUNT_MISMATCH"):
        return MISMATCH
    if st in (FAILED, PORTAL_ERROR, PORTAL_DAILY_LIMIT, OVERFLOW_AT_MIN_SPAN):
        return st
    return st or PENDING


def _is_deed_copy_name(name: str) -> bool:
    low = (name or "").lower()
    return "deed_document_copy" in low or "not_an_ec" in low


def _authentic_survey_ec(path: str) -> bool:
    if not path or not os.path.isfile(path) or os.path.getsize(path) < 1000:
        return False
    if _is_deed_copy_name(os.path.basename(path)):
        return False
    try:
        from ec_portal_client import ECPortalClient
        with open(path, "rb") as fp:
            insp = ECPortalClient.inspect_ec_pdf(fp.read())
        return bool(insp.get("authentic"))
    except Exception:
        return False


def _list_certified_pdfs(run_dir: str) -> List[str]:
    """Authentic survey EC certificates only — never deed copies or a leftover Master built from them."""
    from ec_run_layout import downloads_dir
    dirs = [
        downloads_dir(run_dir),
        os.path.join(run_dir, "ec_engine_full_trace", "downloaded_ec_pdfs"),
    ]
    out = []
    seen = set()
    for downloads in dirs:
        if not os.path.isdir(downloads):
            continue
        for f in sorted(os.listdir(downloads)):
            low = f.lower()
            if not low.endswith(".pdf"):
                continue
            if f.startswith("Master_"):
                continue
            if low.endswith("_fullwidth.pdf"):
                continue
            if _is_deed_copy_name(f):
                continue
            path = os.path.join(downloads, f)
            key = os.path.basename(path)
            if key in seen:
                continue
            if _authentic_survey_ec(path):
                seen.add(key)
                out.append(path)
    return out


def _merge_pdfs(paths: List[str], dest: str) -> Optional[str]:
    if not paths:
        return None
    from pypdf import PdfWriter, PdfReader
    writer = PdfWriter()
    for pdf_p in paths:
        try:
            reader = PdfReader(pdf_p)
            for page in reader.pages:
                writer.add_page(page)
        except Exception:
            continue
    if not writer.pages:
        return None
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fp:
        writer.write(fp)
    return dest


def _span_from_pdfs(paths: List[str], plan: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    starts, ends = [], []
    for p in paths:
        win = _window_from_name(os.path.basename(p))
        if win:
            a, b = _parse_date(win[0]), _parse_date(win[1])
            if a:
                starts.append(a)
            if b:
                ends.append(b)
    if starts and ends:
        return _fmt(min(starts)), _fmt(max(ends))
    # Fall back to the planned overall window
    _q = (plan or {}).get("queries")
    if isinstance(_q, dict):
        qs = list(_q.values())
    elif isinstance(_q, list):
        qs = list(_q)
    else:
        qs = []
    for q in qs:
        a, b = _parse_date(q.get("date_start")), _parse_date(q.get("date_end"))
        if a:
            starts.append(a)
        if b:
            ends.append(b)
    if starts and ends:
        return _fmt(min(starts)), _fmt(max(ends))
    try:
        from ec_constants import ec_system_start_date as _ec_start, ec_system_end_date as _ec_end
        return _ec_start(), _ec_end()
    except ImportError:
        try:
            from engines.engine_b.ec_constants import (
                ec_system_start_date as _ec_start,
                ec_system_end_date as _ec_end,
            )
            return _ec_start(), _ec_end()
        except ImportError:
            floor = "01-Jan-1990"
    except Exception:
        floor = "01-Jan-1990"
    return floor, (datetime.now() - timedelta(days=1)).strftime("%d-%b-%Y")


def _find_deeds(run_dir: str) -> List[Dict[str, str]]:
    """Target and parent/PR deed PDFs, clearly named. Prefer root 01_Root / 02_PR copies."""
    found: List[Dict[str, str]] = []
    seen_ids = set()

    def _add(path: str, role: str, doc_no: str = "", year: str = "") -> None:
        if not path or not os.path.isfile(path) or os.path.getsize(path) < 100:
            return
        if not doc_no or not year:
            m = DOC_YEAR_RE.search(os.path.basename(path))
            if m:
                doc_no, year = m.group(1), m.group(2)
        key = (role, doc_no, year, os.path.abspath(path))
        id_key = (role, doc_no, year)
        if id_key in seen_ids and doc_no and year:
            return
        seen_ids.add(id_key)
        found.append({"path": path, "role": role, "doc_no": doc_no, "year": year})

    # Run-root published copies first
    if os.path.isdir(run_dir):
        for f in sorted(os.listdir(run_dir)):
            if not f.lower().endswith(".pdf"):
                continue
            path = os.path.join(run_dir, f)
            if ROOT_DEED_RE.search(f) or f.startswith("01_Root_Doc_") or f.startswith("01_Target_Deed"):
                m = ROOT_DEED_RE.search(f) or DOC_YEAR_RE.search(f)
                _add(path, "target", *(m.group(1), m.group(2)) if m else ("", ""))
            elif PR_DEED_RE.search(f) or f.startswith("02_PR_Doc_") or f.startswith("02_Parent_Deed"):
                m = PR_DEED_RE.search(f) or DOC_YEAR_RE.search(f)
                _add(path, "parent", *(m.group(1), m.group(2)) if m else ("", ""))

    deeds_dir = os.path.join(run_dir, "deeds")
    if os.path.isdir(deeds_dir):
        for root, _dirs, files in os.walk(deeds_dir):
            for f in sorted(files):
                if not f.lower().endswith(".pdf"):
                    continue
                path = os.path.join(root, f)
                if f.startswith("01_Target_Deed") or "Target_Deed" in f:
                    m = ROOT_DEED_RE.search(f) or DOC_YEAR_RE.search(f)
                    _add(path, "target", *(m.group(1), m.group(2)) if m else ("", ""))
                elif f.startswith("02_Parent_Deed") or "Parent_Deed" in f or f.startswith("02_PR"):
                    m = PR_DEED_RE.search(f) or DOC_YEAR_RE.search(f)
                    _add(path, "parent", *(m.group(1), m.group(2)) if m else ("", ""))
                elif f == "official_encumbrance_certificate.pdf" or f.startswith("Deed_"):
                    folder = os.path.basename(root)
                    low = folder.lower()
                    if "not_an_ec" in low or "deed_document_copy" in low:
                        continue
                    m = DOC_YEAR_RE.search(folder) or re.search(r"(\d{1,7})[_/-](\d{4})", folder)
                    doc_no, year = (m.group(1), m.group(2)) if m else ("", "")
                    if "01_Root" in folder or "01_Target" in folder or "Target_Deed" in folder:
                        role = "target"
                    elif "02_PR" in folder or "02_Parent" in folder or "Parent_Deed" in folder or "PR_Doc" in folder:
                        role = "parent"
                    else:
                        # Do not invent a parent from a second copy of the target deed.
                        if any(d["role"] == "target" for d in found):
                            continue
                        role = "target"
                    _add(path, role, doc_no, year)

    return found


def _deed_dest_name(info: Dict[str, str]) -> str:
    doc, yr = info.get("doc_no") or "unknown", info.get("year") or "unknown"
    if info.get("role") == "target":
        return f"Target_Deed_{doc}_{yr}.pdf"
    return f"Parent_Deed_{doc}_{yr}.pdf"


def _count_pdf_serials(path: str) -> Optional[int]:
    try:
        from ec_count_first import count_pdf_records
        rec = count_pdf_records(path)
    except Exception:
        return None
    if isinstance(rec, dict):
        return rec.get("rows") if rec.get("rows") is not None else rec.get("unique")
    return rec if isinstance(rec, int) else None


_DEFAULT_COUNT_PDF_SERIALS = _count_pdf_serials


def _count_pdf_entries(path: str) -> Optional[int]:
    """REST PDF entry count matching the certificate's ``Number of Entries`` footer."""
    if _count_pdf_serials is not _DEFAULT_COUNT_PDF_SERIALS:
        return _count_pdf_serials(path)
    try:
        from ec_count_first import count_pdf_records
        rec = count_pdf_records(path)
    except Exception:
        return None
    if isinstance(rec, dict):
        for key in ("entries", "unique", "rows"):
            if rec.get(key) is not None:
                return rec.get(key)
    return rec if isinstance(rec, int) else None


def _ledger_uses_merged_master_only(txns: List[Dict[str, Any]]) -> bool:
    """True when ledger rows only name merged Master_*.pdf files (no individual window filenames)."""
    seen_non_master = False
    seen_master = False
    for t in txns:
        sources = [os.path.basename(s) for s in (t.get("source_pdfs") or []) if s]
        if t.get("_source_pdf"):
            sources.append(os.path.basename(t["_source_pdf"]))
        for s in sources:
            if s.startswith("Master_"):
                seen_master = True
            else:
                seen_non_master = True
    return seen_master and not seen_non_master


def _json_count_for_window(ledger: Dict[str, Any], pdf_saved: str, date_start: str, date_end: str) -> int:
    """Ledger entries attributable to this window (by source PDF name, else by date)."""
    txns = ledger.get("transactions") or []
    base = os.path.basename(pdf_saved or "")
    if base:
        n = 0
        for t in txns:
            sources = [os.path.basename(s) for s in (t.get("source_pdfs") or []) if s]
            if t.get("_source_pdf"):
                sources.append(os.path.basename(t["_source_pdf"]))
            if base in sources:
                n += 1
        if n:
            return n
        if not _ledger_uses_merged_master_only(txns):
            return 0
    start, end = _parse_date(date_start), _parse_date(date_end)
    if not (start and end):
        return 0
    n = 0
    for t in txns:
        dates = (t.get("registration_particulars") or {}).get("dates") or {}
        raw = dates.get("registration_date") or dates.get("execution_date") or ""
        dt = _parse_date(raw)
        if dt and start <= dt <= end:
            n += 1
    return n


def _load_merged_plan(run_dir: str) -> Dict[str, Any]:
    """Load ec_query_plan.json and merge REST/matrix metadata from 01_ec_search_matrix_plan.json."""
    from ec_run_layout import trace_dir as _trace_dir
    plan = _load_json(os.path.join(run_dir, PLAN_FILENAME)) or {}
    candidates = [
        os.path.join(_trace_dir(run_dir), "01_ec_search_matrix_plan.json"),
        os.path.join(run_dir, "ec_engine_full_trace", "01_ec_search_matrix_plan.json"),
        os.path.join(run_dir, "trace", "01_ec_search_matrix_plan.json"),
    ]
    for path in candidates:
        matrix = _load_json(path)
        if not matrix:
            continue
        for k in ("rest_ec", "harvested_envelope", "as_on_date", "ec_route", "union_queries",
                  "search_jobs", "window_outcomes", "timeline"):
            if k not in plan and k in matrix:
                plan[k] = matrix[k]
        break
    return plan


def _collect_windows(plan: Optional[Dict[str, Any]], ledger: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    queries = []
    if plan and isinstance(plan.get("queries"), dict):
        queries = list(plan["queries"].values())
    elif plan and isinstance(plan.get("queries"), list):
        queries = plan["queries"]

    rest_ec = (plan or {}).get("rest_ec") if isinstance((plan or {}).get("rest_ec"), dict) else None
    rest_queries = list((rest_ec or {}).get("queries") or [])
    rest_status = str((rest_ec or {}).get("status") or "").upper()
    use_rest = bool(rest_queries) and (not queries or rest_status in ("OK", "PARTIAL"))

    if use_rest:
        for q in rest_queries:
            qid = q.get("query_id") or ""
            sro = q.get("sro_name") or q.get("sro") or ""
            skipped_v = list(q.get("skipped_villages") or [])
            windows = q.get("windows") or []
            if not windows:
                q_st = str(q.get("status") or PENDING).upper()
                norm_st = FAILED if q_st == "FAILED" else (PORTAL_DAILY_LIMIT if q_st == "DAILY_LIMIT" else PENDING)
                rows.append({
                    "query_id": qid,
                    "route": "rest",
                    "date_start": q.get("date_start") or "",
                    "date_end": q.get("date_end") or "",
                    "sro": sro,
                    "sro_id": q.get("sro_id") or "",
                    "villages": list(q.get("villages") or []),
                    "skipped_villages": skipped_v,
                    "surveys": list(q.get("surveys") or []),
                    "portal_countNoRecords": None,
                    "pdf_serial_count": 0,
                    "json_entry_count": 0,
                    "status": norm_st,
                    "raw_status": q.get("status") or PENDING,
                    "reason": q.get("reason") or "REST query produced no windows.",
                    "pdf_saved": "",
                    "fullwidth_pdf": "",
                })
                continue
            for w in windows:
                pdf_saved = w.get("pdf_saved") or ""
                fw_pdf = w.get("fullwidth_pdf") or ""
                raw_w = str(w.get("status") or PENDING)
                low_w = raw_w.strip().lower()
                portal = w.get("count")
                if portal is None:
                    portal = w.get("portal_record_count")
                if low_w == "nil":
                    mapped_raw = NIL_VERIFIED
                    pdf_count: Optional[int] = 0
                elif low_w in ("ok", "certified"):
                    mapped_raw = CERTIFIED
                    pdf_count = w.get("pdf_record_count")
                    if pdf_count is None and pdf_saved and os.path.isfile(pdf_saved):
                        pdf_count = _count_pdf_entries(pdf_saved)
                else:
                    mapped_raw = raw_w
                    pdf_count = w.get("pdf_record_count")
                    if pdf_count is None and pdf_saved and os.path.isfile(pdf_saved):
                        pdf_count = _count_pdf_entries(pdf_saved)
                json_count = _json_count_for_window(ledger, pdf_saved, w.get("date_start") or "", w.get("date_end") or "")
                rows.append({
                    "query_id": qid,
                    "route": "rest",
                    "date_start": w.get("date_start") or "",
                    "date_end": w.get("date_end") or "",
                    "sro": sro,
                    "sro_id": q.get("sro_id") or "",
                    "villages": list(w.get("villages") or q.get("villages") or []),
                    "skipped_villages": skipped_v,
                    "surveys": list(w.get("surveys") or q.get("surveys") or []),
                    "portal_countNoRecords": portal,
                    "pdf_serial_count": pdf_count if pdf_count is not None else (0 if not pdf_saved else None),
                    "json_entry_count": json_count,
                    "status": _normalize_status(mapped_raw, portal, pdf_count, json_count),
                    "raw_status": raw_w,
                    "reason": w.get("reason") or q.get("reason") or "",
                    "pdf_saved": os.path.basename(pdf_saved) if pdf_saved else "",
                    "fullwidth_pdf": os.path.basename(fw_pdf) if fw_pdf else "",
                })
        return rows

    for q in queries:
        windows = q.get("windows") or []
        # A query with no windows yet is still PENDING coverage.
        if not windows:
            rows.append({
                "query_id": q.get("query_id") or q.get("signature") or "",
                "date_start": q.get("date_start") or "",
                "date_end": q.get("date_end") or "",
                "sro": q.get("sro_name") or q.get("sro") or "",
                "villages": list(q.get("villages") or []),
                "surveys": list(q.get("surveys") or []),
                "portal_countNoRecords": None,
                "pdf_serial_count": 0,
                "json_entry_count": 0,
                "status": PENDING,
                "raw_status": q.get("status") or PENDING,
                "reason": q.get("rationale") or "Query has not been searched yet.",
                "pdf_saved": "",
            })
            continue
        for w in windows:
            pdf_saved = w.get("pdf_saved") or ""
            portal = w.get("search_count")
            if portal is None:
                portal = w.get("portal_record_count")
            pdf_count = w.get("pdf_record_count")
            if pdf_count is None and pdf_saved and os.path.isfile(pdf_saved):
                pdf_count = _count_pdf_serials(pdf_saved)
            json_count = _json_count_for_window(ledger, pdf_saved, w.get("date_start") or "", w.get("date_end") or "")
            raw = w.get("status") or w.get("outcome") or PENDING
            rows.append({
                "query_id": q.get("query_id") or q.get("signature") or "",
                "date_start": w.get("date_start") or "",
                "date_end": w.get("date_end") or "",
                "sro": q.get("sro_name") or q.get("sro") or "",
                "villages": list(w.get("villages") or q.get("villages") or []),
                "surveys": list(w.get("surveys") or q.get("surveys") or []),
                "portal_countNoRecords": portal,
                "pdf_serial_count": pdf_count if pdf_count is not None else (0 if not pdf_saved else None),
                "json_entry_count": json_count,
                "status": _normalize_status(raw, portal, pdf_count, json_count),
                "raw_status": raw,
                "reason": w.get("reason") or "",
                "pdf_saved": os.path.basename(pdf_saved) if pdf_saved else "",
            })
    return rows


def _coverage_complete(windows: List[Dict[str, Any]]) -> bool:
    if not windows:
        return False
    ok = {MATCHED, NIL_VERIFIED}
    return all(w.get("status") in ok for w in windows)


def _what_remains(windows: List[Dict[str, Any]]) -> List[str]:
    remains = []
    for w in windows:
        st = w.get("status")
        if st in (MATCHED, NIL_VERIFIED):
            continue
        span = f"{w.get('date_start') or '?'} to {w.get('date_end') or '?'}"
        qid = w.get("query_id") or ""
        label = f"{qid} {span}".strip()
        if st == BUDGET_EXHAUSTED:
            remains.append(f"{label}: search budget exhausted — not yet searched or certified.")
        elif st == PENDING:
            remains.append(f"{label}: still PENDING — no count or certificate yet.")
        elif st == MISMATCH:
            remains.append(
                f"{label}: count mismatch (portal={w.get('portal_countNoRecords')}, "
                f"PDF={w.get('pdf_serial_count')}, JSON={w.get('json_entry_count')})."
            )
        else:
            remains.append(f"{label}: {st}" + (f" ({w.get('reason')})" if w.get("reason") else "."))
    return remains


def _run_label(run_dir: str, portal: Optional[Dict[str, Any]]) -> str:
    base = os.path.basename(os.path.abspath(run_dir))
    m = re.search(r"Doc_(\d+)_(\d+)_([^/\\\\]+)", base)
    if m:
        return f"{m.group(1)}/{m.group(2)} {m.group(3).replace('_', ' ')}"
    if portal:
        doc = portal.get("doc_no") or portal.get("document_number") or ""
        year = portal.get("year") or portal.get("registration_year") or ""
        sro = portal.get("sro_name") or ""
        if doc and year:
            return f"{doc}/{year} {sro}".strip()
    return base


def _write_recon_txt(path: str, label: str, coverage: str, rec: Dict[str, Any]) -> None:
    lines = [
        f"EC coverage reconciliation — {label}",
        f"Coverage: {coverage}",
        f"Generated: {rec.get('generated_at')}",
        "",
        "Totals",
        f"  Windows: {rec['totals'].get('windows', 0)}",
        f"  Portal countNoRecords (sum of known counts): {rec['totals'].get('portal_count_sum', 0)}",
        f"  PDF serials (sum): {rec['totals'].get('pdf_serial_sum', 0)}",
        f"  JSON ledger entries (unique): {rec['totals'].get('json_unique_entries', 0)}",
        f"  Duplicates removed: {rec['totals'].get('duplicates_removed', 0)}",
        f"  Doc-less entries kept for review: {rec['totals'].get('doc_less_entries_kept', 0)}",
        f"  As-on date: {rec.get('as_on_date') or '-'}",
        "",
        "Known-deed recall",
    ]
    recall = rec.get("known_deed_recall") or {}
    if not recall or not recall.get("findings"):
        lines.append("  (no known target/parent deeds to recall, or none were loaded)")
    else:
        lines.append(f"  Verdict: {'BLOCKS CLEAR' if recall.get('blocks_clear') else 'OK'}")
        for f in recall.get("findings") or []:
            lines.append(f"  - {f.get('status')}  {f.get('doc_id')}  {f.get('reason')}")
        widen = recall.get("widen_spec")
        if widen:
            lines.append(f"  Planner feedback: {widen.get('action')} — widen villages/surveys/SROs.")
            lines.append(f"      {widen.get('reason')}")
    hier = rec.get("survey_hierarchy") or []
    lines.extend(["", "Survey hierarchy"])
    if not hier:
        lines.append("  (none recorded)")
    else:
        for m in hier:
            if isinstance(m, dict):
                s_label = f"{m.get('survey')}/{m.get('subdivision')}" if m.get("subdivision") else str(m.get("survey") or "")
                lines.append(f"  - {s_label}  scope={m.get('scope')}  provenance={m.get('provenance')}")
            else:
                lines.append(f"  - {m}")
    lines.extend([
        "",
        "Per window",
    ])
    for w in rec.get("windows") or []:
        surveys = ", ".join(
            "/".join(str(x) for x in s) if isinstance(s, (list, tuple)) else str(s)
            for s in (w.get("surveys") or [])
        ) or "-"
        villages = ", ".join(w.get("villages") or []) or "-"
        lines.append(
            f"  [{w.get('status')}] {w.get('query_id')}  {w.get('date_start')} .. {w.get('date_end')}"
        )
        lines.append(f"      SRO: {w.get('sro') or '-'}  Villages: {villages}  Surveys: {surveys}")
        lines.append(
            f"      portal countNoRecords={w.get('portal_countNoRecords')}  "
            f"PDF serials={w.get('pdf_serial_count')}  JSON entries={w.get('json_entry_count')}"
        )
        if w.get("reason"):
            lines.append(f"      reason: {w['reason']}")
    remains = rec.get("remaining") or []
    lines.append("")
    if remains:
        lines.append("What remains")
        for r in remains:
            lines.append(f"  - {r}")
    else:
        lines.append("What remains: nothing — every window is MATCHED or NIL_VERIFIED.")
    lines.append("")
    path_dir = os.path.dirname(path)
    os.makedirs(path_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")


def _write_readme(
    path: str,
    label: str,
    coverage: str,
    files: List[str],
    remains: List[str],
    totals: Dict[str, Any],
    master_written: bool,
) -> str:
    headline = f"FINAL OUTPUT — {label}"
    cover_line = f"COVERAGE: {coverage}"
    lines = [
        headline,
        cover_line,
        "",
        "This folder holds only the files you need to review the encumbrance search.",
        "Working traces, HTML extracts, session files and intermediate JSON stay in the",
        "run folder and in ec_engine_full_trace/ — they were not moved or deleted.",
        "",
        "What each file is",
        "-----------------",
        "Final_EC_Ledger.json",
        "    The deduplicated unified EC ledger (every unique transaction extracted from",
        "    certified survey EC PDFs). Entries that had no document number / year were",
        "    KEPT and flagged NO_DOC_NUMBER_KEPT_FOR_REVIEW, not dropped.",
        "EC_Coverage_Reconciliation.json",
        "    Machine-readable per-window comparison: date range, SRO, surveys, villages,",
        "    portal countNoRecords, PDF serial count, JSON entry count, and status.",
        "EC_Coverage_Reconciliation.txt",
        "    The same comparison in short plain language, plus totals and what remains.",
        "Master_Property_EC_<from>_to_<to>.pdf",
        "    Concatenation of authentic certified survey EC PDFs only. Never a deed copy.",
        "    This file is omitted when no certified survey EC PDF has been downloaded yet.",
        "Target_Deed_<doc>_<year>.pdf",
        "    The root / target registered document (Engine A).",
        "Parent_Deed_<doc>_<year>.pdf",
        "    A parent / prior (PR) deed that Engine A fetched.",
        "README.txt",
        "    This file.",
        "",
        "Coverage status",
        "---------------",
        cover_line,
        "Known-deed recall: every target and verified PR/parent deed must appear",
        "in the final ledger. A known deed in a NIL window is CONTRADICTED_NIL",
        "(search specification suspected wrong) and BLOCKS any CLEAR verdict;",
        "the planner is told to widen villages, surveys and SROs. A miss in a",
        "certified window is KNOWN_DEED_MISSING.",
        "",
        f"Unique ledger entries: {totals.get('json_unique_entries', 0)}",
        f"Duplicates removed during merge: {totals.get('duplicates_removed', 0)}",
        f"Doc-less entries kept for review: {totals.get('doc_less_entries_kept', 0)}",
        f"Master EC PDF written: {'yes' if master_written else 'no (no certified survey EC PDFs yet; no fake file was created)'}",
        "",
    ]
    if coverage != "COMPLETE":
        lines.append("Coverage is INCOMPLETE. What remains:")
        if remains:
            for r in remains:
                lines.append(f"  - {r}")
        else:
            lines.append("  - Review the reconciliation file for window-level status.")
        lines.append("")
        lines.append("A later --resume_run (on a day with portal budget) will continue unfinished")
        lines.append("windows and refresh this folder. Do not treat an incomplete harvest as a nil.")
    else:
        lines.append("Every planned window is MATCHED or NIL_VERIFIED.")
    lines.append("")
    lines.append("Files in this folder:")
    for f in files:
        lines.append(f"  - {f}")
    lines.append("")
    with open(path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")
    return headline + "\n" + cover_line



def _load_lineage_deeds(run_dir: str) -> List[Dict[str, Any]]:
    deeds: List[Dict[str, Any]] = []
    candidates = [
        os.path.join(run_dir, "02_pdf_detailed_extraction.json"),
        os.path.join(run_dir, "deeds", "01_Root", "02_pdf_detailed_extraction.json"),
    ]
    for root, _dirs, files in os.walk(run_dir):
        for f in files:
            if f == "02_pdf_detailed_extraction.json":
                candidates.append(os.path.join(root, f))
    seen = set()
    for path in candidates:
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        data = _load_json(path) or {}
        entries = data.get("entries") or data.get("deeds") or []
        if isinstance(entries, list):
            deeds.extend(entries)
    return deeds


def _known_deed_recall(run_dir: str, plan: Dict[str, Any], ledger: Dict[str, Any], windows: List[Dict[str, Any]]) -> Dict[str, Any]:
    try:
        from ec_known_deed_recall import known_deeds_from_lineage, check_known_deed_recall
    except Exception:
        return {"ok": True, "findings": [], "contradicted_nil": [], "missing": [], "blocks_clear": False}
    deeds = _load_lineage_deeds(run_dir)
    # Prefer lineage already hanging off the ledger if present.
    if ledger.get("pr_lineage_deeds"):
        deeds = list(ledger.get("pr_lineage_deeds") or []) + deeds
    known = known_deeds_from_lineage(deeds)
    entries = ledger.get("transactions") or ledger.get("entries") or ledger.get("unified_entries") or []
    return check_known_deed_recall(known, entries, windows)


def _prior_audit_state(run_dir: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Audit status and blockers already recorded on the run's saved ledgers (union of the trace and
    root copies). A recompile must carry them forward: ``compile_from_run_directory`` otherwise
    stamps VERIFIED_EXHAUSTIVE with no blockers, which would silently erase an open coverage gap."""
    status = "VERIFIED_EXHAUSTIVE"
    blockers: List[Dict[str, Any]] = []
    seen = set()
    for path in (os.path.join(run_dir, "ec_engine_full_trace", "unified_master_property_ledger_1975_2026.json"),
                 os.path.join(run_dir, "04_unified_master_property_ledger_1975_2026.json")):
        saved = _load_json(path)
        if not isinstance(saved, dict):
            continue
        st = saved.get("audit_status")
        if st and st not in ("VERIFIED_EXHAUSTIVE", "INCOMPLETE_UNRESOLVED_PARCEL") and status == "VERIFIED_EXHAUSTIVE":
            status = st
        for b in saved.get("audit_blockers") or []:
            key = json.dumps(b, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                blockers.append(b)
    return status, blockers


_DATE_WINDOW_BLOCKER_TYPES = frozenset({
    "",
    "EC_WINDOW_NOT_CERTIFIED",
    "EC_JOB_NOT_EXECUTED",
    "EC_WINDOW_FAILED",
    "PORTAL_DAILY_LIMIT",
    "OVERFLOW_UNSPLIT",
    "BUDGET_EXHAUSTED",
})


def _norm_sro_key(sro: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(sro or "").lower())


def _merge_date_intervals(intervals: List[Tuple[datetime, datetime]]) -> List[Tuple[datetime, datetime]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: List[Tuple[datetime, datetime]] = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe + timedelta(days=1):
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _reconcile_prior_blockers(
    blockers: List[Dict[str, Any]],
    windows: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Re-evaluate saved audit blockers against currently verified EC windows.

    Only date-window coverage blockers whose [date_start, date_end] is completely covered by
    MATCHED / NIL_VERIFIED windows (and matching SRO when both specify one) are cleared.
    Non-window / parcel / recall blockers (e.g. PARCEL_UNRESOLVED) are NEVER cleared here.
    """
    verified_wins = [w for w in (windows or []) if w.get("status") in (MATCHED, NIL_VERIFIED)]
    all_intervals: List[Tuple[datetime, datetime]] = []
    by_sro: Dict[str, List[Tuple[datetime, datetime]]] = {}
    for w in verified_wins:
        ws = _parse_date(w.get("date_start"))
        we = _parse_date(w.get("date_end"))
        if not (ws and we) or we < ws:
            continue
        all_intervals.append((ws, we))
        sk = _norm_sro_key(w.get("sro") or w.get("sro_name"))
        if sk:
            by_sro.setdefault(sk, []).append((ws, we))
    merged_all = _merge_date_intervals(all_intervals)
    merged_by_sro = {k: _merge_date_intervals(v) for k, v in by_sro.items()}

    remaining: List[Dict[str, Any]] = []
    cleared: List[Dict[str, Any]] = []
    for b in (blockers or []):
        if not isinstance(b, dict):
            remaining.append(b)
            continue
        btype = str(b.get("type") or "").strip().upper()
        if btype not in _DATE_WINDOW_BLOCKER_TYPES:
            remaining.append(b)
            continue
        bs = _parse_date(b.get("date_start"))
        be = _parse_date(b.get("date_end"))
        if not (bs and be) or be < bs:
            remaining.append(b)
            continue
        b_sro = _norm_sro_key(b.get("sro") or b.get("sro_name"))
        if b_sro and merged_by_sro:
            intervals = merged_by_sro.get(b_sro, [])
        else:
            intervals = merged_all
        covered = any(s <= bs and be <= e for s, e in intervals)
        if covered:
            cleared.append(b)
        else:
            remaining.append(b)
    return remaining, cleared


def _repair_stale_schedule_extents(ledger: Optional[Dict[str, Any]]) -> int:
    """Repair stale saved schedule extents (e.g. legacy sqft=13.0 on '13, 173/2H - 2340.0 SQUARE FEET')
    using Engine C's shared ``extent_sqft`` parser without inventing values."""
    if not isinstance(ledger, dict):
        return 0
    try:
        from engines.engine_c.ec_property_tracer import extent_sqft as _extent_sqft
    except ImportError:
        try:
            _eng_c = os.path.join(_ENGINES, "engine_c")
            if _eng_c not in sys.path:
                sys.path.insert(0, _eng_c)
            from ec_property_tracer import extent_sqft as _extent_sqft
        except ImportError:
            return 0
    repaired = 0
    for tx in ledger.get("transactions") or []:
        if not isinstance(tx, dict):
            continue
        for sched in tx.get("schedules") or []:
            if not isinstance(sched, dict):
                continue
            ext = sched.get("extent")
            if not isinstance(ext, dict):
                continue
            raw = str(ext.get("raw") or "").strip()
            if not raw:
                continue
            try:
                stored = float(ext.get("sqft") or 0.0)
            except (TypeError, ValueError):
                stored = 0.0
            parsed = float(_extent_sqft(ext) or 0.0)
            if parsed >= 50.0 and (stored < 50.0 or abs(parsed - stored) / parsed > 0.05):
                ext["sqft"] = round(parsed, 2)
                ext["sq_meters"] = round(parsed / 10.7639, 2)
                repaired += 1
    return repaired


def _search_period_from_windows(
    windows: List[Dict[str, Any]],
    plan: Optional[Dict[str, Any]],
    certified_pdfs: List[str],
) -> Optional[Dict[str, str]]:
    """Real EC search period from reconciled windows, plan metadata, or certified PDF names.
    Returns None when no genuine date span is recorded (never invents a period)."""
    def _span(items, s_key="date_start", e_key="date_end"):
        starts, ends = [], []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            a, b = _parse_date(it.get(s_key)), _parse_date(it.get(e_key))
            if a:
                starts.append(a)
            if b:
                ends.append(b)
        if starts and ends:
            return _fmt(min(starts)), _fmt(max(ends))
        return None

    win_span = _span(windows)
    if win_span:
        return {"start": win_span[0], "end": win_span[1], "source": "reconciliation_windows"}

    if isinstance(plan, dict):
        qs = list(plan.get("queries").values()) if isinstance(plan.get("queries"), dict) else list(plan.get("queries") or [])
        q_span = _span(qs)
        if q_span:
            return {"start": q_span[0], "end": q_span[1], "source": "ec_query_plan"}
        rest_qs = list(((plan.get("rest_ec") or {}).get("queries") or [])) if isinstance(plan.get("rest_ec"), dict) else []
        r_span = _span(rest_qs)
        if r_span:
            return {"start": r_span[0], "end": r_span[1], "source": "rest_ec_plan"}
        wo_span = _span(plan.get("window_outcomes") or [])
        if wo_span:
            return {"start": wo_span[0], "end": wo_span[1], "source": "matrix_window_outcomes"}
        sj_span = _span(plan.get("search_jobs") or [])
        if sj_span:
            return {"start": sj_span[0], "end": sj_span[1], "source": "matrix_search_jobs"}

    starts, ends = [], []
    for p in certified_pdfs or []:
        w = _window_from_name(os.path.basename(p))
        if w:
            a, b = _parse_date(w[0]), _parse_date(w[1])
            if a:
                starts.append(a)
            if b:
                ends.append(b)
    if starts and ends:
        return {"start": _fmt(min(starts)), "end": _fmt(max(ends)), "source": "certified_ec_pdfs"}
    return None


def write_final_output(
    run_dir: str,
    ledger: Optional[Dict[str, Any]] = None,
    log_callback=None,
    *,
    sync_root_ledger: bool = False,
) -> Dict[str, Any]:
    """Build <run_dir>/FINAL_OUTPUT/ from existing artefacts. No portal calls."""
    log = log_callback or print
    run_dir = os.path.abspath(run_dir)
    out_dir = os.path.join(run_dir, FINAL_DIRNAME)
    os.makedirs(out_dir, exist_ok=True)
    # Drop stale copies of files we own so a renamed/removed deed is not left behind.
    for f in os.listdir(out_dir):
        if f in (LEDGER_JSON_NAME, RECON_JSON_NAME, RECON_TXT_NAME, README_NAME) or \
           f.startswith("Master_Property_EC_") or f.startswith("Target_Deed_") or f.startswith("Parent_Deed_"):
            try:
                os.remove(os.path.join(out_dir, f))
            except OSError:
                pass

    plan = _load_merged_plan(run_dir)
    portal = _load_json(os.path.join(run_dir, "01_portal_summary.json")) or {}
    label = _run_label(run_dir, portal)
    recompiled_ledger = False

    if ledger is None:
        # Prefer a freshly compiled ledger (picks up doc-less keep + flags). Fall back to saved.
        try:
            from ec_master_merger import ECMasterMerger
            prior_status, prior_blockers = _prior_audit_state(run_dir)
            compiled = ECMasterMerger.compile_from_run_directory(
                run_dir, audit_status=prior_status, audit_blockers=prior_blockers, log_callback=log)
            if compiled:
                ledger = compiled
                recompiled_ledger = True
        except Exception as e:
            log(f"  [!] FINAL_OUTPUT: could not recompile ledger ({e}); using any saved copy.")
            ledger = None
        if not ledger or not isinstance(ledger, dict):
            trace_ledger = os.path.join(run_dir, "ec_engine_full_trace", "unified_master_property_ledger_1975_2026.json")
            root_ledger = os.path.join(run_dir, "04_unified_master_property_ledger_1975_2026.json")
            ledger = _load_json(trace_ledger) or _load_json(root_ledger) or {
                "transactions": [],
                "total_unique_transactions": 0,
                "duplicates_removed": 0,
                "doc_less_entries_kept": 0,
            }

    # Repair stale extents (e.g. legacy saved sqft=13.0 where raw text states 2340.0 SQUARE FEET)
    extents_repaired = _repair_stale_schedule_extents(ledger)

    # Collect reconciled windows BEFORE finalising ledger audit blockers & coverage
    windows = _collect_windows(plan, ledger)
    raw_blockers = list(ledger.get("audit_blockers") or [])
    remaining_blockers, cleared_blockers = _reconcile_prior_blockers(raw_blockers, windows)
    if cleared_blockers:
        ledger["audit_blockers"] = remaining_blockers
        if not remaining_blockers and ledger.get("audit_status") not in (None, "", "INCOMPLETE_UNRESOLVED_PARCEL"):
            ledger["audit_status"] = "VERIFIED_EXHAUSTIVE"
        log(f"  [✓] Cleared {len(cleared_blockers)} covered EC window blocker(s) after reconciliation.")

    # Ledger copy
    ledger_path = os.path.join(out_dir, LEDGER_JSON_NAME)
    slim = {k: v for k, v in ledger.items() if not str(k).startswith("_")}
    with open(ledger_path, "w", encoding="utf-8") as fp:
        json.dump(slim, fp, indent=2, ensure_ascii=False)

    if sync_root_ledger or (recompiled_ledger and cleared_blockers):
        trace_dir_path = os.path.join(run_dir, "ec_engine_full_trace")
        os.makedirs(trace_dir_path, exist_ok=True)
        for target_path in (
            os.path.join(trace_dir_path, "unified_master_property_ledger_1975_2026.json"),
            os.path.join(run_dir, "04_unified_master_property_ledger_1975_2026.json"),
        ):
            try:
                with open(target_path, "w", encoding="utf-8") as fp:
                    json.dump(slim, fp, indent=2, ensure_ascii=False)
            except OSError as e_sync:
                log(f"  [!] Could not sync ledger copy {os.path.basename(target_path)}: {e_sync}")

    # Certified master PDF (only if authentic survey ECs exist)
    certified = _list_certified_pdfs(run_dir)
    master_path = None
    if certified:
        start, end = _span_from_pdfs(certified, plan)
        dest = os.path.join(out_dir, f"Master_Property_EC_{start}_to_{end}.pdf")
        master_path = _merge_pdfs(certified, dest)
        if master_path:
            log(f"  [✓] FINAL_OUTPUT master EC ({len(certified)} certificate(s)) -> {os.path.basename(master_path)}")
    else:
        log("  [i] FINAL_OUTPUT: no certified survey EC PDFs — not writing a Master EC file.")

    # Deed copies
    copied_deeds = []
    for info in _find_deeds(run_dir):
        dest = os.path.join(out_dir, _deed_dest_name(info))
        try:
            shutil.copy2(info["path"], dest)
            copied_deeds.append(os.path.basename(dest))
        except Exception as e:
            log(f"  [!] FINAL_OUTPUT: could not copy deed {info['path']}: {e}")

    remains = _what_remains(windows)
    if not windows:
        remains.append(
            "No EC search windows are recorded in this run's query plan, so per-window coverage could not be "
            "reconciled; coverage cannot be shown COMPLETE from this folder.")
    complete = _coverage_complete(windows)
    if remaining_blockers:
        complete = False
        for b in remaining_blockers:
            b_desc = (b.get("reason") or b.get("type") or "open EC audit blocker") if isinstance(b, dict) else str(b)
            if b_desc not in remains:
                remains.append(f"Open audit blocker: {b_desc}")
    coverage = "COMPLETE" if complete else "INCOMPLETE"
    search_period = _search_period_from_windows(windows, plan, certified)
    recall = _known_deed_recall(run_dir, plan, ledger, windows)
    if recall.get("blocks_clear") or recall.get("contradicted_nil") or recall.get("missing"):
        # A known-deed contradiction blocks any CLEAR / COMPLETE verdict
        # and feeds back to the planner to widen villages / surveys / SROs.
        if recall.get("contradicted_nil"):
            coverage = "CONTRADICTED_NIL"
        else:
            coverage = "KNOWN_DEED_MISSING"
        for f in (recall.get("contradicted_nil") or []) + (recall.get("missing") or []):
            remains.append(f.get("reason") or f.get("status") or "known-deed recall failed")
        widen = recall.get("widen_spec")
        if widen:
            remains.append(
                "Planner feedback: widen villages, surveys and SROs "
                f"({widen.get('reason')})"
            )

    portal_sum = sum(w["portal_countNoRecords"] for w in windows if isinstance(w.get("portal_countNoRecords"), int))
    pdf_sum = sum(w["pdf_serial_count"] for w in windows if isinstance(w.get("pdf_serial_count"), int))
    totals = {
        "windows": len(windows),
        "portal_count_sum": portal_sum,
        "pdf_serial_sum": pdf_sum,
        "json_unique_entries": int(ledger.get("total_unique_transactions") or len(ledger.get("transactions") or [])),
        "duplicates_removed": int(ledger.get("duplicates_removed") or 0),
        "doc_less_entries_kept": int(ledger.get("doc_less_entries_kept") or 0),
        "certified_pdfs_merged": len(certified),
        "master_ec_written": bool(master_path),
        "coverage": coverage,
    }
    rest_ec_block = (plan or {}).get("rest_ec") if isinstance((plan or {}).get("rest_ec"), dict) else None
    rest_ec_summary = None
    if rest_ec_block:
        fw_pdfs = [
            os.path.basename(p)
            for p in (rest_ec_block.get("fullwidth_paths") or [])
            if p
        ]
        if not fw_pdfs:
            fw_pdfs = [w["fullwidth_pdf"] for w in windows if w.get("fullwidth_pdf")]
        rest_ec_summary = {
            "status": rest_ec_block.get("status") or "",
            "reason": rest_ec_block.get("reason") or "",
            "skipped_villages": list(rest_ec_block.get("skipped_villages") or []),
            "fullwidth_pdfs": fw_pdfs,
        }
    ec_route_used = (
        "rest"
        if any(w.get("route") == "rest" for w in windows)
        else ("website" if windows else (plan.get("ec_route") or "unknown"))
    )

    rec = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "run_dir": run_dir,
        "label": label,
        "ec_route": ec_route_used,
        "rest_ec_summary": rest_ec_summary,
        "coverage": coverage,
        "verdict": "NOT_CLEAR" if coverage in ("CONTRADICTED_NIL", "KNOWN_DEED_MISSING") else coverage,
        "search_period": search_period,
        "windows": windows,
        "totals": totals,
        "remaining": remains,
        "open_blockers": remaining_blockers,
        "cleared_blockers": cleared_blockers,
        "extents_repaired": extents_repaired,
        "known_deed_recall": recall,
        "as_on_date": (
            (plan or {}).get("as_on_date")
            or ((plan or {}).get("settings") or {}).get("as_on_date")
            or (_load_json(os.path.join(run_dir, "ec_query_plan.json")) or {}).get("as_on_date")
        ),
        "survey_hierarchy": (plan.get("harvested_envelope") or {}).get("survey_meta")
            or (plan.get("harvested_envelope") or {}).get("hierarchy_expanded_surveys") or [],
    }
    recon_json = os.path.join(out_dir, RECON_JSON_NAME)
    with open(recon_json, "w", encoding="utf-8") as fp:
        json.dump(rec, fp, indent=2, ensure_ascii=False)
    _write_recon_txt(os.path.join(out_dir, RECON_TXT_NAME), label, coverage, rec)

    written = [LEDGER_JSON_NAME, RECON_JSON_NAME, RECON_TXT_NAME]
    if master_path:
        written.append(os.path.basename(master_path))
    written.extend(copied_deeds)
    written.append(README_NAME)
    headline = _write_readme(
        os.path.join(out_dir, README_NAME),
        label,
        coverage,
        written,
        remains,
        totals,
        bool(master_path),
    )
    log(f"  [✓] FINAL_OUTPUT written -> {out_dir}")
    log(f"      {headline.splitlines()[0]}  |  {coverage}")
    return {
        "success": True,
        "output_dir": out_dir,
        "files": written,
        "coverage": coverage,
        "headline": headline,
        "totals": totals,
        "remaining": remains,
        "master_ec": master_path,
    }


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print("Usage: python ec_final_output.py <run_dir>")
        print("Offline: writes <run_dir>/FINAL_OUTPUT/ from existing files. No portal calls.")
        return 0
    write_final_output(args[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
