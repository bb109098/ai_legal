"""PDF-level guards: content hash, serial monotonicity, dates inside the window."""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_date(raw: Any) -> Optional[datetime]:
    s = str(raw or "").strip()
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _entry_reg_date(entry: Dict[str, Any]) -> Optional[datetime]:
    reg = entry.get("registration_particulars") or {}
    dates = reg.get("dates") or {}
    return _parse_date(dates.get("registration_date") or dates.get("execution_date") or "")


def _serials(entries: Iterable[Dict[str, Any]]) -> List[int]:
    out: List[int] = []
    for e in entries or []:
        raw = e.get("entry_index")
        if raw is not None and str(raw).strip().isdigit():
            out.append(int(str(raw).strip()))
    return out


def serial_monotonicity(entries: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    serials = _serials(entries)
    flags: List[str] = []
    if not serials:
        return {"ok": True, "serials": [], "flags": flags, "reason": "NO_SERIALS"}
    if serials != sorted(serials):
        flags.append("SERIAL_NOT_MONOTONIC")
    if len(serials) != len(set(serials)):
        flags.append("SERIAL_DUPLICATE")
    expected = list(range(min(serials), max(serials) + 1))
    if sorted(set(serials)) != expected:
        flags.append("SERIAL_GAP")
    return {
        "ok": not flags,
        "serials": serials,
        "min": min(serials),
        "max": max(serials),
        "flags": flags,
        "reason": "OK" if not flags else ",".join(flags),
    }


def dates_inside_window(
    entries: Iterable[Dict[str, Any]],
    date_start: str,
    date_end: str,
) -> Dict[str, Any]:
    start, end = _parse_date(date_start), _parse_date(date_end)
    outside: List[Dict[str, Any]] = []
    if not start or not end:
        return {"ok": True, "outside": [], "flags": [], "reason": "WINDOW_UNPARSED"}
    for e in entries or []:
        when = _entry_reg_date(e)
        if when is None:
            continue
        if when < start or when > end:
            reg = e.get("registration_particulars") or {}
            outside.append({
                "doc_id": reg.get("document_id") or "",
                "entry_index": e.get("entry_index"),
                "registration_date": (reg.get("dates") or {}).get("registration_date") or "",
            })
    flags = ["DATE_OUTSIDE_WINDOW"] if outside else []
    return {
        "ok": not outside,
        "outside": outside,
        "flags": flags,
        "reason": "OK" if not outside else f"DATE_OUTSIDE_WINDOW:{len(outside)}",
    }


def extra_entries_after(
    entries: Iterable[Dict[str, Any]],
    phase1_count: int,
    phase1_ts: Optional[datetime],
) -> Tuple[List[Dict[str, Any]], bool]:
    """Return (extra_entries_beyond_phase1_count, all_extras_dated_after_ts).

    Used for the TAIL_GREW rule on the last window.
    """
    items = list(entries or [])
    if phase1_count is None or len(items) <= phase1_count:
        return [], False
    extras = items[phase1_count:]
    if phase1_ts is None:
        return extras, False
    ts = phase1_ts.replace(tzinfo=None) if getattr(phase1_ts, "tzinfo", None) else phase1_ts
    all_after = True
    for e in extras:
        when = _entry_reg_date(e)
        if when is None or when <= ts:
            all_after = False
            break
    return extras, all_after


def _doc_id(entry: Dict[str, Any]) -> str:
    reg = entry.get("registration_particulars") or {}
    return str(reg.get("document_id") or f"{reg.get('document_number') or ''}/{reg.get('registration_year') or ''}".strip("/"))


def classify_window_entries(
    entries: Iterable[Dict[str, Any]],
    date_start: str,
    date_end: str,
) -> Dict[str, Any]:
    """Split extracted EC entries into in-window vs out-of-window by registration date.

    Unique document ids are counted. Undated entries are listed separately and
    are not treated as out-of-window extras. Also reports whether registration
    dates are non-decreasing in serial/entry order (truncation would drop a tail).
    """
    start, end = _parse_date(date_start), _parse_date(date_end)
    in_ids: List[str] = []
    out_ids: List[str] = []
    undated: List[Dict[str, Any]] = []
    dated: List[Tuple[Any, Optional[datetime], str]] = []
    for e in entries or []:
        when = _entry_reg_date(e)
        doc = _doc_id(e)
        raw = ((e.get("registration_particulars") or {}).get("dates") or {}).get("registration_date") or ""
        serial = e.get("entry_index")
        if when is None:
            undated.append({"doc_id": doc, "entry_index": serial, "registration_date": raw})
            continue
        dated.append((serial, when, raw))
        if start and end and (when < start or when > end):
            out_ids.append(doc)
        else:
            # Unparsed window: treat dated entries as in-window (cannot prove extra).
            in_ids.append(doc)
    inversions = 0
    for i in range(1, len(dated)):
        if dated[i][1] and dated[i - 1][1] and dated[i][1] < dated[i - 1][1]:
            inversions += 1
    min_d = dated[0][2] if dated else None
    max_d = dated[-1][2] if dated else None
    # min/max by actual date, not list order
    if dated:
        min_d = min(dated, key=lambda x: x[1])[2]
        max_d = max(dated, key=lambda x: x[1])[2]
    return {
        "in_window_unique": len(set(in_ids)),
        "out_window_unique": len(set(out_ids)),
        "undated": undated,
        "in_window_docs": sorted(set(in_ids)),
        "out_window_docs": sorted(set(out_ids)),
        "min_reg_date": min_d,
        "max_reg_date": max_d,
        "date_sorted": inversions == 0 and bool(dated),
        "inversions": inversions,
        "dated": len(dated),
        "window_unparsed": not (start and end),
    }


def classify_pdf_window(pdf_path: str, date_start: str, date_end: str) -> Dict[str, Any]:
    """Classify a certificate PDF's entries against a requested window. {} on failure."""
    try:
        from pdf_deterministic_extractor import PDFDeterministicExtractor
        res = PDFDeterministicExtractor.extract_from_pdf(pdf_path)
        entries = (res or {}).get("entries") or []
    except Exception:
        return {}
    if not entries:
        # survey-EC path
        try:
            from pdf_deterministic_extractor import PDFDeterministicExtractor
            entries = PDFDeterministicExtractor._extract_survey_ec_entries(pdf_path) or []
        except Exception:
            entries = []
    if not entries:
        return {}
    return classify_window_entries(entries, date_start, date_end)

