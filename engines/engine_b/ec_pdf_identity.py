"""
Verify a downloaded EC PDF is the certificate for the window we asked for.

Reads the official header (SRO, village(s), survey numbers, search period)
and counts extracted serials against the portal countNoRecords. A mismatch
is rejected (the file is not treated as certified).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SRO_RE = re.compile(
    r"S\.?\s*R\.?\s*O\.?\s*/?\s*(?:சா\.?\s*ப\.?\s*அ)?\s*[:：]\s*([^\n]+?)(?:\s+Date\b|\s+நாள்\b|$)",
    re.I,
)
VILLAGE_RE = re.compile(
    r"Village\s*/\s*கிராமம்\s*[:：]\s*(.+?)\s*Survey Details",
    re.I | re.S,
)
SURVEY_HEADER_RE = re.compile(
    r"Survey Details\s*/\s*சர்[^\n:：]*[:：]\s*([^\n]+)",
    re.I,
)
SEARCH_PERIOD_RE = re.compile(
    r"Search Period\s*/[^\n:：]*[:：]\s*([^\n]+)",
    re.I,
)
PERIOD_PAIR_RE = re.compile(
    r"(\d{2}-[A-Za-z]{3}-\d{4})\s*(?:To|to|–|-)\s*(\d{2}-[A-Za-z]{3}-\d{4})",
)
ZONE_SRO_RE = re.compile(
    r"S\.?\s*R\.?\s*O\.?\s*[:：]\s*([A-Za-z][A-Za-z0-9 ./-]+)",
    re.I,
)
SURVEY_TOKEN_RE = re.compile(r"\b(\d+\s*/\s*[A-Za-z0-9]+|\d+)\b")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip().lower()


def _norm_survey(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").strip().lower()).strip("/")


def _split_villages(raw: str) -> List[str]:
    parts = re.split(r"\s*,\s*", (raw or "").replace("\n", " "))
    return [p.strip() for p in parts if p.strip()]


def extract_header_text(pdf_path: str, max_pages: int = 2) -> str:
    import pypdf
    reader = pypdf.PdfReader(pdf_path)
    n = min(max_pages, len(reader.pages))
    return "\n".join((reader.pages[i].extract_text() or "") for i in range(n))


def parse_ec_header(text: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "sro": "",
        "villages": [],
        "surveys_header": [],
        "search_period": None,  # (start, end) or None if blank
        "search_period_raw": "",
    }
    m = SRO_RE.search(text or "")
    if m:
        info["sro"] = re.split(r"\s+Date\b|\s+நாள்\b", m.group(1).strip())[0].strip()
    if not info["sro"]:
        # fallback: the "Zone: ... S.R.O: Name" line
        for m in ZONE_SRO_RE.finditer(text or ""):
            val = m.group(1).strip()
            if val:
                info["sro"] = val
    vm = VILLAGE_RE.search(text or "")
    if vm:
        info["villages"] = _split_villages(vm.group(1))
    sm = SURVEY_HEADER_RE.search(text or "")
    if sm:
        info["surveys_header"] = [_norm_survey(x) for x in SURVEY_TOKEN_RE.findall(sm.group(1)) if _norm_survey(x)]
    pm = SEARCH_PERIOD_RE.search(text or "")
    if pm:
        raw = re.sub(r"\s+", " ", pm.group(1)).strip()
        info["search_period_raw"] = raw
        if not re.fullmatch(r"[-–.\s]*", raw):
            pair = PERIOD_PAIR_RE.search(raw)
            if pair:
                info["search_period"] = (pair.group(1), pair.group(2))
    return info


def _surveys_in_text(text: str) -> List[str]:
    found = []
    for tok in SURVEY_TOKEN_RE.findall(text or ""):
        n = _norm_survey(tok)
        if n and n not in found:
            found.append(n)
    return found


def _village_overlap(requested: Sequence[str], found: Sequence[str]) -> bool:
    if not requested:
        return True
    if not found:
        return False
    req = [_norm(v) for v in requested if _norm(v)]
    got = [_norm(v) for v in found if _norm(v)]
    for r in req:
        if any(r == g or r in g or g in r for g in got):
            return True
    return False


def _survey_listed(requested: Sequence[Any], listed: Sequence[str], body: str) -> bool:
    if not requested:
        return True
    tokens = set(listed or []) | set(_surveys_in_text(body))
    if not tokens:
        return False
    for item in requested:
        if isinstance(item, (list, tuple)):
            num = "/".join(str(x) for x in item if x)
        else:
            num = str(item)
        want = _norm_survey(num)
        if not want:
            continue
        if any(want == t or want.startswith(t + "/") or t.startswith(want + "/") or want in t or t in want for t in tokens):
            return True
    return False


def count_pdf_serials(pdf_path: str) -> Optional[Dict[str, int]]:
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
        property_rows += max(len(scheds), 1)
    return {
        "unique": len(ids) if ids else len(entries),
        "rows": len(entries),
        "property_rows": property_rows if entries else 0,
    }


def identify_ec_pdf(
    pdf_path: str,
    *,
    sro_name: str = "",
    villages: Optional[Sequence[str]] = None,
    surveys: Optional[Sequence[Any]] = None,
    date_start: str = "",
    date_end: str = "",
    portal_count: Optional[int] = None,
    header_text: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Returns {ok, reason, header, serials, mismatches}.
    ok is True only when the file is an authentic-looking EC whose header
    matches the requested window and, when a portal count is provided, that
    count equals the PDF's property-row (schedule) count OR its unique-serial
    count (or the in-window versions of either). The same deed can appear
    once per survey row, so unique serials may be lower than the portal
    count while property rows still match. A COUNT mismatch has no
    tolerance. Empty Search Period on some genuine certificates is not a
    date mismatch.
    """
    mismatches: List[str] = []
    try:
        text = header_text if header_text is not None else extract_header_text(pdf_path)
    except Exception as e:
        return {"ok": False, "reason": f"UNREADABLE_PDF: {e}", "header": {}, "serials": None, "mismatches": ["UNREADABLE"]}

    header = parse_ec_header(text)
    if sro_name and _norm(header.get("sro") or "") and _norm(sro_name) not in _norm(header.get("sro") or ""):
        # allow header SRO to contain the requested name
        if _norm(header.get("sro") or "") not in _norm(sro_name):
            mismatches.append("SRO")
    elif sro_name and not header.get("sro"):
        mismatches.append("SRO_MISSING")

    if villages and not _village_overlap(villages, header.get("villages") or []):
        mismatches.append("VILLAGE")

    body_for_surveys = text
    if surveys and not _survey_listed(surveys, header.get("surveys_header") or [], body_for_surveys):
        mismatches.append("SURVEY")

    period = header.get("search_period")
    if period and date_start and date_end:
        if _norm(period[0]) != _norm(date_start) or _norm(period[1]) != _norm(date_end):
            mismatches.append("DATE_RANGE")

    serials = count_pdf_serials(pdf_path)
    # COUNT passes when the portal count equals property rows OR unique
    # serials (or the in-window versions of either). A deed listed once per
    # survey row inflates property_rows relative to unique serials.
    window_counts = None
    if date_start and date_end:
        try:
            from ec_pdf_guards import classify_pdf_window
            window_counts = classify_pdf_window(pdf_path, date_start, date_end) or None
        except Exception:
            window_counts = None
    if portal_count is not None and serials is not None:
        candidates = [
            serials.get("unique"),
            serials.get("property_rows"),
        ]
        if isinstance(window_counts, dict):
            for key in ("in_window_unique", "in_window_property_rows", "in_window_rows"):
                val = window_counts.get(key)
                if isinstance(val, int):
                    candidates.append(val)
        if not any(isinstance(c, int) and c == portal_count for c in candidates):
            mismatches.append("COUNT")
    elif portal_count is not None and serials is None:
        mismatches.append("COUNT_UNREADABLE")

    ok = not mismatches
    reason = "OK" if ok else "IDENTITY_MISMATCH: " + ", ".join(mismatches)
    return {
        "ok": ok,
        "reason": reason,
        "header": header,
        "serials": serials,
        "window_counts": window_counts,
        "mismatches": mismatches,
    }
