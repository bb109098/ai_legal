"""Deterministic Tamil Nadu Revenue Identity Resolver (Engine R — Phase 1A).

Bridges TNREGINET deed / SRO registration metadata into canonical Tamil Nadu
Revenue Department lookup keys across all 4 TN land tenure regimes:

  1. RURAL_RYOTWARI           — District -> Taluk -> Revenue Village -> S.F.No / Sub-div
  2. GRAMA_NATHAM             — District -> Taluk -> Revenue Village -> Natham S.No / Sub-div
  3. URBAN_TSLR               — District -> Taluk -> Town -> Ward -> Block -> T.S.No / Sub-div
  4. TRANSITIONAL_SEMI_URBAN  — Annexed rural village / town where deeds cite both rural S.F.No
                                and urban TSLR (or rural S.F.No inside a municipal corporation/town)

Design invariants:
  - Zero LLM, zero network calls.
  - Reuses ``engines/sro_official_names.py``, ``engines/engine_b/tslr_urban_parser.py``,
    ``engines/engine_b/ec_survey_hierarchy.py``, and ``PDFDeterministicExtractor``.
  - Never guesses a missing taluk or resolves across namesake villages in different taluks.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
_REPO_ROOT = os.path.dirname(_ENGINES)
for _p in (_ENGINES, os.path.join(_ENGINES, "engine_b"), os.path.join(_ENGINES, "engine_c")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sro_official_names import official_district_name, official_sro_short  # noqa: E402
from tslr_urban_parser import TSLRUrbanParser  # noqa: E402
from ec_survey_hierarchy import parent_survey_levels  # noqa: E402
from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402


class TenureRegime:
    RURAL_RYOTWARI = "RURAL_RYOTWARI"
    GRAMA_NATHAM = "GRAMA_NATHAM"
    URBAN_TSLR = "URBAN_TSLR"
    TRANSITIONAL_SEMI_URBAN = "TRANSITIONAL_SEMI_URBAN"
    UNKNOWN = "UNKNOWN"


class ParcelScopeExpectation:
    INDIVIDUAL_PARCEL = "INDIVIDUAL_PARCEL"
    LAYOUT_PLOT_PARENT_SURVEY = "LAYOUT_PLOT_PARENT_SURVEY"
    APARTMENT_UDS_JOINT_PATTA = "APARTMENT_UDS_JOINT_PATTA"


# Official 38 Revenue Districts of Tamil Nadu (canonical Gazette English spellings).
OFFICIAL_TN_REVENUE_DISTRICTS: Tuple[str, ...] = (
    "Ariyalur", "Chengalpattu", "Chennai", "Coimbatore", "Cuddalore",
    "Dharmapuri", "Dindigul", "Erode", "Kallakurichi", "Kanchipuram",
    "Kanniyakumari", "Karur", "Krishnagiri", "Madurai", "Mayiladuthurai",
    "Nagapattinam", "Namakkal", "Nilgiris", "Perambalur", "Pudukkottai",
    "Ramanathapuram", "Ranipet", "Salem", "Sivagangai", "Tenkasi",
    "Thanjavur", "Theni", "Thoothukudi", "Tiruchirappalli", "Tirunelveli",
    "Tirupathur", "Tiruppur", "Tiruvallur", "Tiruvannamalai", "Tiruvarur",
    "Vellore", "Viluppuram", "Virudhunagar",
)

# Registration-District / sub-zone aliases -> Official Revenue District.
# TNREGINET divides large districts into multiple Registration Districts
# (e.g., Chennai South, Palayamkottai, Karaikudi, Marthandam, Gobichettipalayam,
# Chidambaram, Pattukkottai, Cheyyar, Tindivanam) which do NOT exist as Revenue Districts.
_REG_TO_REV_DISTRICT: Dict[str, str] = {
    "chennaicentral": "Chennai",
    "chennainorth": "Chennai",
    "chennaisouth": "Chennai",
    "saidapet": "Chennai",
    "tambaram": "Chengalpattu",
    "chengleput": "Chengalpattu",
    "chengalpattu": "Chengalpattu",
    "kancheepuram": "Kanchipuram",
    "kanchipuram": "Kanchipuram",
    "trichy": "Tiruchirappalli",
    "trichi": "Tiruchirappalli",
    "tiruchirapalli": "Tiruchirappalli",
    "tiruchirappalli": "Tiruchirappalli",
    "srirangam": "Tiruchirappalli",
    "palayamkottai": "Tirunelveli",
    "palayankottai": "Tirunelveli",
    "thirunelveli": "Tirunelveli",
    "tirunelveli": "Tirunelveli",
    "tuticorin": "Thoothukudi",
    "thoothukudi": "Thoothukudi",
    "marthandam": "Kanniyakumari",
    "nagercoil": "Kanniyakumari",
    "kaniyakumari": "Kanniyakumari",
    "kanniyakumari": "Kanniyakumari",
    "kanyakumari": "Kanniyakumari",
    "karaikudi": "Sivagangai",
    "karakudi": "Sivagangai",
    "sivaganga": "Sivagangai",
    "sivagangai": "Sivagangai",
    "maduraisouth": "Madurai",
    "madurainorth": "Madurai",
    "madurai": "Madurai",
    "dindugal": "Dindigul",
    "dindigul": "Dindigul",
    "palani": "Dindigul",
    "periayakulam": "Theni",
    "periyakulam": "Theni",
    "theni": "Theni",
    "tanjore": "Thanjavur",
    "thanjavur": "Thanjavur",
    "kumbakonam": "Thanjavur",
    "pattukkottai": "Thanjavur",
    "pattukottai": "Thanjavur",
    "nagapatinam": "Nagapattinam",
    "nagapattinam": "Nagapattinam",
    "mayiladuthurai": "Mayiladuthurai",
    "maiyaladuthurai": "Mayiladuthurai",
    "chidambaram": "Cuddalore",
    "virudhachalam": "Cuddalore",
    "vriddhachalam": "Cuddalore",
    "cuddalore": "Cuddalore",
    "tindivanam": "Viluppuram",
    "dindivanam": "Viluppuram",
    "villupuram": "Viluppuram",
    "viluppuram": "Viluppuram",
    "kallakurichi": "Kallakurichi",
    "cheyyar": "Tiruvannamalai",
    "tiruvannamalai": "Tiruvannamalai",
    "thiruvannamalai": "Tiruvannamalai",
    "arakkonam": "Ranipet",
    "arakonam": "Ranipet",
    "ranipet": "Ranipet",
    "vellore": "Vellore",
    "tirupattur": "Tirupathur",
    "tirupathur": "Tirupathur",
    "krishnagiri": "Krishnagiri",
    "dharmapuri": "Dharmapuri",
    "salemwest": "Salem",
    "salemeast": "Salem",
    "salem": "Salem",
    "namakkal": "Namakkal",
    "erode": "Erode",
    "gobichettipalayam": "Erode",
    "tirupur": "Tiruppur",
    "tiruppur": "Tiruppur",
    "coimbatore": "Coimbatore",
    "cbe": "Coimbatore",
    "pollachi": "Coimbatore",
    "ooty": "Nilgiris",
    "udhagamandalam": "Nilgiris",
    "thenilgiris": "Nilgiris",
    "nilgiris": "Nilgiris",
    "karur": "Karur",
    "perambalur": "Perambalur",
    "ariyalur": "Ariyalur",
    "pudukottai": "Pudukkottai",
    "pudukkottai": "Pudukkottai",
    "ramanathapuram": "Ramanathapuram",
    "ramnad": "Ramanathapuram",
    "virudhunagar": "Virudhunagar",
    "tenkasi": "Tenkasi",
    "thiruvarur": "Tiruvarur",
    "tiruvarur": "Tiruvarur",
    "thiruvalur": "Tiruvallur",
    "tiruvallur": "Tiruvallur",
    "thiruvallur": "Tiruvallur",
    # Tamil-script district names (common forms)
    "திருச்சிராப்பள்ளி": "Tiruchirappalli",
    "திருச்சி": "Tiruchirappalli",
    "சென்னை": "Chennai",
    "செங்கல்பட்டு": "Chengalpattu",
    "காஞ்சிபுரம்": "Kanchipuram",
    "கோயம்புத்தூர்": "Coimbatore",
    "கோவை": "Coimbatore",
    "மதுரை": "Madurai",
    "சேலம்": "Salem",
    "தஞ்சாவூர்": "Thanjavur",
    "திருநெல்வேலி": "Tirunelveli",
    "தூத்துக்குடி": "Thoothukudi",
    "ஈரோடு": "Erode",
    "வேலூர்": "Vellore",
    "திருவள்ளூர்": "Tiruvallur",
    "திருப்பூர்": "Tiruppur",
    "திண்டுக்கல்": "Dindigul",
    "கன்னியாகுமரி": "Kanniyakumari",
    "நாகப்பட்டினம்": "Nagapattinam",
    "கடலூர்": "Cuddalore",
    "விழுப்புரம்": "Viluppuram",
    "புதுக்கோட்டை": "Pudukkottai",
    "சிவகங்கை": "Sivagangai",
    "கரூர்": "Karur",
    "நாமக்கல்": "Namakkal",
    "தர்மபுரி": "Dharmapuri",
    "கிருஷ்ணகிரி": "Krishnagiri",
    "ராமநாதபுரம்": "Ramanathapuram",
    "விருதுநகர்": "Virudhunagar",
    "தேனி": "Theni",
    "அரியலூர்": "Ariyalur",
    "பெரம்பலூர்": "Perambalur",
    "திருவாரூர்": "Tiruvarur",
    "திருவண்ணாமலை": "Tiruvannamalai",
    "நீலகிரி": "Nilgiris",
    "கள்ளக்குறிச்சி": "Kallakurichi",
    "ராணிப்பேட்டை": "Ranipet",
    "திருப்பத்தூர்": "Tirupathur",
    "தென்காசி": "Tenkasi",
    "மயிலாடுதுறை": "Mayiladuthurai",
}

_OFFICIAL_DISTRICT_KEY_SET = {
    re.sub(r"[^a-z]+", "", d.lower()): d for d in OFFICIAL_TN_REVENUE_DISTRICTS
}

# Tamil-to-English common revenue taluk/town hints (strictly normalization, never guessing)
_WARD_PAREN_RE = re.compile(
    r"^\s*Ward\s*[-]?\s*([A-Za-z0-9]{1,4})\s*\(([^)]+)\)\s*$",
    re.I,
)
_TRAILING_ADMIN_SUFFIX_RE = re.compile(
    r"\s*\b(?:Revenue\s+Village|Village|Town|Municipality|Corporation|Taluk|Tk\.?|Dt\.?|District|"
    r"வடக்கு|தெற்கு|கிழக்கு|மேற்கு|கிராமம்|நகராட்சி|மாநகராட்சி|வட்டம்|மாவட்டம்)\b\s*$",
    re.I,
)
_NATHAM_MARKER_RE = re.compile(
    r"(?:grama\s*natham|natham\s*(?:patta|s\.?no|survey|house|site|poramboke|settlement)?|"
    r"கிராம\s*நத்தம்|நத்தம்\s*(?:பட்டா|சர்வே|மனை|புறம்போக்கு|நிலவரி)?)",
    re.I,
)
_PATTA_NO_RE = re.compile(
    r"(?:(?:joint\s+|new\s+|old\s+|natham\s+)?patta\s*(?:no\.?|number|#)?\s*[:\-.]?\s*|"
    r"(?:கூட்டு\s*|புதிய\s*|பழைய\s*|நத்தம்\s*)?பட்டா\s*(?:எண்|நெ\.?|நம்பர்)?\s*[:\-.]?\s*)"
    r"([0-9]{1,8}(?:\s*[,/&]\s*[0-9]{1,8})*)",
    re.I,
)
_OLD_SURVEY_RE = re.compile(
    r"(?:old\s*(?:s\.?f\.?|s\.?|r\.?s\.?|survey)\s*(?:no\.?|nos\.?|number)?|"
    r"பழைய\s*(?:ச\.?எண்|சர்வே|புல|கசப்பு)\s*(?:எண்|நெ\.?|நம்பர்)?)\s*[:\-.]?\s*"
    r"([0-9]{1,5}(?:\s*/\s*[0-9A-Za-z]{1,6})?(?:\s*(?:,|&|and|மற்றும்)\s*[0-9]{1,5}(?:\s*/\s*[0-9A-Za-z]{1,6})?)*)",
    re.I,
)
_SURVEY_TOKEN_RE = re.compile(
    r"\b([0-9]{1,5})\s*(?:/\s*([0-9A-Za-z]{1,6}))?\b"
)


def _clean_text(text: Any) -> str:
    if text is None:
        return ""
    s = PDFDeterministicExtractor.repair_displaced_tamil_marks(str(text))
    return re.sub(r"\s+", " ", s).strip()


def _ascii_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def registration_to_revenue_district(raw_district: str, sro_name: str = "") -> Optional[str]:
    """Map a TNREGINET registration district / SRO name to an official TN Revenue District.

    Returns ``None`` if no deterministic match exists (never guesses).
    """
    candidates: List[str] = []
    if raw_district:
        candidates.append(_clean_text(raw_district))
        expanded = official_district_name(raw_district)
        if expanded:
            candidates.append(expanded)
    if sro_name:
        s_short = official_sro_short(sro_name)
        if s_short:
            candidates.append(s_short)
            # First word of "Tiruchirappalli Joint I" -> "Tiruchirappalli"
            first_tok = re.split(r"\s+(?:Joint|Sub|North|South|East|West|Central)\b", s_short, maxsplit=1, flags=re.I)[0].strip()
            if first_tok:
                candidates.append(first_tok)

    for cand in candidates:
        if not cand:
            continue
        # Direct Tamil-script lookup
        if cand in _REG_TO_REV_DISTRICT:
            return _REG_TO_REV_DISTRICT[cand]
        for tamil_k, rev_d in _REG_TO_REV_DISTRICT.items():
            if any("\u0B80" <= ch <= "\u0BFF" for ch in tamil_k) and tamil_k in cand:
                return rev_d
        # Strip trailing "District" / "Registration District"
        stripped = re.sub(r"\b(?:registration\s+)?district\b", "", cand, flags=re.I).strip()
        k = _ascii_key(stripped)
        if k in _REG_TO_REV_DISTRICT:
            return _REG_TO_REV_DISTRICT[k]
        if k in _OFFICIAL_DISTRICT_KEY_SET:
            return _OFFICIAL_DISTRICT_KEY_SET[k]
    return None


_TNGIS_DISTRICT_MASTER_CACHE: Optional[List[Dict[str, str]]] = None

# Known live TNGIS spelling quirks observed in Phase 2 calibration probes
_TNGIS_SPELLING_CANONICAL: Dict[str, str] = {
    "koabhisekapuram": "K.Abishekapuram",
    "koabishekapuram": "K.Abishekapuram",
    "kabishekapuram": "K.Abishekapuram",
    "kabhisekapuram": "K.Abishekapuram",
    "srirengam": "Srirangam",
    "ariymangalam": "Ariyamangalam",
}

# TNGIS urban ward label patterns captured live from /v2/admin_master_revenue_ward:
#   "AG K. ABISHEKAPURAM (P)"
#   "A.A WARD KO. ABISHEKAPURAM (P)"
#   "A.L.Ward PIRATIYUR EAST (P)"
#   "L.WARD PUTHUR (P)"
#   "a.w. KOTTAPATTU (P)"
#   "u VARAGANERI (P)"
_TNGIS_WARD_WITH_WORD_RE = re.compile(
    r"^\s*([A-Za-z](?:[\.\s]*[A-Za-z])?)\s*[\.\-]?\s*ward\b\s*(.*)$",
    re.I,
)
_TNGIS_WARD_LEADING_CODE_RE = re.compile(
    r"^\s*([A-Za-z](?:\.[A-Za-z]\.?|\.[A-Za-z]|[A-Za-z])?)\s+([A-Za-z].*)$",
)


def load_tngis_district_master(master_path: Optional[str] = None) -> List[Dict[str, str]]:
    """Load the official 38-district TNGIS revenue master captured from ``/v2/admin_master_district``."""
    global _TNGIS_DISTRICT_MASTER_CACHE
    if master_path is None and _TNGIS_DISTRICT_MASTER_CACHE is not None:
        return list(_TNGIS_DISTRICT_MASTER_CACHE)
    path = master_path or os.path.join(_REPO_ROOT, "data", "tn_revenue_districts_master.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            payload = json.load(fp)
        rows = payload.get("districts") if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            if master_path is None:
                _TNGIS_DISTRICT_MASTER_CACHE = rows
            return list(rows)
    except Exception:
        return []
    return []


def revenue_district_to_tngis_code(raw_district: str, sro_name: str = "") -> Optional[str]:
    """Resolve a Tamil Nadu district / SRO name to its official 2-digit TNGIS ``district_code``."""
    canonical = registration_to_revenue_district(raw_district, sro_name=sro_name)
    if not canonical:
        return None
    ck = _ascii_key(canonical)
    for row in load_tngis_district_master():
        eng = _ascii_key(row.get("district_english_name") or "")
        # Handle official Gazette vs TNGIS minor spellings (e.g. Kanchipuram vs Kancheepuram, Villupuram vs Viluppuram)
        eng_canon = _ascii_key(registration_to_revenue_district(row.get("district_english_name") or "") or "")
        if ck in (eng, eng_canon):
            code = str(row.get("district_code") or "").strip()
            if code:
                return code.zfill(2)
    return None


def extract_tngis_ward_letters(ward_label: str) -> Optional[str]:
    """Extract canonical uppercase ward letters from a live TNGIS ``ward_english_name``.

    Examples (all verified against live Trichy ``/v2/admin_master_revenue_ward``):
      - ``"AG K. ABISHEKAPURAM (P)"``        -> ``"AG"``
      - ``"A.A WARD KO. ABISHEKAPURAM (P)"`` -> ``"AA"``
      - ``"A.L.Ward PIRATIYUR EAST (P)"``    -> ``"AL"``
      - ``"a.w. KOTTAPATTU (P)"``            -> ``"AW"``
      - ``"u VARAGANERI (P)"``               -> ``"U"``
      - ``"L.WARD PUTHUR (P)"``              -> ``"L"``
    """
    s = _clean_text(ward_label)
    if not s:
        return None
    m = _TNGIS_WARD_WITH_WORD_RE.match(s)
    if m:
        letters = re.sub(r"[^A-Za-z]", "", m.group(1)).upper()
        return letters or None
    m2 = _TNGIS_WARD_LEADING_CODE_RE.match(s)
    if m2:
        cand = re.sub(r"[^A-Za-z]", "", m2.group(1)).upper()
        if 1 <= len(cand) <= 2:
            return cand
    if re.fullmatch(r"[A-Za-z](?:\.?[A-Za-z])?\.?", s):
        return re.sub(r"[^A-Za-z]", "", s).upper()
    return None


def extract_tngis_ward_village(ward_label: str) -> str:
    """Extract the clean village/locality name embedded inside a live TNGIS ward label.

    Example: ``"AG K. ABISHEKAPURAM (P)"`` -> ``"K.Abishekapuram"`` (via canonicalizer).
    """
    s = _clean_text(ward_label)
    if not s:
        return ""
    rest = ""
    m = _TNGIS_WARD_WITH_WORD_RE.match(s)
    if m:
        rest = m.group(2).strip()
    else:
        m2 = _TNGIS_WARD_LEADING_CODE_RE.match(s)
        if m2 and 1 <= len(re.sub(r"[^A-Za-z]", "", m2.group(1))) <= 2:
            rest = m2.group(2).strip()
        else:
            rest = s
    # Strip trailing part-village marker "(P)"
    rest = re.sub(r"\(\s*P\s*\)\s*$", "", rest, flags=re.I).strip(" ,.-")
    key = _ascii_key(rest)
    if key in _TNGIS_SPELLING_CANONICAL:
        return _TNGIS_SPELLING_CANONICAL[key]
    return rest


def normalize_village_or_town_name(raw_village: str) -> Tuple[str, Optional[str]]:
    """Normalize an SRO village string into ``(clean_village_or_town, extracted_ward)``.

    Examples:
      - ``"Ward -AG (K.Abishekapuram)"`` -> ``("K.Abishekapuram", "AG")``
      - ``"K.Abishekapuram Village"``     -> ``("K.Abishekapuram", None)``
      - ``"Thillai Nagar"``               -> ``("Thillai Nagar", None)``
      - ``"AG K. ABISHEKAPURAM (P)"``     -> ``("K.Abishekapuram", "AG")``
    """
    s = _clean_text(raw_village)
    if not s:
        return "", None
    m = _WARD_PAREN_RE.match(s)
    if m:
        ward = m.group(1).strip().upper()
        place = m.group(2).strip()
        place = _TRAILING_ADMIN_SUFFIX_RE.sub("", place).strip(" ,.-")
        place = _TNGIS_SPELLING_CANONICAL.get(_ascii_key(place), place)
        return place, ward
    # Handle live TNGIS ward-prefixed names like "A.A WARD KO. ABISHEKAPURAM (P)" or "AG K. ABISHEKAPURAM (P)"
    if _TNGIS_WARD_WITH_WORD_RE.match(s) or re.search(r"\(\s*P\s*\)\s*$", s, re.I):
        w_l = extract_tngis_ward_letters(s)
        v_l = extract_tngis_ward_village(s)
        if w_l and v_l:
            return v_l, w_l
    # Also handle "K.Abishekapuram (Ward AG)"
    m2 = re.search(r"\(\s*Ward\s*[-]?\s*([A-Za-z0-9]{1,4})\s*\)", s, flags=re.I)
    ward_found = None
    if m2:
        ward_found = m2.group(1).strip().upper()
        s = (s[:m2.start()] + s[m2.end():]).strip(" ,.-")
    s = _TRAILING_ADMIN_SUFFIX_RE.sub("", s).strip(" ,.-")
    s = _TNGIS_SPELLING_CANONICAL.get(_ascii_key(s), s)
    return s, ward_found


def _split_survey_pair(raw: str) -> Tuple[str, str]:
    """Split ``'173/2H'`` -> ``('173', '2H')``; ``'13'`` -> ``('13', '')``."""
    s = _clean_text(raw)
    if not s:
        return "", ""
    # Strip leading S.F.No / S.No / T.S.No noise
    s = re.sub(r"^(?:old\s+|new\s+)?(?:t\.?s\.?l\.?r\.?|t\.?s\.?|r\.?s\.?|s\.?f\.?|s\.?)\s*(?:no\.?|number)?\s*[:\-.]?\s*", "", s, flags=re.I)
    m = _SURVEY_TOKEN_RE.search(s)
    if not m:
        return "", ""
    return m.group(1).strip(), (m.group(2) or "").strip().upper()


def _extract_patta_numbers(texts: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for t in texts:
        cleaned = _clean_text(t)
        if not cleaned:
            continue
        for m in _PATTA_NO_RE.finditer(cleaned):
            for num in re.split(r"[,/&]+", m.group(1)):
                n = num.strip()
                if n and n not in seen:
                    seen.add(n)
                    out.append(n)
    return out


def _extract_old_surveys(texts: Iterable[str]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    seen = set()
    for t in texts:
        cleaned = _clean_text(t)
        if not cleaned:
            continue
        for m in _OLD_SURVEY_RE.finditer(cleaned):
            for part in re.split(r"(?:,|&|\band\b|மற்றும்)", m.group(1), flags=re.I):
                pair = _split_survey_pair(part)
                if pair[0] and pair not in seen:
                    seen.add(pair)
                    out.append(pair)
    return out


def _detect_parcel_scope(target_fp: Dict[str, Any]) -> str:
    pclass = str(target_fp.get("property_class") or "").upper()
    ekind = str(target_fp.get("extent_kind") or "").upper()
    has_flat = bool(str(target_fp.get("flat") or "").strip())
    has_plot = bool(str(target_fp.get("plot") or "").strip())
    if has_flat or pclass == "APARTMENT_UNIT" or ekind == "UDS":
        return ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA
    if has_plot or pclass in ("LAYOUT_PLOT", "HOUSE_PLOT"):
        return ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY
    return ParcelScopeExpectation.INDIVIDUAL_PARCEL


class RevenueIdentityResolver:
    """Resolve deed + Engine C target fingerprint into canonical TN Revenue keys."""

    @classmethod
    def resolve(
        cls,
        *,
        target_property: Dict[str, Any],
        root_entry: Optional[Dict[str, Any]] = None,
        all_deed_extractions: Optional[List[Dict[str, Any]]] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Produce a deterministic Revenue Identity Profile for Engine R.

        ``overrides`` (optional) allows explicit user-confirmed revenue fields
        (``district``, ``taluk``, ``village_or_town``, ``ward``, ``block``,
        ``ts_no``, ``survey_no``, ``subdivision_no``, ``regime``) without guessing.
        """
        ov = overrides or {}
        tp = target_property or {}
        fp = tp.get("identity_fingerprint") or {}
        root = root_entry or {}
        schedules = root.get("schedules") or []
        primary_sched = schedules[0] if schedules else {}

        # Collect schedule/deed raw texts for TSLR, Natham, Patta No, and Old Survey extraction
        deed_texts: List[str] = []
        for s in schedules:
            for k in ("raw_text", "schedule_text", "description", "property_description", "village", "extent_raw"):
                if s.get(k):
                    deed_texts.append(str(s[k]))
            sn_obj = s.get("survey_number")
            if isinstance(sn_obj, dict) and sn_obj.get("raw"):
                deed_texts.append(str(sn_obj["raw"]))
            elif isinstance(sn_obj, str):
                deed_texts.append(sn_obj)
        for ext in (all_deed_extractions or []):
            for ent in ext.get("entries", []):
                for s in ent.get("schedules", []):
                    for k in ("raw_text", "schedule_text", "description"):
                        if s.get(k):
                            deed_texts.append(str(s[k]))
                    sn_obj = s.get("survey_number")
                    if isinstance(sn_obj, dict) and sn_obj.get("raw"):
                        deed_texts.append(str(sn_obj["raw"]))
        if tp.get("survey_number") and tp.get("survey_number") != "NOT_ON_RECORD":
            deed_texts.append(str(tp["survey_number"]))
        combined_text = "\n".join(deed_texts)

        # 1. Location resolution (Registration -> Revenue District, Taluk, Village/Town)
        raw_sro = str(tp.get("sro_name") or (root.get("registration_particulars") or {}).get("sro_name") or "").strip()
        raw_district = str(ov.get("district") or tp.get("district") or primary_sched.get("district") or "").strip()
        revenue_district = registration_to_revenue_district(raw_district, raw_sro)

        raw_taluk = _clean_text(ov.get("taluk") or tp.get("taluk") or primary_sched.get("taluk") or "")
        raw_taluk = _TRAILING_ADMIN_SUFFIX_RE.sub("", raw_taluk).strip(" ,.-")

        raw_village = str(
            ov.get("village_or_town")
            or primary_sched.get("village")
            or tp.get("village")
            or (fp.get("village") if isinstance(fp, dict) else "")
            or ""
        ).strip()
        revenue_village, ward_from_village = normalize_village_or_town_name(raw_village)

        # 2. Urban TSLR parsing via Engine B's deterministic TSLRUrbanParser
        tslr_parsed = TSLRUrbanParser.parse_text(combined_text) if combined_text else {}
        tslr_cur = tslr_parsed.get("current") or {}
        ward = str(ov.get("ward") or tslr_cur.get("ward") or ward_from_village or "").strip().upper()
        block = str(ov.get("block") or tslr_cur.get("block") or "").strip().upper()
        raw_ts_pairs = list(tslr_cur.get("ts_numbers") or [])
        ts_numbers = [
            (f"{p[0]}/{p[1]}" if p[1] else p[0]) if isinstance(p, (list, tuple)) else str(p)
            for p in raw_ts_pairs
        ]
        ts_no = str(ov.get("ts_no") or (ts_numbers[0] if ts_numbers else "")).strip()
        ts_base, ts_sub = _split_survey_pair(ts_no)

        # 3. Rural / Natham survey parsing
        survey_raw = str(ov.get("survey_no") or tp.get("survey_number") or "").strip()
        if survey_raw == "NOT_ON_RECORD":
            survey_raw = ""
        survey_status = str(tp.get("survey_number_status") or "OK").upper()

        # Gather all rural S.F.No pairs (from fingerprint + primary schedule)
        rural_pairs: List[Tuple[str, str]] = []
        seen_pairs = set()
        if ov.get("survey_no"):
            p = (str(ov["survey_no"]).strip(), str(ov.get("subdivision_no") or "").strip().upper())
            if p[0]:
                rural_pairs.append(p)
                seen_pairs.add(p)
        fp_surveys = fp.get("surveys") if isinstance(fp, dict) else None
        if isinstance(fp_surveys, list):
            for item in fp_surveys:
                if isinstance(item, (list, tuple)) and item:
                    pair = (str(item[0]).strip(), str(item[1] if len(item) > 1 else "").strip().upper())
                else:
                    pair = _split_survey_pair(str(item))
                if pair[0] and pair not in seen_pairs:
                    # Exclude exact TSLR number if it was only parsed as T.S.No
                    if ts_base and pair == (ts_base, ts_sub) and not re.search(r"(?:S\.?F\.?|R\.?S\.?|சர்வே|புல)", combined_text, re.I):
                        continue
                    seen_pairs.add(pair)
                    rural_pairs.append(pair)
        if survey_raw and survey_status != "LABEL_REJECTED":
            # Split multi-survey strings like "173/2H, 173/2I"
            for tok in re.split(r"[,;]+", survey_raw):
                pair = _split_survey_pair(tok)
                if pair[0] and pair not in seen_pairs:
                    seen_pairs.add(pair)
                    rural_pairs.append(pair)

        primary_rural_survey = rural_pairs[0][0] if rural_pairs else ""
        primary_rural_sub = rural_pairs[0][1] if rural_pairs else ""
        old_surveys = _extract_old_surveys(deed_texts)
        patta_numbers = _extract_patta_numbers(deed_texts)

        # Compute parent-survey ancestor candidates using Engine B's ec_survey_hierarchy
        parent_candidates: List[Dict[str, str]] = []
        if primary_rural_survey:
            for anc_s, anc_sub in parent_survey_levels(primary_rural_survey, primary_rural_sub):
                parent_candidates.append({"survey_no": anc_s, "subdivision_no": anc_sub})

        # 4. Tenure Regime classification (4 regimes)
        is_natham = bool(_NATHAM_MARKER_RE.search(combined_text))
        has_tslr_coords = bool(ward and (block or ts_base)) or bool(tslr_parsed.get("is_urban_tslr"))
        has_rural_coords = bool(primary_rural_survey)

        if ov.get("regime"):
            regime = str(ov["regime"]).strip().upper()
        elif has_tslr_coords and (has_rural_coords or old_surveys):
            # Both urban TSLR coordinates AND rural S.F.No/old survey present -> URBAN_TSLR
            # (with old-survey correlation available); if T.S.No itself is missing, TRANSITIONAL.
            regime = TenureRegime.URBAN_TSLR if (ward and block and ts_base) else TenureRegime.TRANSITIONAL_SEMI_URBAN
        elif ward and has_rural_coords and not (block and ts_base):
            # Municipal/Corporation ward present on deed/village, but only legacy rural S.F.No recorded
            regime = TenureRegime.TRANSITIONAL_SEMI_URBAN
        elif has_tslr_coords:
            regime = TenureRegime.URBAN_TSLR
        elif is_natham and has_rural_coords:
            regime = TenureRegime.GRAMA_NATHAM
        elif has_rural_coords:
            regime = TenureRegime.RURAL_RYOTWARI
        else:
            regime = TenureRegime.UNKNOWN

        # 5. Readiness / missing location fields audit
        missing_fields: List[str] = []
        if not revenue_district:
            missing_fields.append("revenue_district")
        if not raw_taluk:
            missing_fields.append("taluk")
        if not revenue_village:
            missing_fields.append("revenue_village_or_town")
        if regime == TenureRegime.URBAN_TSLR:
            if not ward:
                missing_fields.append("ward")
            if not block:
                missing_fields.append("block")
            if not ts_base:
                missing_fields.append("ts_no")
        elif regime in (TenureRegime.RURAL_RYOTWARI, TenureRegime.GRAMA_NATHAM):
            if not primary_rural_survey:
                missing_fields.append("survey_no")
        elif regime == TenureRegime.UNKNOWN:
            missing_fields.append("survey_or_tslr_no")

        # Ambiguity check: multiple distinct primary surveys on same schedule without disambiguation
        distinct_rural_bases = sorted({p[0] for p in rural_pairs if p[0]})
        multi_survey_ambiguous = (len(rural_pairs) > 1 and regime != TenureRegime.URBAN_TSLR)

        parcel_scope = _detect_parcel_scope(fp if isinstance(fp, dict) else {})

        return {
            "schema_version": "1.0",
            "tenure_regime": regime,
            "parcel_scope_expectation": parcel_scope,
            "location": {
                "raw_sro_name": raw_sro or None,
                "raw_district": raw_district or None,
                "revenue_district": revenue_district,
                "taluk": raw_taluk or None,
                "raw_village": raw_village or None,
                "revenue_village_or_town": revenue_village or None,
            },
            "urban_tslr": {
                "ward": ward or None,
                "block": block or None,
                "ts_no": ts_base or None,
                "ts_subdivision": ts_sub or None,
                "all_ts_numbers": ts_numbers,
                "ward_variants": list(tslr_cur.get("ward_alternates") or []),
            },
            "rural_or_natham": {
                "is_natham": is_natham,
                "survey_no": primary_rural_survey or None,
                "subdivision_no": primary_rural_sub or None,
                "all_survey_pairs": [{"survey_no": a, "subdivision_no": b} for a, b in rural_pairs],
                "parent_survey_candidates": parent_candidates,
                "distinct_survey_bases": distinct_rural_bases,
            },
            "old_survey_numbers": [{"survey_no": a, "subdivision_no": b} for a, b in old_surveys],
            "deed_cited_patta_numbers": patta_numbers,
            "survey_number_status": survey_status,
            "multi_survey_ambiguous": multi_survey_ambiguous,
            "missing_lookup_fields": missing_fields,
            "lookup_ready": (len(missing_fields) == 0 and survey_status != "LABEL_REJECTED"),
        }


def resolve_revenue_identity(
    *,
    target_property: Dict[str, Any],
    root_entry: Optional[Dict[str, Any]] = None,
    all_deed_extractions: Optional[List[Dict[str, Any]]] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return RevenueIdentityResolver.resolve(
        target_property=target_property,
        root_entry=root_entry,
        all_deed_extractions=all_deed_extractions,
        overrides=overrides,
    )
