"""Deterministic Tamil Nadu Revenue Document Parser (Engine R — Phase 1B).

Parses official Tamil Nadu revenue records from local PDFs, text, or normalized JSON
with zero LLM and zero network calls:
  - Rural Patta / Chitta (``PATTA_CHITTA``)
  - Grama Natham House-site Patta (``NATHAM_PATTA``)
  - Rural A-Register Extract (``A_REGISTER``)
  - Urban Town Survey Land Register Extract (``TSLR_EXTRACT``)
  - FMB / Town Survey Sketch metadata (``FMB_SKETCH``)
  - eServices Government / Private Poramboke Verification (``PORAMBOKE_CHECK``)

Design invariants:
  - Reuses ``PDFDeterministicExtractor._fix_tamil_combining_glyph_coords`` and
    ``PDFDeterministicExtractor.repair_displaced_tamil_marks`` so Tamil pattadar
    names and land classifications stay verbatim and ungarbled.
  - Explicitly computes ``extent_sqft``, ``precision_unit_sqft``, and
    ``precision_label`` from the source register's native unit granularity
    (e.g. ``0.5 Are = 538.20 sq.ft`` for rural Chitta vs ``1 sq.m = 10.76 sq.ft``
    for Urban TSLR / Natham), so downstream extent checks never false-alarm on
    known government register rounding.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, _ENGINES, os.path.join(_ENGINES, "engine_b"), os.path.join(_ENGINES, "engine_c")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from revenue_identity_resolver import (  # noqa: E402
    TenureRegime,
    normalize_village_or_town_name,
    registration_to_revenue_district,
)


class RecordType:
    PATTA_CHITTA = "PATTA_CHITTA"
    NATHAM_PATTA = "NATHAM_PATTA"
    A_REGISTER = "A_REGISTER"
    TSLR_EXTRACT = "TSLR_EXTRACT"
    FMB_SKETCH = "FMB_SKETCH"
    PORAMBOKE_CHECK = "PORAMBOKE_CHECK"
    UNKNOWN = "UNKNOWN"


# Exact metric-to-imperial conversion constants (aligned with TN Land Survey standards)
SQM_TO_SQFT = 10.763910416709722
ARE_TO_SQFT = 100.0 * SQM_TO_SQFT          # 1,076.39104 sq.ft
HALF_ARE_SQFT = 50.0 * SQM_TO_SQFT         #   538.19552 sq.ft (standard TN rural Chitta rounding unit)
HECTARE_TO_SQFT = 10000.0 * SQM_TO_SQFT    # 107,639.104 sq.ft
CENT_TO_SQFT = 435.6
ACRE_TO_SQFT = 43560.0
GROUND_TO_SQFT = 2400.0


def _clean(text: Any) -> str:
    if text is None:
        return ""
    s = PDFDeterministicExtractor.repair_displaced_tamil_marks(str(text))
    return re.sub(r"\s+", " ", s).strip()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_half_are_quantized(ares: float) -> bool:
    """True when an Are value sits on a 0.50 Are grid (e.g. 2.00, 2.50, 22.50)."""
    doubled = ares * 2.0
    return math.isclose(doubled, round(doubled), abs_tol=1e-4)


def compute_extent_sqft_and_precision(
    *,
    hectares: Optional[float] = None,
    ares: Optional[float] = None,
    sq_meters: Optional[float] = None,
    extent_sqft: Optional[float] = None,
    extent_raw: str = "",
    record_type: str = RecordType.UNKNOWN,
) -> Dict[str, Any]:
    """Compute canonical ``extent_sqft`` plus the source register's rounding unit.

    Rounding unit policy (Amendment #1):
      - Urban TSLR / Natham (Hectare-Are-Sq.m): 1 sq.m (10.76 sq.ft).
      - Rural Patta/Chitta / A-Register (Hectare-Are without explicit Sq.m):
        0.5 Are (538.20 sq.ft) when the Are value is half-Are quantized (standard
        Tamil Nilam Chitta precision); 1 sq.m (10.76 sq.ft) when explicit finer
        decimal precision (e.g. 2.17 Are) or explicit Sq.m is present.
    """
    rtype = str(record_type or RecordType.UNKNOWN).upper()
    ha = float(hectares) if hectares is not None else None
    ar = float(ares) if ares is not None else None
    sqm = float(sq_meters) if sq_meters is not None else None
    sqft = float(extent_sqft) if extent_sqft is not None else None

    # Parse structured strings from extent_raw if numeric fields not already supplied
    raw = _clean(extent_raw)
    if ha is None and ar is None and sqm is None and sqft is None and raw:
        # Form 1: 3-part Hectare - Are - Sq.m  (e.g. "0 - 17 - 00", "0.17.00", "0 Hec 17 Are 0 Sq.m")
        m3 = re.search(
            r"(?:hec(?:tare)?s?|ஹெக்(?:டேர்)?|ஹெ\.?)?\s*[:\-]?\s*(\d{1,4})\s*[-./,\s]+\s*"
            r"(?:ares?|ஏர்(?:ஸ்)?|ஏ\.?)?\s*[:\-]?\s*(\d{1,3})\s*[-./,\s]+\s*"
            r"(?:sq\.?\s*m(?:eters?|etres?)?|ச\.?\s*மீ\.?)?\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)",
            raw,
            re.I,
        )
        # Explicit labelled forms take precedence over bare hyphenated triplets
        m_lab_ha = re.search(r"(\d+(?:\.\d+)?)\s*(?:hectares?|hec\.?|ha\.?|ஹெக்டேர்|ஹெ\.)", raw, re.I)
        m_lab_ar = re.search(r"(\d+(?:\.\d+)?)\s*(?:ares?|ஏர்ஸ்|ஏர்|ஏ\.)", raw, re.I)
        m_lab_sqm = re.search(r"(\d+(?:\.\d+)?)\s*(?:sq\.?\s*m(?:eters?|etres?)?|sqm|சதுர\s*மீட்டர்|ச\.?\s*மீ\.?)", raw, re.I)
        m_lab_sqft = re.search(r"(\d+(?:,\d+)*(?:\.\d+)?)\s*(?:sq\.?\s*ft\.?|sqft|சதுர\s*அடி|ச\.?\s*அடி)", raw, re.I)
        m_lab_cent = re.search(r"(\d+(?:\.\d+)?)\s*(?:cents?|சென்ட்)", raw, re.I)
        m_lab_acre = re.search(r"(\d+(?:\.\d+)?)\s*(?:acres?|ஏக்கர்)", raw, re.I)

        m_pair_ac_ct = re.search(
            r"(\d+)\s*[-.]\s*(\d{1,2}(?:\.\d+)?)\s*(?:ஏக்கர்\s*[-/]\s*சென்ட்|acres?\s*[-/]\s*cents?|ac\.?\s*[-/]\s*cts?\.?)",
            raw,
            re.I,
        )
        if m_pair_ac_ct:
            sqft = float(m_pair_ac_ct.group(1)) * ACRE_TO_SQFT + float(m_pair_ac_ct.group(2)) * CENT_TO_SQFT
        elif m_lab_ha or m_lab_ar or m_lab_sqm:
            ha = float(m_lab_ha.group(1)) if m_lab_ha else 0.0
            ar = float(m_lab_ar.group(1)) if m_lab_ar else 0.0
            sqm = float(m_lab_sqm.group(1)) if m_lab_sqm else None
        elif m_lab_sqft:
            sqft = float(m_lab_sqft.group(1).replace(",", ""))
        elif m_lab_acre or m_lab_cent:
            ac = float(m_lab_acre.group(1)) if m_lab_acre else 0.0
            ct = float(m_lab_cent.group(1)) if m_lab_cent else 0.0
            sqft = ac * ACRE_TO_SQFT + ct * CENT_TO_SQFT
        elif re.match(r"^\s*\d{1,4}\s*[-:]\s*\d{1,3}(?:\.\d+)?\s*$", raw):
            # 2-part Rural Hectare - Are  (e.g. "0 - 22.50", "0 - 02.00")
            m2 = re.match(r"^\s*(\d{1,4})\s*[-:]\s*(\d{1,3}(?:\.\d+)?)\s*$", raw)
            if m2:
                ha = float(m2.group(1))
                ar = float(m2.group(2))
        elif re.match(r"^\s*\d{1,4}\s*-\s*\d{1,2}\s*-\s*\d{1,2}(?:\.\d+)?\s*$", raw) or re.match(
            r"^\s*\d{1,4}\.\d{1,2}\.\d{1,2}\s*$", raw
        ):
            if m3:
                ha = float(m3.group(1))
                ar = float(m3.group(2))
                sqm = float(m3.group(3))

    # Compute total sq.m and sq.ft
    total_sqm: Optional[float] = None
    if ha is not None or ar is not None or sqm is not None:
        total_sqm = (ha or 0.0) * 10000.0 + (ar or 0.0) * 100.0 + (sqm or 0.0)
        sqft = total_sqm * SQM_TO_SQFT
    elif sqft is not None:
        total_sqm = sqft / SQM_TO_SQFT

    # Determine rounding precision unit of the source register
    is_rural_type = rtype in (RecordType.PATTA_CHITTA, RecordType.A_REGISTER)
    if is_rural_type and sqm is None and (ha is not None or ar is not None):
        if ar is None or _is_half_are_quantized(ar):
            precision_unit_sqft = round(HALF_ARE_SQFT, 4)
            precision_label = "0.5 Are (538.20 sq.ft rural Chitta rounding unit)"
        else:
            precision_unit_sqft = round(SQM_TO_SQFT, 4)
            precision_label = "1 sq.m (10.76 sq.ft)"
    elif rtype in (RecordType.TSLR_EXTRACT, RecordType.NATHAM_PATTA):
        precision_unit_sqft = round(SQM_TO_SQFT, 4)
        precision_label = "1 sq.m (10.76 sq.ft TSLR/Natham register unit)"
    else:
        precision_unit_sqft = round(SQM_TO_SQFT, 4)
        precision_label = "1 sq.m (10.76 sq.ft)"

    return {
        "hectares": ha,
        "ares": ar,
        "sq_meters": sqm,
        "total_sq_meters": round(total_sqm, 4) if total_sqm is not None else None,
        "extent_sqft": round(sqft, 2) if sqft is not None else None,
        "precision_unit_sqft": precision_unit_sqft,
        "precision_label": precision_label,
        "extent_raw": raw or None,
    }


def _extract_pdf_text(pdf_path: str) -> str:
    """Extract Tamil-safe text from a TN revenue PDF using pdfplumber + pypdf fallback."""
    chunks: List[str] = []
    try:
        import pdfplumber  # local import to keep import lightweight

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                try:
                    PDFDeterministicExtractor._fix_tamil_combining_glyph_coords(page)
                except Exception:
                    pass
                txt = page.extract_text() or ""
                if txt:
                    chunks.append(txt)
    except Exception:
        chunks = []

    if not chunks:
        try:
            import pypdf

            reader = pypdf.PdfReader(pdf_path)
            for page in reader.pages:
                txt = page.extract_text() or ""
                if txt:
                    chunks.append(txt)
        except Exception:
            pass

    full = "\n".join(chunks)
    return PDFDeterministicExtractor.repair_displaced_tamil_marks(full)


def _detect_record_type(text: str, hint: str = "") -> str:
    h = str(hint or "").strip().upper()
    if h in (
        RecordType.PATTA_CHITTA,
        RecordType.NATHAM_PATTA,
        RecordType.A_REGISTER,
        RecordType.TSLR_EXTRACT,
        RecordType.FMB_SKETCH,
        RecordType.PORAMBOKE_CHECK,
    ):
        return h
    t = text or ""
    if re.search(r"town\s*survey\s*land\s*register|tslr|நகர\s*நில\s*அளவை|நகரளவை\s*பதிவேடு|டி\.?எஸ்\.?எல்\.?ஆர்", t, re.I):
        return RecordType.TSLR_EXTRACT
    if re.search(r"a[\s-]*register|அ[\s-]*பதிவேடு|அ\s*-\s*பதிவேடு", t, re.I):
        return RecordType.A_REGISTER
    if re.search(r"field\s*measurement\s*book|\bfmb\b|புலப்படம்|புல\s*அளவை\s*வரைபடம்", t, re.I):
        return RecordType.FMB_SKETCH
    if re.search(r"poramboke|government\s*/\s*private|அரசு\s*/\s*தனியார்", t, re.I) and not re.search(r"patta\s*no|பட்டா\s*எண்", t, re.I):
        return RecordType.PORAMBOKE_CHECK
    if re.search(r"natham|நத்தம்", t, re.I) and re.search(r"patta|chitta|பட்டா|சிட்டா|மனைவரி", t, re.I):
        return RecordType.NATHAM_PATTA
    if re.search(r"patta|chitta|பட்டா|சிட்டா|உரிமையாளர்", t, re.I):
        return RecordType.PATTA_CHITTA
    return RecordType.UNKNOWN


def _first_match(text: str, patterns: Tuple[str, ...]) -> str:
    for pat in patterns:
        m = re.search(pat, text, re.I | re.M)
        if m:
            val = _clean(m.group(1))
            if val:
                return val
    return ""


def _parse_pattadar_names_from_text(text: str) -> List[str]:
    """Extract verbatim pattadar/owner names from Tamil/English revenue extract text."""
    names: List[str] = []
    seen = set()

    def _add(raw_name: str) -> None:
        cleaned = _clean(raw_name)
        cleaned = re.sub(r"^\s*\d+\s*[.)\-:]\s*", "", cleaned).strip(" ,;:-")
        # Reject header/label noise
        if not cleaned or len(cleaned) < 2:
            return
        if re.match(r"^(?:name|owner|pattadar|உரிமையாளர்|பெயர்|பட்டாதாரர்|s\.?no|வ\.?எண்)$", cleaned, re.I):
            return
        if cleaned not in seen:
            seen.add(cleaned)
            names.append(cleaned)

    # Pattern 1: Explicit labelled block "Owner Name / Pattadar / உரிமையாளர் பெயர் :"
    for m in re.finditer(
        r"(?:owner(?:'s)?\s*name|present\s*owner|pattadar(?:\s*name)?s?|registered\s*holder|"
        r"உரிமையாளர்\s*பெயர்(?:கள்)?|பட்டாதாரர்\s*பெயர்(?:கள்)?|தற்போதைய\s*உரிமையாளர்)\s*[:\-]\s*([^\n]+)",
        text,
        re.I,
    ):
        line = m.group(1).strip()
        for part in re.split(r"[;|\n]+", line):
            _add(part)

    # Pattern 2: Numbered owner lines following a Pattadar / Owner heading
    blk = re.search(
        r"(?:owner(?:'s)?\s*name|pattadar|உரிமையாளர்\s*பெயர்|பட்டாதாரர்)(?:[^\n]*)\n((?:\s*\d+\s*[.)].+\n?)+)",
        text,
        re.I,
    )
    if blk:
        for line in blk.group(1).splitlines():
            _add(line)

    return names


def parse_revenue_text(
    text: str,
    *,
    record_type_hint: str = "",
    source_file: str = "",
    source_file_sha256: str = "",
    source_channel: str = "OFFLINE_DOCUMENT",
) -> Dict[str, Any]:
    """Deterministically parse Tamil/English text of a TN revenue extract into canonical schema."""
    cleaned_text = PDFDeterministicExtractor.repair_displaced_tamil_marks(text or "")
    rtype = _detect_record_type(cleaned_text, record_type_hint)

    district_raw = _first_match(cleaned_text, (
        r"(?:district|மாவட்டம்)\s*[:\-]\s*([^\n,|]+)",
    ))
    taluk_raw = _first_match(cleaned_text, (
        r"(?:taluk|வட்டம்)\s*[:\-]\s*([^\n,|]+)",
    ))
    village_raw = _first_match(cleaned_text, (
        r"(?:revenue\s*village|village|town|கிராமம்|வருவாய்\s*கிராமம்|நகரம்)\s*[:\-]\s*([^\n,|]+)",
    ))
    ward_raw = _first_match(cleaned_text, (
        r"(?:ward(?:\s*no\.?)?|வார்டு(?:\s*எண்)?)\s*[:\-]\s*([A-Za-z0-9]{1,5})",
    )).upper()
    block_raw = _first_match(cleaned_text, (
        r"(?:block(?:\s*no\.?)?|பிளாக்(?:\s*எண்)?|ப்ளாக்(?:\s*எண்)?)\s*[:\-]\s*([A-Za-z0-9]{1,5})",
    )).upper()
    ts_raw = _first_match(cleaned_text, (
        r"(?:t\.?s\.?l\.?r\.?\s*no\.?|t\.?s\.?\s*no\.?|town\s*survey\s*no\.?|நகர\s*அளவை\s*எண்|டி\.?எஸ்\.?எண்)\s*[:\-]\s*([0-9]{1,5}(?:\s*/\s*[0-9A-Za-z]{1,6})?)",
    ))
    survey_raw = _first_match(cleaned_text, (
        r"(?:survey\s*no\.?|s\.?f\.?\s*no\.?|புல\s*எண்|சர்வே\s*எண்)\s*[:\-]\s*([0-9]{1,5}(?:\s*/\s*[0-9A-Za-z\-]{1,6})?)",
    ))
    subdiv_raw = _first_match(cleaned_text, (
        r"(?:sub[\s-]*division(?:\s*no\.?)?|உட்பிரிவு(?:\s*எண்)?)\s*[:\-]\s*([0-9A-Za-z\-]{1,8})",
    )).upper()
    if subdiv_raw in ("-", "0", "NIL", "NONE"):
        subdiv_raw = ""

    # Split "173/2H" if survey_raw already contains slash
    survey_no, sub_from_s = survey_raw, ""
    if "/" in survey_raw:
        parts = [p.strip() for p in survey_raw.split("/", 1)]
        survey_no, sub_from_s = parts[0], parts[1].upper()
    subdivision_no = subdiv_raw or sub_from_s

    ts_no, ts_sub = ts_raw, ""
    if "/" in ts_raw:
        parts = [p.strip() for p in ts_raw.split("/", 1)]
        ts_no, ts_sub = parts[0], parts[1].upper()

    patta_no = _first_match(cleaned_text, (
        r"(?:patta\s*no\.?|பட்டா\s*எண்)\s*[:\-]\s*([0-9]{1,8})",
    ))
    old_survey_raw = _first_match(cleaned_text, (
        r"(?:old\s*survey\s*(?:no\.?|nos\.?)|correlated\s*old\s*survey|பழைய\s*(?:புல|சர்வே)\s*எண்)\s*[:\-]\s*([^\n]+)",
    ))
    old_surveys: List[str] = []
    if old_survey_raw:
        for m in re.finditer(r"\b(\d{1,5}(?:\s*/\s*[0-9A-Za-z]{1,6})?)\b", old_survey_raw):
            val = re.sub(r"\s+", "", m.group(1)).upper()
            if val not in old_surveys:
                old_surveys.append(val)

    land_class = _first_match(cleaned_text, (
        r"(?:land\s*(?:type|classification)|classification|வகைப்பாடு|நில\s*வகைப்பாடு|நிலத்தின்\s*வகை)\s*[:\-]\s*([^\n|]+)",
    ))
    remarks = _first_match(cleaned_text, (
        r"(?:remarks|குறிப்பு(?:ரை)?)\s*[:\-]\s*([^\n]+)",
    ))
    extent_raw = _first_match(cleaned_text, (
        r"(?:extent|area|total\s*area|விஸ்தீரணம்|விஸ்தீர்ணம்|பரப்பளவு|மொத்த\s*பரப்பு)\s*[:\-]\s*([^\n]+)",
    ))
    poramboke_status = _first_match(cleaned_text, (
        r"(?:govt\s*/\s*private|government\s*/\s*private|land\s*status|அரசு\s*/\s*தனியார்)\s*[:\-]\s*([^\n]+)",
    ))

    pattadars = _parse_pattadar_names_from_text(cleaned_text)

    raw_dict: Dict[str, Any] = {
        "record_type": rtype,
        "source_channel": source_channel,
        "source_file": source_file or None,
        "source_file_sha256": source_file_sha256 or None,
        "district": district_raw,
        "taluk": taluk_raw,
        "village_or_town": village_raw,
        "ward": ward_raw,
        "block": block_raw,
        "ts_no": ts_no,
        "ts_subdivision": ts_sub,
        "survey_no": survey_no,
        "subdivision_no": subdivision_no,
        "patta_no": patta_no or None,
        "old_survey_numbers": old_surveys,
        "pattadars": pattadars,
        "land_classification": land_class or None,
        "poramboke_status": poramboke_status or None,
        "remarks": remarks or None,
        "extent_raw": extent_raw,
    }
    return normalize_revenue_record(raw_dict)


def _parse_tngis_extent_fields(detail: Dict[str, Any]) -> Dict[str, Any]:
    """Extract Hectare / Are / Sq.m fields from live TNGIS land_detail or UaregData dicts."""
    ha = None
    ar = None
    sqm = None
    ext_raw = ""
    for k in ("hectare", "hectares", "hec", "totExtentHec", "extentHec", "areaHec", "Hectare", "Hectares"):
        if detail.get(k) not in (None, "", "-"):
            try:
                ha = float(detail[k])
                break
            except (TypeError, ValueError):
                pass
    for k in ("are", "ares", "totExtentAre", "extentAre", "areaAre", "Ares", "Are"):
        if detail.get(k) not in (None, "", "-"):
            try:
                ar = float(detail[k])
                break
            except (TypeError, ValueError):
                pass
    for k in ("sqmeter", "sqmeters", "sq_meters", "sqm", "Sqm", "SqMeter", "sqMetre"):
        if detail.get(k) not in (None, "", "-"):
            try:
                sqm = float(detail[k])
                break
            except (TypeError, ValueError):
                pass
    for k in ("extent", "totExtent", "totalExtent", "Extent", "Area", "area", "hectareAres"):
        if detail.get(k) not in (None, "", "-"):
            ext_raw = _clean(detail[k])
            break
    return {"hectares": ha, "ares": ar, "sq_meters": sqm, "extent_raw": ext_raw}


def parse_tngis_rural_ownership_json(
    payload: Dict[str, Any],
    *,
    location_hint: Optional[Dict[str, Any]] = None,
    source_file: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse live TNGIS ``/land/ownership-details`` JSON into a canonical Engine R record.

    Calibrated against live ``scripts.js?v=1.3`` (``populateInfoPanel`` rural branch):
      - ``success == 1`` with ``data.land_detail`` and ``data.ownership_detail``
        (list of ``{Owner, Relative, Relation}``).
      - ``land_detail`` carries ``govtPriEng`` / ``govtPriTamil``, ``pattaNo``,
        ``surveyNo``, ``subdivNo``, ``osurveyNo``.
      - ``rate_limited === true`` or ``success != 1`` maps to ``record_found = False``
        with ``portal_error`` populated.
    """
    hint = location_hint or {}
    if payload.get("rate_limited") is True:
        return normalize_revenue_record(
            {
                "record_type": RecordType.PATTA_CHITTA,
                "source_channel": "TNGIS_GI_VIEWER",
                "source_file": source_file,
                "record_found": False,
                "portal_error": f"RATE_LIMITED: {_clean(payload.get('message') or 'TNGIS rate limit reached')}",
                **hint,
            }
        )

    data = payload.get("data")
    if str(payload.get("success")) != "1" or not isinstance(data, dict) or not data.get("land_detail"):
        msg = _clean(payload.get("message") or (data if isinstance(data, str) else "Record not found"))
        return normalize_revenue_record(
            {
                "record_type": RecordType.PATTA_CHITTA,
                "source_channel": "TNGIS_GI_VIEWER",
                "source_file": source_file,
                "record_found": False,
                "portal_error": msg or None,
                **hint,
            }
        )

    ld = data.get("land_detail") or {}
    owners_raw = data.get("ownership_detail") or []
    pattadars: List[str] = []
    if isinstance(owners_raw, list):
        for o in owners_raw:
            if isinstance(o, dict):
                nm = _clean(o.get("Owner") or o.get("owner") or o.get("ownerName") or "")
                if nm and nm != "-" and nm not in pattadars:
                    pattadars.append(nm)
            elif isinstance(o, str) and _clean(o):
                nm = _clean(o)
                if nm not in pattadars:
                    pattadars.append(nm)

    govt_pri_raw = {
        "govtPriEng": _clean(ld.get("govtPriEng") or "") or None,
        "govtPriTamil": _clean(ld.get("govtPriTamil") or "") or None,
    }
    poramboke_status = None
    land_cls = _clean(
        ld.get("landTypeEng")
        or ld.get("landType")
        or ld.get("classification")
        or ld.get("landClass")
        or ""
    )

    is_natham = bool(re.search(r"natham|நத்தம்", land_cls, re.I))
    rtype = RecordType.NATHAM_PATTA if is_natham else RecordType.PATTA_CHITTA
    ext_fields = _parse_tngis_extent_fields(ld)

    old_surv = _clean(ld.get("osurveyNo") or "")
    old_surveys = [old_surv] if old_surv and old_surv not in ("-", "0", "NIL") else []

    raw_dict: Dict[str, Any] = {
        "record_type": rtype,
        "source_channel": "TNGIS_GI_VIEWER",
        "source_file": source_file,
        "fixture_provenance": payload.get("fixture_provenance"),
        "district": _clean(ld.get("districtName") or ld.get("District") or hint.get("district") or ""),
        "taluk": _clean(ld.get("talukName") or ld.get("Taluk") or hint.get("taluk") or ""),
        "village_or_town": _clean(ld.get("villageName") or ld.get("villName") or ld.get("Village") or hint.get("village_or_town") or ""),
        "survey_no": _clean(ld.get("surveyNo") or hint.get("survey_no") or ""),
        "subdivision_no": _clean(ld.get("subdivNo") or hint.get("subdivision_no") or ""),
        "patta_no": _clean(ld.get("pattaNo") or ""),
        "old_survey_numbers": old_surveys,
        "pattadars": pattadars,
        "land_classification": land_cls or None,
        "poramboke_status": poramboke_status,
        "govt_pri_raw": govt_pri_raw,
        "remarks": _clean(ld.get("remarks") or ld.get("Remarks") or ""),
        "geometry": payload.get("geometry"),
        "spatial_overlays": payload.get("spatial_overlays"),
        "record_found": True,
        **ext_fields,
    }
    return normalize_revenue_record(raw_dict)


def parse_tngis_urban_tslr_json(
    payload: Dict[str, Any],
    *,
    location_hint: Optional[Dict[str, Any]] = None,
    source_file: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse live TNGIS ``/land/urban-ownership-details`` JSON into a canonical Engine R record.

    Calibrated against live ``scripts.js?v=1.3`` (``populateInfoPanel`` urban branch):
      - ``success == 1`` with ``data.UaregData`` and ``data.UchittaNatham.owner``
        (bracketed comma-separated string such as ``"[Owner1, Owner2]"``).
      - ``data == "Land Detail is Not Found"`` or ``success != 1`` maps to
        ``record_found = False``.
    """
    hint = location_hint or {}
    if payload.get("rate_limited") is True:
        return normalize_revenue_record(
            {
                "record_type": RecordType.TSLR_EXTRACT,
                "source_channel": "TNGIS_GI_VIEWER",
                "source_file": source_file,
                "record_found": False,
                "portal_error": f"RATE_LIMITED: {_clean(payload.get('message') or 'TNGIS rate limit reached')}",
                **hint,
            }
        )

    data = payload.get("data")
    if (
        str(payload.get("success")) != "1"
        or not isinstance(data, dict)
        or not isinstance(data.get("UaregData"), dict)
    ):
        msg = _clean(data if isinstance(data, str) else (payload.get("message") or "Land Detail is Not Found"))
        return normalize_revenue_record(
            {
                "record_type": RecordType.TSLR_EXTRACT,
                "source_channel": "TNGIS_GI_VIEWER",
                "source_file": source_file,
                "record_found": False,
                "portal_error": msg or None,
                **hint,
            }
        )

    uareg = data.get("UaregData") or {}
    uchitta = data.get("UchittaNatham") if isinstance(data.get("UchittaNatham"), dict) else {}
    raw_owner_str = _clean(uchitta.get("owner") or "")
    pattadars: List[str] = []
    if raw_owner_str and raw_owner_str != "-":
        cleaned_owners = re.sub(r"[\[\]]", "", raw_owner_str)
        for part in cleaned_owners.split(","):
            nm = _clean(part)
            if nm and nm != "-" and nm not in pattadars:
                pattadars.append(nm)

    govt_pri_raw = {
        "govtPriEng": _clean(uareg.get("govtPriEng") or "") or None,
        "govtPriTamil": _clean(uareg.get("govtPriTamil") or "") or None,
    }
    poramboke_status = None
    land_cls = _clean(
        uareg.get("LandType")
        or uareg.get("LandClassification")
        or uareg.get("HowTheHoldingIsUtilised")
        or ""
    )

    ext_fields = _parse_tngis_extent_fields(uareg)
    old_surv = _clean(uareg.get("OldSurveyNo") or uareg.get("oldSurveyNo") or uareg.get("OSurveyNo") or "")
    old_surveys = [x.strip() for x in re.split(r"[,;]+", old_surv) if x.strip() and x.strip() not in ("-", "0", "NIL")]

    ward_raw = _clean(uareg.get("Ward") or hint.get("ward") or "")
    from revenue_identity_resolver import extract_tngis_ward_letters, extract_tngis_ward_village
    ward_letters = extract_tngis_ward_letters(ward_raw) or ward_raw
    village_from_ward = extract_tngis_ward_village(ward_raw)
    town_val = _clean(uareg.get("Town") or hint.get("village_or_town") or village_from_ward or "")

    raw_block = _clean(uareg.get("Block") or hint.get("block") or "")
    block_val = raw_block.lstrip("0") or raw_block

    raw_dict: Dict[str, Any] = {
        "record_type": RecordType.TSLR_EXTRACT,
        "tenure_regime": TenureRegime.URBAN_TSLR,
        "source_channel": "TNGIS_GI_VIEWER",
        "source_file": source_file,
        "fixture_provenance": payload.get("fixture_provenance"),
        "district": _clean(uareg.get("District") or hint.get("district") or ""),
        "taluk": _clean(uareg.get("Taluk") or hint.get("taluk") or ""),
        "village_or_town": village_from_ward or town_val,
        "ward": ward_letters,
        "block": block_val,
        "ts_no": _clean(uareg.get("SurveyNo") or hint.get("ts_no") or ""),
        "ts_subdivision": _clean(uareg.get("SubDivNo") or hint.get("ts_subdivision") or ""),
        "patta_no": _clean(uareg.get("PattaNo") or uchitta.get("pattaNo") or ""),
        "old_survey_numbers": old_surveys,
        "pattadars": pattadars,
        "land_classification": land_cls or None,
        "poramboke_status": poramboke_status,
        "govt_pri_raw": govt_pri_raw,
        "remarks": _clean(uareg.get("Remarks") or uareg.get("Street") or ""),
        "geometry": payload.get("geometry"),
        "spatial_overlays": payload.get("spatial_overlays"),
        "record_found": True,
        **ext_fields,
    }
    return normalize_revenue_record(raw_dict)


def normalize_revenue_record(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize any parsed PDF dict, offline JSON fixture, or live TNGIS portal JSON into canonical schema."""
    d = dict(raw or {})
    # Auto-detect live TNGIS GI Viewer response envelopes
    if isinstance(d.get("data"), dict) and "UaregData" in d["data"]:
        return parse_tngis_urban_tslr_json(d, source_file=d.get("source_file"))
    if isinstance(d.get("data"), dict) and "land_detail" in d["data"]:
        return parse_tngis_rural_ownership_json(d, source_file=d.get("source_file"))
    if d.get("rate_limited") is True and "record_type" not in d:
        return parse_tngis_rural_ownership_json(d, source_file=d.get("source_file"))
    if isinstance(d.get("data"), str) and "not found" in d["data"].lower() and "success" in d and "record_type" not in d:
        return parse_tngis_urban_tslr_json(d, source_file=d.get("source_file"))

    rtype = str(d.get("record_type") or RecordType.UNKNOWN).strip().upper()
    if rtype not in (
        RecordType.PATTA_CHITTA,
        RecordType.NATHAM_PATTA,
        RecordType.A_REGISTER,
        RecordType.TSLR_EXTRACT,
        RecordType.FMB_SKETCH,
        RecordType.PORAMBOKE_CHECK,
    ):
        rtype = RecordType.UNKNOWN

    raw_dist = _clean(d.get("district") or d.get("revenue_district") or "")
    rev_dist = registration_to_revenue_district(raw_dist) or (raw_dist or None)
    taluk = _clean(d.get("taluk") or "")
    taluk = re.sub(r"\s*\b(?:taluk|வட்டம்)\b\s*$", "", taluk, flags=re.I).strip(" ,.-")

    raw_vil = _clean(d.get("village_or_town") or d.get("village") or d.get("town") or "")
    village_or_town, ward_from_vil = normalize_village_or_town_name(raw_vil)

    ward = _clean(d.get("ward") or ward_from_vil or "").upper()
    block = _clean(d.get("block") or "").upper()
    ts_no = _clean(d.get("ts_no") or "").upper()
    ts_sub = _clean(d.get("ts_subdivision") or "").upper()
    if "/" in ts_no and not ts_sub:
        ts_no, ts_sub = [x.strip() for x in ts_no.split("/", 1)]
    if ts_sub in ("0", "-", "NIL", "NONE"):
        ts_sub = ""

    survey_no = _clean(d.get("survey_no") or "").upper()
    subdiv_no = _clean(d.get("subdivision_no") or "").upper()
    if "/" in survey_no and not subdiv_no:
        survey_no, subdiv_no = [x.strip() for x in survey_no.split("/", 1)]
    if subdiv_no in ("-", "NIL", "NONE"):
        subdiv_no = ""

    # Determine tenure regime of the record itself
    regime = str(d.get("tenure_regime") or "").strip().upper()
    if not regime:
        if rtype == RecordType.TSLR_EXTRACT or (ward and (block or ts_no)):
            regime = TenureRegime.URBAN_TSLR
        elif rtype == RecordType.NATHAM_PATTA or re.search(r"natham|நத்தம்", str(d.get("land_classification") or ""), re.I):
            regime = TenureRegime.GRAMA_NATHAM
        elif survey_no:
            regime = TenureRegime.RURAL_RYOTWARI
        else:
            regime = TenureRegime.UNKNOWN

    # Normalize pattadars verbatim (Tamil combining-mark repaired, never transliterated)
    raw_pattadars = d.get("pattadars") or d.get("owners") or []
    if isinstance(raw_pattadars, str):
        raw_pattadars = [x.strip() for x in re.split(r"[;|\n]+", raw_pattadars) if x.strip()]
    pattadars: List[str] = []
    for p in raw_pattadars:
        if isinstance(p, dict):
            nm = _clean(p.get("name") or p.get("owner_name") or "")
        else:
            nm = _clean(p)
        if nm and nm not in pattadars:
            pattadars.append(nm)

    # Old survey numbers normalization
    raw_old = d.get("old_survey_numbers") or d.get("correlated_old_surveys") or []
    if isinstance(raw_old, str):
        raw_old = [x.strip() for x in re.split(r"[,;]+", raw_old) if x.strip()]
    old_surveys: List[str] = []
    for item in raw_old:
        if isinstance(item, dict):
            s = _clean(item.get("survey_no") or "")
            sb = _clean(item.get("subdivision_no") or "").upper()
            val = f"{s}/{sb}" if (s and sb) else s
        else:
            val = re.sub(r"\s+", "", _clean(item)).upper()
        if val and val not in old_surveys:
            old_surveys.append(val)

    # Extent + precision unit
    ext_block = compute_extent_sqft_and_precision(
        hectares=d.get("hectares"),
        ares=d.get("ares"),
        sq_meters=d.get("sq_meters"),
        extent_sqft=d.get("extent_sqft"),
        extent_raw=str(d.get("extent_raw") or ""),
        record_type=rtype,
    )

    return {
        "schema_version": "1.0",
        "record_type": rtype,
        "tenure_regime": regime,
        "source_channel": str(d.get("source_channel") or "OFFLINE_JSON"),
        "source_file": d.get("source_file"),
        "source_file_sha256": d.get("source_file_sha256"),
        "fixture_provenance": d.get("fixture_provenance"),
        "location": {
            "revenue_district": rev_dist,
            "taluk": taluk or None,
            "village_or_town": village_or_town or None,
        },
        "urban_tslr": {
            "ward": ward or None,
            "block": block or None,
            "ts_no": ts_no or None,
            "ts_subdivision": ts_sub or None,
        },
        "rural_or_natham": {
            "survey_no": survey_no or None,
            "subdivision_no": subdiv_no or None,
        },
        "patta_no": _clean(d.get("patta_no") or "") or None,
        "old_survey_numbers": old_surveys,
        "pattadars": pattadars,
        "land_classification": _clean(d.get("land_classification") or "") or None,
        "poramboke_status": _clean(d.get("poramboke_status") or "") or None,
        "govt_pri_raw": d.get("govt_pri_raw"),
        "govt_pri_mapping_status": (
            "UNVERIFIED_MEANING_NOT_USED_FOR_ALERTS" if d.get("govt_pri_raw") else None
        ),
        "remarks": _clean(d.get("remarks") or "") or None,
        "extent": ext_block,
        "geometry": d.get("geometry"),  # Optional offline polygon / FMB measurements
        "spatial_overlays": d.get("spatial_overlays"),  # Optional TNGIS waterbody/forest/road flags
        "basemap_raster_path": d.get("basemap_raster_path"),  # G1-gated raster basemap path if any
        "record_found": bool(d.get("record_found", True)),
        "portal_error": d.get("portal_error"),
    }


def parse_revenue_file(
    path: str,
    *,
    record_type_hint: str = "",
) -> List[Dict[str, Any]]:
    """Parse a local revenue PDF, TXT, or JSON file into a list of canonical revenue records."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Revenue file not found: {abs_path}")
    sha = _sha256_file(abs_path)
    ext = os.path.splitext(abs_path)[1].lower()

    if ext == ".json":
        with open(abs_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        items = data.get("records", [data]) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rec = dict(item)
            rec.setdefault("source_file", os.path.basename(abs_path))
            rec.setdefault("source_file_sha256", sha)
            rec.setdefault("source_channel", "OFFLINE_JSON")
            if record_type_hint and not rec.get("record_type"):
                rec["record_type"] = record_type_hint
            out.append(normalize_revenue_record(rec))
        return out

    if ext == ".pdf":
        if record_type_hint.strip().upper() in ("", RecordType.TSLR_EXTRACT):
            try:
                from nilam_tslr_parse import parse_nilam_tslr_pdf

                tslr = parse_nilam_tslr_pdf(abs_path)
            except Exception:
                tslr = {"ok": False}
            if tslr.get("ok") and tslr.get("records"):
                for rec in tslr["records"]:
                    rec["source_file_sha256"] = sha
                return list(tslr["records"])
        text = _extract_pdf_text(abs_path)
        return [parse_revenue_text(
            text,
            record_type_hint=record_type_hint,
            source_file=os.path.basename(abs_path),
            source_file_sha256=sha,
            source_channel="OFFLINE_PDF",
        )]

    with open(abs_path, "r", encoding="utf-8", errors="replace") as fp:
        text = fp.read()
    return [parse_revenue_text(
        text,
        record_type_hint=record_type_hint,
        source_file=os.path.basename(abs_path),
        source_file_sha256=sha,
        source_channel="OFFLINE_TEXT",
    )]


class PattaDocumentParser:
    """Namespace wrapper mirroring Engine A/B/C class conventions."""

    parse_file = staticmethod(parse_revenue_file)
    parse_text = staticmethod(parse_revenue_text)
    normalize = staticmethod(normalize_revenue_record)
    compute_extent = staticmethod(compute_extent_sqft_and_precision)
