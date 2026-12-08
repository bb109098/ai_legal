#!/usr/bin/env python3
"""
ENGINE C - EC PROPERTY TRACER (deterministic, zero-LLM)
========================================================================================
Evidence layer used by title_scrutiny_engine.py. Every rule here is deterministic and
explainable; nothing is merged or rejected on similarity alone.

1. Deed nature taxonomy      classify_nature(): sale, gift, settlement, partition, exchange,
                             mortgage (incl. MODT / deposit of title deeds), mortgage discharge
                             (receipt / reconveyance), release of rights (NOT a discharge by
                             itself), rectification, cancellation, POA, lease, court
                             (attachment / lis pendens / injunction / decree), will, agreement,
                             construction.
2. Party identity            party_identity() / parties_match(): exact match after Unicode +
                             honorific + initial normalisation, documented aka "(எ)" / "@",
                             Tamil<->Latin phonetic key for cross-script names, institution
                             keys for banks. No substring matching; conflicting initials never
                             match.
3. Parcel fingerprint        fingerprint(): plot, survey list (+ parent/child subdivision
                             relation), door (old/new), flat, floor, block, ward, town survey,
                             land vs UDS vs built-up extent, property class, village, four
                             boundaries (as extracted, incl. layout_family / as_written).
4. Identity comparison       compare_identity(): evidence vector {matching, conflicting,
                             missing} and a disposition: SAME_PARCEL, PARENT_PARCEL,
                             SIBLING_OR_REMAINDER, NEIGHBOR, SAME_LAND_DIFFERENT_UNIT,
                             INSUFFICIENT_EVIDENCE, CONFLICTING_IDENTITY.
                             Missing data is INSUFFICIENT_EVIDENCE, never a negative match.
5. EC coverage               load_coverage(): Engine B audit status, blockers and window
                             outcomes. A search that did not run is never proof of no record.
"""

import os
import re
import json
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from engines.identity_utils import normalize_ward as _normalize_ward
except ImportError:
    try:
        from identity_utils import normalize_ward as _normalize_ward
    except ImportError:
        def _normalize_ward(raw: str) -> str:
            return re.sub(r"\s+", " ", str(raw or "")).strip(" ,.-").upper()

# ----------------------------------------------------------------------------------------
# 1. Deed nature taxonomy
# ----------------------------------------------------------------------------------------
# Order matters: the first matching rule wins ("Reconveyance of mortgaged property" is a
# discharge, not a mortgage; "Cancellation of sale" is a cancellation, not a sale).
NATURE_RULES: List[Tuple[str, str]] = [
    ("COURT_ORDER", r'attach|lis\s*pendens|injunction|decree|court|jappthi|ஜப்தி|நீதிமன்ற|தடை\s*உத்தரவு|சொத்து\s*முடக்க|prohibitory|வில்லங்கக்'),
    ("CANCELLATION", r'cancel|ரத்து'),
    ("RECTIFICATION", r'rectif|பிழைத்திருத்த|பிைழத்திருத்த'),
    ("MORTGAGE_DISCHARGE", r'reconvey|discharge|receipt|satisfaction|ரசீது|மீட்பு|redemption'),
    ("RELEASE", r'release|விடுதலை'),
    ("MORTGAGE", r'mortgage|deposit\s*of\s*title|\bmodt\b|\bmodtd\b|hypothec|அடமான|அடைமான|ஈடு|ஒத்தி|ஒப்படைப்பு'),
    ("POWER_OF_ATTORNEY", r'power\s*of\s*attorney|\bpoa\b|அதிகார\s*(?:ஆவணம்|பத்திரம்)|பொது\s*அதிகார|பவர்'),
    ("LEASE", r'\blease|குத்தகை|வாடகை'),
    ("WILL", r'\bwill\b|உயில்|testament'),
    ("PARTITION", r'partition|பாகப்பிரிவினை|பாகப்பிரிவிைன'),
    ("SETTLEMENT", r'settlement|தான\s*செட்டில்|செட்டில்மெண்ட்|செட்டில்'),
    ("GIFT", r'\bgift|தானம்|தான\s*பத்திர'),
    ("EXCHANGE", r'exchange|பரிவர்த்தனை'),
    ("CONSTRUCTION", r'construction|கட்டுமான'),
    ("AGREEMENT", r'agreement|ஒப்பந்த'),
    ("SALE", r'sale|conveyance|கிரய|கிரைய|விற்பனை|sale\s*deed'),
]
CONVEYANCE_CATEGORIES = {"SALE", "GIFT", "SETTLEMENT", "PARTITION", "EXCHANGE", "WILL"}
ENCUMBRANCE_CATEGORIES = {"MORTGAGE", "LEASE", "COURT_ORDER"}

CATEGORY_DISPOSITION = {
    "SALE": ("SUBSEQUENT_CONVEYANCE_SALE", "HIGH_ALERT"),
    "GIFT": ("SUBSEQUENT_CONVEYANCE_GIFT", "HIGH_ALERT"),
    "SETTLEMENT": ("SUBSEQUENT_CONVEYANCE_SETTLEMENT", "HIGH_ALERT"),
    "PARTITION": ("PARTITION", "HIGH_ALERT"),
    "EXCHANGE": ("SUBSEQUENT_CONVEYANCE_EXCHANGE", "HIGH_ALERT"),
    "WILL": ("TESTAMENTARY_DISPOSITION", "HIGH_ALERT"),
    "MORTGAGE": ("ENCUMBRANCE_MORTGAGE", "HIGH_ALERT"),
    "MORTGAGE_DISCHARGE": ("MORTGAGE_DISCHARGE_RECEIPT", "INFO"),
    "RELEASE": ("RELEASE_OF_RIGHTS", "REVIEW"),
    "RECTIFICATION": ("RECTIFICATION", "REVIEW"),
    "CANCELLATION": ("CANCELLATION", "HIGH_ALERT"),
    "POWER_OF_ATTORNEY": ("POWER_OF_ATTORNEY", "REVIEW"),
    "LEASE": ("ENCUMBRANCE_LEASE", "HIGH_ALERT"),
    "COURT_ORDER": ("COURT_ATTACHMENT_LIS_PENDENS", "HIGH_ALERT"),
    "CONSTRUCTION": ("CONSTRUCTION_RECORD", "REVIEW"),
    "AGREEMENT": ("AGREEMENT", "REVIEW"),
    "OTHER": ("UNCLASSIFIED_TRANSACTION", "REVIEW"),
}


def classify_nature(nature: str, remarks: str = "") -> str:
    """Deed category from the nature column; remarks are used only when the nature is blank."""
    n = normalize_text(nature or "").lower()
    for cat, rx in NATURE_RULES:
        if re.search(rx, n, re.I):
            return cat
    if not n.strip() and remarks:
        r = normalize_text(remarks).lower()
        for cat, rx in NATURE_RULES:
            if re.search(rx, r, re.I):
                return cat
    return "OTHER"


# ----------------------------------------------------------------------------------------
# Text helpers
# ----------------------------------------------------------------------------------------
_PRE_VOWEL = "\u0BC6\u0BC7\u0BC8"


def normalize_text(text: str) -> str:
    """
    Unicode-normalises Tamil without corrupting text that is already in standard order:
    a word is treated as legacy glyph order only when a pre-vowel sign (ெ ே ை) appears where
    standard Unicode never puts one (word start, after a pulli or after another vowel sign).
    """
    if not text:
        return ""
    out = []
    for word in re.split(r'(\s+)', str(text)):
        if re.search(r'(?:^|[^\u0B95-\u0BB9])[' + _PRE_VOWEL + r'][\u0B95-\u0BB9]', word):
            word = re.sub(r'([' + _PRE_VOWEL + r'])([\u0B95-\u0BB9])', r'\2\1', word)
        out.append(word)
    return unicodedata.normalize("NFC", "".join(out))


_TA_VOWELS = {'அ': 'a', 'ஆ': 'a', 'இ': 'i', 'ஈ': 'i', 'உ': 'u', 'ஊ': 'u', 'எ': 'e', 'ஏ': 'e',
              'ஐ': 'ai', 'ஒ': 'o', 'ஓ': 'o', 'ஔ': 'au'}
_TA_CONS = {'க': 'k', 'ங': 'n', 'ச': 's', 'ஞ': 'n', 'ட': 't', 'ண': 'n', 'த': 't', 'ந': 'n',
            'ப': 'p', 'ம': 'm', 'ய': 'y', 'ர': 'r', 'ல': 'l', 'வ': 'v', 'ழ': 'l', 'ள': 'l',
            'ற': 'r', 'ன': 'n', 'ஜ': 's', 'ஷ': 's', 'ஸ': 's', 'ஹ': 'h'}
_TA_SIGNS = {'ா': 'a', 'ி': 'i', 'ீ': 'i', 'ு': 'u', 'ூ': 'u', 'ெ': 'e', 'ே': 'e', 'ை': 'ai',
             'ொ': 'o', 'ோ': 'o', 'ௌ': 'au', '்': ''}


def phonetic_key(text: str) -> str:
    """
    Script-independent phonetic skeleton: Tamil is transliterated, then voiced/unvoiced and
    long/short distinctions that Tamil script does not make are collapsed
    ("பாலமுருகன்" == "Balamurugan" == "palamurukan").
    """
    t = normalize_text(text)
    res = []
    i = 0
    while i < len(t):
        c = t[i]
        if c in _TA_VOWELS:
            res.append(_TA_VOWELS[c])
        elif c in _TA_CONS:
            nxt = t[i + 1] if i + 1 < len(t) else ""
            if nxt in _TA_SIGNS:
                res.append(_TA_CONS[c] + _TA_SIGNS[nxt])
                i += 1
            else:
                res.append(_TA_CONS[c] + 'a')
        elif c.isascii() and c.isalpha():
            res.append(c.lower())
        i += 1
    s = "".join(res)
    for a, b in (("th", "t"), ("dh", "t"), ("sh", "s"), ("ch", "s"), ("zh", "l"), ("ph", "p"),
                 ("ee", "i"), ("oo", "u"), ("aa", "a"), ("w", "v"), ("b", "p"), ("g", "k"),
                 ("d", "t"), ("j", "s"), ("z", "s"), ("c", "k"), ("q", "k"), ("x", "ks"), ("f", "p")):
        s = s.replace(a, b)
    s = re.sub(r'(.)\1+', r'\1', s)
    return s


# ----------------------------------------------------------------------------------------
# 2. Party identity
# ----------------------------------------------------------------------------------------
HONORIFICS = r'(?:Mr|Mrs|Ms|Miss|Dr|Adv|Thiru|Tmt|Selvi|Late|Sri|Shri|Smt|திரு|திருமதி|செல்வி|காலஞ்சென்ற|லேட்|ஸ்ரீ)'
ROLE_TAGS = r'\((?:PR|AG|POA|Agent|Principal|பிரின்ஸ்பால்|ஏஜெண்ட்|ஏஜென்ட்|முகவர்|கார்டியன்|guardian|minor|மைனர்)\)'
BANK_TOKENS = r'bank|வங்கி|பேங்க்|பாங்க்|co-?op|கூட்டுறவு|finance|பைனான்ஸ்|housing|limited|லிமிடெட்|ltd'
# General institution vocabulary only - never personal names.
INSTITUTION_KEYS = [
    ("BANK_OF_BARODA", r'baroda|பரோடா|பேராடா|பேரோடா'),
    ("STATE_BANK_OF_INDIA", r'state\s*bank|\bsbi\b|ஸ்டேட்\s*பேங்க்|பாரத\s*ஸ்டேட்'),
    ("INDIAN_OVERSEAS_BANK", r'indian\s*overseas|\biob\b|இந்தியன்\s*ஓவர்சீஸ்'),
    ("INDIAN_BANK", r'indian\s*bank|இந்தியன்\s*(?:வங்கி|பேங்க்)'),
    ("CANARA_BANK", r'canara|கனரா'),
    ("CITY_UNION_BANK", r'city\s*union|\bcub\b|சிட்டி\s*யூனியன்'),
    ("KARUR_VYSYA_BANK", r'karur\s*vysya|\bkvb\b|கரூர்\s*வைசியா|கரூர்\s*வைஸ்யா'),
    ("ORIENTAL_BANK", r'oriental|ஓரியண்டல்'),
    ("LIC_HOUSING", r'lic\s*housing|எல்ஐசி'),
    ("HDFC", r'\bhdfc\b|எச்டிஎப்சி'),
    ("ICICI", r'\bicici\b|ஐசிஐசிஐ'),
    ("AXIS", r'\baxis\b|ஆக்சிஸ்'),
    ("TMB", r'tamilnad\s*mercantile|\btmb\b|தமிழ்நாடு\s*மெர்க்கன்டைல்'),
    ("IDBI", r'\bidbi\b'),
    ("UNION_BANK", r'union\s*bank|யூனியன்\s*பேங்க்'),
    ("PUNJAB_NATIONAL", r'punjab\s*national|\bpnb\b'),
]


def party_identity(name: str) -> Dict[str, Any]:
    """Normalised identity of one party string (raw kept by the caller)."""
    raw = normalize_text(name or "")
    s = re.sub(r'^\s*[0-9]+\s*\.\s*', '', raw)
    roles = re.findall(ROLE_TAGS, s, re.I)
    s = re.sub(ROLE_TAGS, ' ', s, flags=re.I)
    s = re.sub(r'(?<=\S)\s*[0-9]{1,2}\s*$', '', s)                       # party reference "1"
    s = re.sub(r'(?:^|\s)' + HONORIFICS + r'\.?(?=\s|$)', ' ', s, flags=re.I)
    s = re.sub(r'^' + HONORIFICS + r'\.\s*', '', s.strip(), flags=re.I)
    # documented aka: "புஸ்பா(எ) புஸ்கலா", "X @ Y", "X alias Y"
    alts = [a for a in re.split(r'\(\s*(?:எ|என்கிற|alias|aka)\s*\)|\s@\s|\balias\b|\baka\b|என்கிற', s, flags=re.I) if a.strip()]
    low = s.lower()
    inst = None
    if re.search(BANK_TOKENS, low, re.I):
        for key, rx in INSTITUTION_KEYS:
            if re.search(rx, low, re.I):
                inst = key
                break
        if not inst:
            core_inst = re.sub(BANK_TOKENS + r'|branch|கிளை|க்காக|தற்போதைய|அலுவலர்|மேலாளர்|manager|of|the|ஆப்', ' ', low, flags=re.I)
            inst = "INST:" + phonetic_key(core_inst)[:24]
    names = []
    for a in (alts or [s]):
        a = a.strip(' ,.-')
        initials = []
        # leading / trailing initials: "K.R. Ramu", "Ramu K.", "ஆர்.எம். சரஸ்வதி", "சாரதாஆச்சி.M"
        while True:
            m = re.match(r'^([A-Za-z]{1,2}|[\u0B80-\u0BFF]{1,4})\s*\.\s*', a)
            if not m or len(a) <= m.end():
                break
            initials.append(phonetic_key(m.group(1))[:1])
            a = a[m.end():]
        m2 = re.search(r'[\s\.]([A-Za-z])\.?$', a)
        if m2 and len(a) > 3:
            initials.append(m2.group(1).lower())
            a = a[:m2.start()]
        core = re.sub(r'[\s\.\-,]+', '', a).lower()
        if core:
            names.append({"core": core, "key": phonetic_key(a), "initials": sorted(set(i for i in initials if i))})
    return {"display": re.sub(r'\s+', ' ', raw).strip(), "names": names, "institution": inst, "roles": roles}


def parties_match(a: str, b: str) -> Tuple[bool, str]:
    """
    Deterministic equivalence of two party strings. Returns (match, basis).
    Bases: EXACT, AKA, TRANSLITERATION, INSTITUTION. Never substring; conflicting initials
    never match; a phonetic match needs at least 5 skeleton characters.
    """
    ia, ib = party_identity(a), party_identity(b)
    if ia["institution"] or ib["institution"]:
        if ia["institution"] and ia["institution"] == ib["institution"]:
            return True, "INSTITUTION"
        return False, "INSTITUTION_DIFFERS" if (ia["institution"] and ib["institution"]) else "PERSON_VS_INSTITUTION"
    for na in ia["names"]:
        for nb in ib["names"]:
            if na["initials"] and nb["initials"] and not set(na["initials"]) & set(nb["initials"]):
                continue
            basis = "AKA" if (len(ia["names"]) > 1 or len(ib["names"]) > 1) else None
            if na["core"] == nb["core"]:
                return True, basis or "EXACT"
            if len(na["key"]) >= 5 and na["key"] == nb["key"]:
                return True, basis or "TRANSLITERATION"
    return False, "NO_MATCH"


def party_names(tx: Dict[str, Any], role: str) -> List[str]:
    return [p.get("raw") or p.get("name") or "" for p in (tx.get("parties", {}) or {}).get(role, []) or [] if (p.get("raw") or p.get("name"))]


REGISTRATION_DATE_FORMATS: Tuple[str, ...] = ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d")


def parse_registration_date(raw: Any) -> Optional[datetime]:
    """Single parser for registration / execution date strings. Never guesses: an
    unreadable or empty string returns None."""
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in REGISTRATION_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def display_party(name: Any) -> str:
    """Report-facing party name: normalised, list numbering and trailing party index removed."""
    n = normalize_text(str(name or ""))
    n = re.sub(r'^\s*[0-9]+\s*\.\s*', '', n)
    n = re.sub(r'\s+[0-9]{1,2}\s*$', '', n)
    return re.sub(r'\s+', ' ', n).strip()


def tx_provenance(tx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Canonical source pointers (ec_serial, source_pdf, source_page, source_page_end) of a
    ledger / deed record. ``source_pdf`` is "" when the record carries none."""
    tx = tx or {}
    rp = tx.get("registration_particulars") or {}
    sm = tx.get("source_metadata") or {}
    ec_serial = tx.get("ec_serial")
    if ec_serial is None:
        ec_serial = rp.get("serial_no")
    if ec_serial is None:
        ec_serial = tx.get("entry_index")
    src_pdfs = [s for s in (tx.get("source_pdfs") or []) if s]
    raw_pdf = (
        tx.get("source_pdf")
        or sm.get("source_pdf")
        or tx.get("_source_pdf")
        or (src_pdfs[0] if src_pdfs else "")
    )
    source_pdf = os.path.basename(str(raw_pdf)) if raw_pdf else ""
    source_page = tx.get("source_page")
    if source_page is None:
        source_page = sm.get("source_page")
    source_page_end = tx.get("source_page_end")
    if source_page_end is None:
        source_page_end = sm.get("source_page_end")
    if source_page_end is None:
        source_page_end = source_page
    return {
        "ec_serial": ec_serial,
        "source_pdf": source_pdf,
        "source_page": source_page,
        "source_page_end": source_page_end,
    }


def account_for_parties(predecessors: List[str], successors: List[str]) -> Dict[str, Any]:
    """Every predecessor claimant must appear among the successor executants."""
    matched, unmatched = [], []
    for p in predecessors:
        hit = next(((s, basis) for s in successors for ok, basis in [parties_match(p, s)] if ok), None)
        (matched if hit else unmatched).append({"party": p, "matched_with": hit[0] if hit else None, "basis": hit[1] if hit else None})
    return {"matched": matched, "unmatched": unmatched,
            "all_accounted": bool(predecessors) and not unmatched,
            "any_matched": bool(matched)}


# ----------------------------------------------------------------------------------------
# 3. Parcel fingerprint
# ----------------------------------------------------------------------------------------
def _norm_plot(v: Any) -> str:
    s = normalize_text(str(v or "")).strip()
    if not s or s in ("-", "0"):
        return ""
    m = re.search(r'(?:Plot\s*No\.?|மனை\s*எண்|பிளாட்\s*(?:எண்|நெ)?)[\s\.\:/\-]*([0-9]+[A-Za-z\u0B80-\u0BFF]?)', s, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r'\b([0-9]{1,4})\s*([A-Za-z]|[\u0B80-\u0BFF]{1,2})?\b', s)
    if m:
        return (m.group(1) + (m.group(2) or "")).upper()
    return ""


SURVEY_OK = "ON_RECORD"
SURVEY_NOT_ON_RECORD = "NOT_ON_RECORD"
SURVEY_LABEL_REJECTED = "LABEL_REJECTED"

_SURVEY_LABEL_WORDS_RE = re.compile(
    r'புல|சர்வே|சர்ேவ|எண்|நம்பர்|கணக்கு|நில|மனை|விஸ்|survey|field|plot|s\.?\s*f\.?\s*no|s\.?\s*no|sy\.?\s*no'
    r'|\bno\b|number|extent|sub[\s\-]*div', re.I)
_SURVEY_LABEL_PREFIX_RE = re.compile(
    r'^\s*(?:(?:survey|field|plot)\s*(?:no|number)\.?|s\.?\s*f\.?\s*no\.?|s\.?\s*no\.?|sy\.?\s*no\.?'
    r'|(?:புல|சர்வே|கணக்கு|நில|மனை)\s*(?:எண்|நம்பர்))\s*[:/\-]*\s*', re.I)
_FIELD_LABEL_PREFIX_RE = re.compile(
    r'^\s*(?:தள|வார்டு|பிளாக்|floor|ward|block)\s*(?:எண்|no\.?)?\s*:\s*', re.I)


def clean_survey_raw(raw: Any) -> Tuple[str, str]:
    """
    Single gate for every survey-number value the engine displays or compares.
    Returns (value, status). A field label captured in place of the value (for example the Tamil
    "புல எண்" = "survey no.") is never a survey number: it becomes ("", LABEL_REJECTED). A blank or
    placeholder becomes ("", NOT_ON_RECORD). Anything else needs at least one digit and no label
    word left after an optional leading label is stripped.
    """
    s = str(raw or "").strip()
    if not s or s in ("-", "/", "0", "NOT_ON_RECORD"):
        return "", SURVEY_NOT_ON_RECORD
    value = _SURVEY_LABEL_PREFIX_RE.sub("", s).strip(" ,:-/")
    if not re.search(r'\d', value) or _SURVEY_LABEL_WORDS_RE.search(value):
        return "", SURVEY_LABEL_REJECTED
    return value, SURVEY_OK


def strip_field_label(raw: Any) -> str:
    """Drops a leaked leading 'தள எண்:' / 'வார்டு எண்:' style label from a floor / ward / block value."""
    return _FIELD_LABEL_PREFIX_RE.sub("", str(raw or "")).strip()


def parse_surveys(survey_obj: Dict[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not survey_obj:
        return out
    for item in survey_obj.get("survey_list") or []:
        if item.get("survey"):
            out.append((str(item["survey"]), str(item.get("subdivision") or "").upper()))
    if not out:
        raw = str(survey_obj.get("raw") or "")
        for tok in re.split(r'\s*[,;&]\s*|\s+and\s+', raw):
            m = re.fullmatch(r'\s*([0-9]+)\s*(?:/\s*([0-9A-Za-z]+(?:/[0-9A-Za-z]+)*))?\s*', tok)
            if m:
                out.append((m.group(1), (m.group(2) or "").upper()))
        if not out and survey_obj.get("survey"):
            out.append((str(survey_obj["survey"]), str(survey_obj.get("subdivision") or "").split(",")[0].strip().upper()))
    return list(dict.fromkeys(out))


def survey_relation(a: List[Tuple[str, str]], b: List[Tuple[str, str]]) -> str:
    """
    Relation of survey set b relative to a: SAME, PARENT (b is a less-subdivided form of a,
    e.g. 173/2 vs 173/2H), CHILD, SIBLING (same parent, different child), RELATED_BASE (same
    base survey only), DIFFERENT, UNKNOWN (one side missing).
    """
    if not a or not b:
        return "UNKNOWN"
    best = "DIFFERENT"
    rank = {"SAME": 6, "PARENT": 5, "CHILD": 5, "SIBLING": 3, "RELATED_BASE": 2, "DIFFERENT": 0}
    for sa, da in a:
        for sb, db in b:
            if sa != sb:
                continue
            if da == db:
                rel = "SAME"
            elif not db or (da.startswith(db) and len(db) < len(da)):
                rel = "PARENT"
            elif not da or (db.startswith(da) and len(da) < len(db)):
                rel = "CHILD"
            elif da and db and re.match(r'[0-9]+', da) and re.match(r'[0-9]+', db) and \
                    re.match(r'[0-9]+', da).group(0) == re.match(r'[0-9]+', db).group(0):
                rel = "SIBLING"
            else:
                rel = "RELATED_BASE"
            if rank[rel] > rank[best]:
                best = rel
    return best


def _remarks_fields(text: str) -> Dict[str, str]:
    t = normalize_text(text or "")
    out = {}
    m = re.search(r'(?:டி\s*\.?\s*எஸ்|T\.?\s*S\.?|town\s*survey|நகர\s*அளவை)[^0-9]{0,25}?([0-9]+(?:/[0-9A-Za-z]+)?)', t, re.I)
    if m:
        out["town_survey"] = m.group(1)
    m = re.search(
        r'(?:வார்டு|ward)\s*(?:எண்|no\.?)?[\s\.:\-]*'
        r'([A-Za-z]{1,4}|[0-9]{1,4}|[\u0B80-\u0BFF]{1,8}(?:\.[\u0B80-\u0BFF]{1,4})*)',
        t,
        re.I,
    )
    if m:
        out["ward"] = _normalize_ward(m.group(1))
    m = re.search(r'(?:பிளாக்|block)\s*(?:எண்|no\.?)?[\s\.:\-]*([0-9]{1,5})', t, re.I)
    if m:
        out["block"] = m.group(1).lstrip("0") or "0"
    return out


def property_class(sched: Dict[str, Any]) -> str:
    pt = normalize_text(str(sched.get("property_type") or "")).lower()
    if sched.get("flat_no") not in (None, "", "-", "0") or re.search(r'flat|apartment|அடுக்கு', pt):
        return "FLAT_APARTMENT"
    if re.search(r'agri|விவசாய|நஞ்சை|புஞ்சை', pt):
        return "AGRICULTURAL_LAND"
    if re.search(r'with\s*building|building|கட்டிட', pt) or (re.search(r'\bhouse\b|வீடு', pt) and not re.search(r'site|மனை', pt)):
        return "PLOT_WITH_BUILDING"
    if re.search(r'undivided|uds|பிரிபடாத', pt):
        return "UNDIVIDED_SHARE"
    if re.search(r'site|plot|மனை', pt):
        return "LAYOUT_PLOT"
    return "UNSPECIFIED"


# Real-world land area constants aligned with ai_patta / TN Land Lens:
# 1 acre = 4046.8564224 m^2 = 43560 sq.ft; 1 hectare = 2.4710538 acres.
SQM_PER_ACRE = 4046.8564224
SQFT_PER_ACRE = 43560.0
ACRES_PER_HECTARE = 2.4710538
SQFT_PER_HECTARE = SQFT_PER_ACRE * ACRES_PER_HECTARE          # 107639.103528
SQFT_PER_ARE = SQFT_PER_HECTARE / 100.0                       # 1076.39103528
SQFT_PER_CENT = SQFT_PER_ACRE / 100.0                         # 435.6
SQFT_PER_SQM = SQFT_PER_ACRE / SQM_PER_ACRE                   # 10.7639104167...
SQFT_PER_GROUND = 2400.0
SQFT_PER_KUZHI = 144.0

_UNIT_SQFT = [
    (r'\bhectares?\b|ஹெக்டேர்', SQFT_PER_HECTARE),
    (r'\bacres?\b|ஏக்கர்|ஏக்(?![\u0B80-\u0BFF])', SQFT_PER_ACRE),
    (r'\bares?\b|ஏர்ஸ்|ஏர்(?![\u0B80-\u0BFF])', SQFT_PER_ARE),
    (r'\bcents?\b|சென்ட்|செண்ட்', SQFT_PER_CENT),
    (r'\bgrounds?\b|கிரவுண்ட்', SQFT_PER_GROUND),
    (r'\bkuzhis?\b|குழி', SQFT_PER_KUZHI),
    (r'\bsq\.?\s*m(?:eters?|etres?|tr?s?)?\b|\bsquare\s*met(?:er|re)s?\b|சதுர\s*மீ(?:ட்டர்)?|ச\.?\s*மீ|மீட்டர்', SQFT_PER_SQM),
    (r'\bsq\.?\s*f(?:eet|t)?\.?\b|\bsquare\s*f(?:eet|t)\b|சதுர\s*அடி|சதுரடி|ச\.?\s*அடி|சஅடி|\bsft\b', 1.0),
]

_COMPOSITE_EXTENT_RE = re.compile(
    r'(?<![0-9/])([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:/\s*)?'
    r'(' + '|'.join(rx for rx, _ in _UNIT_SQFT) + r')',
    re.I,
)


def _parse_extent_text_sqft(raw: str) -> float:
    """Sum all explicit '<number> <unit>' terms in raw text (e.g. '1 Acre 20 Cents')."""
    if not raw:
        return 0.0
    text = normalize_text(str(raw))
    matches = list(_COMPOSITE_EXTENT_RE.finditer(text))
    if not matches:
        return 0.0
    total = 0.0
    for m in matches:
        try:
            num = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit_tok = m.group(2).strip()
        for rx, factor in _UNIT_SQFT:
            if re.fullmatch(rx, unit_tok, re.I):
                total += num * factor
                break
    return round(total, 2)


def extent_sqft(ext: Any) -> float:
    """Extent in sqft using shared real-world constants.

    Supports composite multi-unit phrases ('1 Acre 20 Cents', '2 Ground 400 Sq.ft',
    '0 Hectare 45 Are') and comma-formatted numbers ('3,205 Sq.ft'). Values below
    50 sqft are implausible for a parcel (unit lost in extraction) -> treated as missing (0.0).
    """
    v = 0.0
    raw = ""
    if isinstance(ext, dict):
        try:
            v = float(ext.get("sqft") or 0)
        except (TypeError, ValueError):
            v = 0.0
        raw = str(ext.get("raw") or "")
    elif ext:
        raw = str(ext)

    if raw:
        parsed_raw = _parse_extent_text_sqft(raw)
        if parsed_raw >= 50.0:
            # Prefer parsed raw when composite terms or higher-precision unit conversion exist
            # (e.g. legacy extractor grabbed only '1 Acre' from '1 Acre 20 Cents' or broke on commas).
            if v <= 1.0 or len(list(_COMPOSITE_EXTENT_RE.finditer(normalize_text(raw)))) > 1 or "," in raw:
                v = parsed_raw
            elif parsed_raw > 0 and abs(parsed_raw - v) / max(parsed_raw, 1.0) > 0.05:
                v = parsed_raw
    return round(v, 2) if v >= 50.0 else 0.0


def _facet_fill(facets: Dict[str, Any], group: str, key: str) -> str:
    """Read HIGH/MED facet value for fill-gap only (never overrides portal cells)."""
    cell = ((facets or {}).get(group) or {}).get(key)
    if not isinstance(cell, dict):
        return ""
    if str(cell.get("confidence") or "").upper() not in ("HIGH", "MED"):
        return ""
    val = cell.get("value")
    if val is None:
        return ""
    if isinstance(val, dict):
        return ""
    s = str(val).strip()
    return s if s and s not in ("-", "0", "None") else ""


def fingerprint(tx: Dict[str, Any], sched_idx: int = 0) -> Dict[str, Any]:
    scheds = tx.get("schedules") or []
    s = scheds[sched_idx] if len(scheds) > sched_idx else {}
    remarks = " ".join([str(s.get("schedule_remarks_full") or ""), str(tx.get("document_remarks") or "")])
    rf = _remarks_fields(remarks)
    facets = s.get("remarks_facets") if isinstance(s.get("remarks_facets"), dict) else {}
    if not facets and remarks.strip():
        try:
            from remarks_intelligence import RemarksIntelligence  # noqa: WPS433

            facets = (RemarksIntelligence.extract_from_text(remarks) or {}).get("facets") or {}
        except Exception:
            facets = {}
    pclass = property_class(s)
    ext = extent_sqft(s.get("extent"))
    uds_text = re.search(r'undivided|\buds\b|பிரிபடாத|பிரிக்கப்படாத', normalize_text(remarks + " " + str(s.get("property_type") or "")).lower())
    uds_facet = _facet_fill(facets, "tenure_extent", "uds_sqft")
    ext_kind = "UDS" if (pclass in ("FLAT_APARTMENT", "UNDIVIDED_SHARE") or uds_text or uds_facet) else "LAND"
    plot = _norm_plot(s.get("plot_no")) or (_norm_plot(tx.get("entry_plot")) if tx.get("entry_plot") not in (None, "-") else "")
    if not plot:
        plot = _norm_plot(_facet_fill(facets, "identity", "plot"))
    doors = {d for d in [str(s.get(k) or "").strip() for k in ("door_no", "new_door_no", "old_door_no")] if d and d not in ("-", "0")}
    for dk in ("door", "new_door", "old_door"):
        dv = _facet_fill(facets, "identity", dk)
        if dv:
            doors.add(dv)
    flat = str(s.get("flat_no") or "").strip() if str(s.get("flat_no") or "").strip() not in ("-", "0") else ""
    if not flat:
        flat = _facet_fill(facets, "identity", "flat")
    floor = strip_field_label(s.get("floor_no")) or _facet_fill(facets, "identity", "floor")
    b = s.get("boundaries") or {}
    survey_obj = s.get("survey_number") or {}
    survey_value, survey_status = clean_survey_raw(survey_obj.get("raw", ""))
    village_norm = normalize_text(str(s.get("village") or ""))
    village_ward = ""
    vm = re.search(r'\bward\s*[\-:\.]?\s*([A-Za-z0-9]{1,4})\b', village_norm, re.I)
    if vm:
        village_ward = _normalize_ward(vm.group(1))
    ward_val = (
        _normalize_ward(strip_field_label(s.get("ward_no")))
        or village_ward
        or rf.get("ward", "")
        or _normalize_ward(_facet_fill(facets, "identity", "ward"))
    )
    town_survey = rf.get("town_survey", "") or _facet_fill(facets, "identity", "town_survey")
    remarks_conflicts: List[str] = []
    # Soft conflict: portal survey vs remarks town-survey when both present and differ.
    if survey_value and town_survey:
        sv_norm = re.sub(r"\s+", "", survey_value).upper()
        ts_norm = re.sub(r"\s+", "", town_survey).upper()
        if sv_norm and ts_norm and sv_norm != ts_norm and ts_norm not in sv_norm and sv_norm not in ts_norm:
            remarks_conflicts.append(
                f"portal survey {survey_value} differs from remarks T.S./town survey {town_survey}"
            )
    return {
        "plot": plot,
        "surveys": parse_surveys(survey_obj) if survey_status != SURVEY_LABEL_REJECTED else [],
        "survey_raw": survey_value,
        "survey_status": survey_status,
        "survey_rejected_raw": str(survey_obj.get("raw") or "").strip() if survey_status == SURVEY_LABEL_REJECTED else "",
        "doors": sorted(doors),
        "flat": flat,
        "floor": floor,
        "block": strip_field_label(s.get("block_no")) or rf.get("block", "") or _facet_fill(facets, "identity", "block"),
        "ward": ward_val,
        "town_survey": town_survey,
        "uds_sqft": uds_facet,
        "apartment_name": _facet_fill(facets, "identity", "apartment_name") or str(s.get("apartment_name") or ""),
        "property_class": pclass,
        "extent_sqft": ext,
        "extent_kind": ext_kind,
        "village": village_norm,
        "boundaries": {k: normalize_text(str(b.get(k) or "")) for k in ("north", "south", "east", "west")},
        "boundary_family": b.get("layout_family", ""),
        # Prefer explicit raw; otherwise join directional sides so neighbour-plot
        # detection (names_target_plot) still sees "Plot No N" written on a side.
        "boundary_raw": (
            normalize_text(str(b.get("raw") or ""))
            or normalize_text(
                " ".join(str(b.get(k) or "") for k in ("north", "south", "east", "west"))
            )
        ),
        "remarks_conflicts": remarks_conflicts,
        "remarks_facets_present": bool(facets),
    }


_DATIVE = r'(?:க்கும்|க்கு|ற்கும்|ற்கு|ுக்கும்|ுக்கு|க்குச்|கும்|கு)$'


def _landmark_key(v: str) -> str:
    v = normalize_text(v or "").lower()
    v = re.sub(r'(?:அவர்களின்|அவர்களுக்கு|சொந்தமான|உள்ள|belonging\s*to|property\s*of|of|by|the|திரு\.?|திருமதி)', ' ', v)
    v = re.sub(_DATIVE, '', v.strip())
    v = re.sub(r'[\s\.\,\-\(\)\'"]+', '', v)
    for src, dst in (
        ("feet", "அடி"), ("ft", "அடி"),
        ("road", "ரோடு"), ("ரோட்டு", "ரோடு"), ("ரோட்", "ரோடு"),
        ("street", "தெரு"),
        ("plotno", "மனை"), ("plot", "மனை"), ("பிளாட்", "மனை"), ("மனையிடம்", "மனை"),
        ("surveyno", "சர்வே"), ("survey", "சர்வே"), ("புலஎண்", "சர்வே"), ("புலம்", "சர்வே"),
        ("canal", "வாய்க்கால்"), ("channel", "வாய்க்கால்"),
        ("house", "வீடு"), ("land", "நிலம்"), ("layout", "லேஅவுட்"),
    ):
        v = v.replace(src, dst)
    return v


_CARDINAL_PERMUTATIONS: Tuple[Tuple[str, Dict[str, str]], ...] = (
    ("ROTATED_90_CW", {"north": "east", "east": "south", "south": "west", "west": "north"}),
    ("ROTATED_90_CCW", {"north": "west", "west": "south", "south": "east", "east": "north"}),
    ("ROTATED_180", {"north": "south", "south": "north", "east": "west", "west": "east"}),
    ("SWAPPED_EW", {"north": "north", "south": "south", "east": "west", "west": "east"}),
    ("SWAPPED_NS", {"north": "south", "south": "north", "east": "east", "west": "west"}),
)


def _raw_boundary_similarity(a: Dict[str, str], b: Dict[str, str]) -> Dict[str, Any]:
    """Direct side-by-side comparison without orientation-shift diagnostic."""
    res: Dict[str, Any] = {"matched_sides": [], "differing_sides": [], "missing_sides": []}
    for side in ("north", "south", "east", "west"):
        va, vb = a.get(side, ""), b.get(side, "")
        if not va or not vb:
            res["missing_sides"].append(side)
            continue
        ka, kb = _landmark_key(va), _landmark_key(vb)
        na, nb = set(re.findall(r'[0-9]+', ka)), set(re.findall(r'[0-9]+', kb))
        if ka == kb or (len(ka) >= 4 and (ka in kb or kb in ka) and (na == nb)):
            res["matched_sides"].append(side)
        else:
            res["differing_sides"].append(side)
    return res


def detect_boundary_orientation_shift(
    target_bounds: Dict[str, str],
    cand_bounds: Dict[str, str],
) -> Dict[str, Any]:
    """Advisory diagnostic checking whether >= 2 cardinal sides match under any
    non-identity rotation or axis swap (90 CW, 90 CCW, 180 flip, E<->W, N<->S).

    Diagnostic metadata ONLY: never relaxes exclusion or identity-matching criteria.
    """
    best_kind = ""
    best_matched: List[str] = []
    for kind, perm in _CARDINAL_PERMUTATIONS:
        rotated_cand = {t_side: cand_bounds.get(c_side, "") for t_side, c_side in perm.items()}
        sim = _raw_boundary_similarity(target_bounds, rotated_cand)
        if len(sim["matched_sides"]) > len(best_matched):
            best_matched = list(sim["matched_sides"])
            best_kind = kind
    suspected = len(best_matched) >= 2
    return {
        "orientation_shift_suspected": suspected,
        "best_permutation": best_kind if suspected else "",
        "permuted_matched_sides": best_matched if suspected else [],
    }


def boundary_similarity(a: Dict[str, str], b: Dict[str, str]) -> Dict[str, Any]:
    """Side-by-side comparison; a side missing on either deed is 'missing', never a mismatch.

    Also attaches advisory-only rotated-axis metadata (``orientation_shifted``,
    ``orientation_shift_type``, ``orientation_permuted_matched_sides``); these
    diagnostic fields NEVER relax identity matching or exclusion criteria.
    """
    res = _raw_boundary_similarity(a, b)
    if len(res["matched_sides"]) < 2:
        shift = detect_boundary_orientation_shift(a, b)
        res["orientation_shifted"] = shift["orientation_shift_suspected"]
        res["orientation_shift_type"] = shift["best_permutation"] or None
        res["orientation_permuted_matched_sides"] = shift["permuted_matched_sides"]
    else:
        res["orientation_shifted"] = False
        res["orientation_shift_type"] = None
        res["orientation_permuted_matched_sides"] = []
    return res


# ----------------------------------------------------------------------------------------
# 4. Identity comparison
# ----------------------------------------------------------------------------------------
def compare_identity(target: Dict[str, Any], cand: Dict[str, Any], cites_chain: bool = False,
                     target_plot_override: str = "", party_link: bool = False) -> Dict[str, Any]:
    """Evidence vector and disposition of one EC record against the target parcel.

    Layout / flat priority (locked): Plot/Flat/Door first, boundaries corroborate,
    survey and extent are supporting only — never sufficient alone when the target
    has an explicit plot or flat number.
    """
    match, conflict, missing = [], [], []
    t_plot = target_plot_override or target["plot"]
    s_rel = survey_relation(target["surveys"], cand["surveys"])
    target_has_unit = bool(t_plot or target.get("flat") or (target.get("doors") or []))

    if cites_chain:
        match.append("PR / remarks cite a deed in the target's title chain")
    if party_link:
        match.append("a party is an owner / party in the target's title chain")

    # plot (primary unit signal for layout house sites)
    plot_eq = plot_diff = False
    if t_plot and cand["plot"]:
        if t_plot == cand["plot"]:
            plot_eq = True
            match.append(f"plot {cand['plot']} equal")
        else:
            plot_diff = True
            conflict.append(f"plot {cand['plot']} differs from target plot {t_plot}")
    else:
        missing.append("plot")

    # survey (supporting only when target has an explicit plot/flat)
    if s_rel == "UNKNOWN":
        missing.append("survey")
    elif s_rel == "SAME":
        if target_has_unit:
            match.append(f"survey {cand['survey_raw']} same (supporting only — layout parent list may be shared)")
        else:
            match.append(f"survey {cand['survey_raw']} same")
    elif s_rel in ("PARENT", "CHILD", "SIBLING", "RELATED_BASE"):
        match.append(f"survey {cand['survey_raw']} related to target ({s_rel})")
    else:
        conflict.append(f"survey {cand['survey_raw']} unrelated to target survey")

    # flat / unit (primary for apartments)
    flat_eq = flat_diff = False
    if target["flat"] and cand["flat"]:
        if target["flat"].upper() == cand["flat"].upper():
            flat_eq = True
            match.append(f"flat {cand['flat']} equal")
        else:
            flat_diff = True
            conflict.append(f"flat {cand['flat']} differs from target flat {target['flat']}")
    elif target["flat"] or cand["flat"] or "FLAT_APARTMENT" in (target["property_class"], cand["property_class"]):
        missing.append("flat number")

    # urban identifiers (support only; renumbering is common)
    for k, label in (("town_survey", "town survey"), ("ward", "ward"), ("block", "block")):
        if target[k] and cand[k]:
            (match if target[k] == cand[k] else conflict).append(
                f"{label} {cand[k]} {'equal' if target[k] == cand[k] else 'differs'}")
    door_eq = bool(set(target["doors"]) & set(cand["doors"]))
    if target["doors"] and cand["doors"]:
        if door_eq:
            match.append("door number equal")
        else:
            missing.append("door number differs (possible municipal renumbering - not a mismatch)")

    # extent (UDS never compared with land extent; supporting only in layout/flat)
    ext_ratio = None
    if target["extent_sqft"] and cand["extent_sqft"]:
        if target["extent_kind"] != cand["extent_kind"]:
            missing.append(f"extent not comparable ({cand['extent_kind']} vs {target['extent_kind']})")
        else:
            ext_ratio = cand["extent_sqft"] / target["extent_sqft"]
            if 0.97 <= ext_ratio <= 1.03:
                if target_has_unit:
                    match.append("extent equal (supporting only — standard layout size may repeat)")
                else:
                    match.append("extent equal")
            elif ext_ratio > 1.03:
                missing.append(f"extent larger than target ({cand['extent_sqft']:.0f} sqft) - parent / larger parcel possible")
            else:
                conflict.append(f"extent smaller than target ({cand['extent_sqft']:.0f} sqft)")
    else:
        missing.append("extent")

    # boundaries (corroborating key in layouts)
    bsim = boundary_similarity(target["boundaries"], cand["boundaries"])
    if len(bsim["matched_sides"]) >= 1:
        match.append(f"boundaries agree on {len(bsim['matched_sides'])}/4 sides ({', '.join(bsim['matched_sides'])})")
    if len(bsim["missing_sides"]) == 4:
        missing.append("boundaries")
    boundary_haystack = cand.get("boundary_raw") or " ".join(
        str((cand.get("boundaries") or {}).get(k) or "") for k in ("north", "south", "east", "west")
    )
    names_target_plot = bool(t_plot) and bool(
        re.search(
            r'(?:பிளாட்|மனை|plot)\s*(?:எண்|நெ|no\.?)?[\s\.:]*' + re.escape(t_plot) + r'(?![0-9])',
            boundary_haystack,
            re.I,
        )
    )
    if names_target_plot:
        match.append(f"boundary text names target plot {t_plot} as an adjoining property (neighbour evidence)")

    # disposition
    strong_boundary = len(bsim["matched_sides"]) >= 3
    survey_ok = s_rel in ("SAME", "PARENT", "CHILD", "UNKNOWN")
    if flat_diff and (plot_eq or s_rel in ("SAME", "CHILD", "PARENT")):
        disp = "SAME_LAND_DIFFERENT_UNIT"
    elif cites_chain and not plot_diff and not flat_diff:
        disp = "SAME_PARCEL"
    elif cites_chain and plot_diff:
        # Different plot citing a chain deed — may be companion under common layout root;
        # funnel decides eliminate vs park via Master-POA / common-root narrowing.
        disp = "CONFLICTING_IDENTITY"
    elif plot_eq and survey_ok and not (ext_ratio is not None and ext_ratio < 0.97):
        # Plot match is primary; survey/extent only corroborate.
        corroborated = (
            s_rel != "UNKNOWN"
            or party_link
            or door_eq
            or bool(bsim["matched_sides"])
            or (ext_ratio is not None and 0.97 <= ext_ratio <= 1.03)
        )
        disp = "SAME_PARCEL" if corroborated else "INSUFFICIENT_EVIDENCE"
    elif plot_eq:
        disp = "CONFLICTING_IDENTITY"
    elif not t_plot or not cand["plot"]:
        # Target has an explicit plot/flat but candidate does not → never promote to SAME
        # on survey/extent alone (standard layout trap).
        cand_is_uds_or_flat = (
            cand.get("property_class") in ("FLAT_APARTMENT", "UNDIVIDED_SHARE")
            or cand.get("extent_kind") == "UDS"
            or bool(cand.get("flat"))
        )
        target_is_layout_plot = (
            target_has_unit
            and target.get("property_class") not in ("FLAT_APARTMENT", "UNDIVIDED_SHARE")
            and target.get("extent_kind") != "UDS"
        )

        def _parent_ok() -> bool:
            """Parent only when candidate looks like larger pre-subdivision land — never a
            smaller UDS/flat sale that merely cites a parent SF number."""
            if target_is_layout_plot and cand_is_uds_or_flat:
                return False
            if ext_ratio is not None and ext_ratio < 0.97:
                return False
            return True

        if target_has_unit and not cand["plot"] and not cand.get("flat"):
            if s_rel == "PARENT" or (s_rel == "SAME" and ext_ratio is not None and ext_ratio > 1.5):
                if _parent_ok():
                    disp = "PARENT_PARCEL" if (ext_ratio is None or ext_ratio > 1.03) else "INSUFFICIENT_EVIDENCE"
                else:
                    # UDS / smaller unit on a parent SF list → not our parent tract
                    disp = "UNRELATED_PARCEL"
            elif s_rel == "SIBLING":
                disp = "SIBLING_OR_REMAINDER"
            elif s_rel == "DIFFERENT":
                disp = "UNRELATED_PARCEL"
            else:
                disp = "INSUFFICIENT_EVIDENCE"
        elif strong_boundary and survey_ok and (ext_ratio is None or 0.97 <= ext_ratio <= 1.03):
            disp = "SAME_PARCEL"
        elif s_rel == "PARENT" or (s_rel == "SAME" and ext_ratio is not None and ext_ratio > 1.5):
            if _parent_ok():
                disp = "PARENT_PARCEL" if (ext_ratio is None or ext_ratio > 1.03) else "INSUFFICIENT_EVIDENCE"
            else:
                disp = "UNRELATED_PARCEL" if cand_is_uds_or_flat else "INSUFFICIENT_EVIDENCE"
        elif s_rel == "SIBLING":
            disp = "SIBLING_OR_REMAINDER"
        elif names_target_plot:
            disp = "NEIGHBOR"
        elif s_rel == "DIFFERENT":
            disp = "UNRELATED_PARCEL"
        else:
            disp = "INSUFFICIENT_EVIDENCE"
    else:  # both plots present and different — survey match alone is expected in layouts
        if names_target_plot or s_rel in ("SAME", "PARENT", "CHILD", "SIBLING", "RELATED_BASE", "UNKNOWN"):
            disp = "NEIGHBOR"
        else:
            disp = "UNRELATED_PARCEL"
    if disp == "SIBLING_OR_REMAINDER" and plot_diff:
        disp = "NEIGHBOR"
    return {
        "disposition": disp,
        "survey_relation": s_rel,
        "evidence": {"matching": match, "conflicting": conflict, "missing": missing},
        "boundary_comparison": bsim,
        "plot_eq": plot_eq,
        "plot_diff": plot_diff,
        "flat_eq": flat_eq,
        "flat_diff": flat_diff,
        "door_eq": door_eq,
        "names_target_plot": names_target_plot,
        "ext_ratio": ext_ratio,
    }


# ----------------------------------------------------------------------------------------
# 5. Engine B coverage
# ----------------------------------------------------------------------------------------
def ec_policy_years() -> int:
    """User rule: 30-35 years of EC is sufficient (default 35; AI_LEGAL_EC_POLICY_YEARS)."""
    try:
        return int(os.environ.get("AI_LEGAL_EC_POLICY_YEARS", "") or 35)
    except ValueError:
        return 35


def cited_parent_deeds(run_dir: str) -> List[Dict[str, Any]]:
    """Parent deeds Engine A fetched or saw cited (document_id, year), from the lineage graph and
    every deed extraction's PR references. Used to decide whether an OLD EC window is blocking."""
    out: Dict[str, Dict[str, Any]] = {}

    def _add(doc_id: str, year: Any, src: str):
        try:
            y = int(str(year).strip())
        except (TypeError, ValueError):
            return
        if 1800 < y < 2200 and doc_id:
            out.setdefault(f"{doc_id}", {"document_id": doc_id, "year": y, "source": src})

    g = os.path.join(run_dir, "master_lineage_graph.json")
    if os.path.exists(g):
        try:
            with open(g, "r", encoding="utf-8") as fp:
                graph = json.load(fp)
            for key, d in (graph.get("master_deeds") or {}).items():
                if isinstance(d, dict) and int(d.get("depth", 0) or 0) == 0:
                    continue
                m = re.match(r"\s*(\d+)\s*/\s*(\d{4})", str(key))
                if m:
                    _add(f"{m.group(1)}/{m.group(2)}", m.group(2), "lineage_graph")
        except Exception:
            pass
    deeds_dir = os.path.join(run_dir, "deeds")
    for root, _dirs, files in os.walk(deeds_dir) if os.path.isdir(deeds_dir) else []:
        if "02_pdf_detailed_extraction.json" not in files:
            continue
        try:
            with open(os.path.join(root, "02_pdf_detailed_extraction.json"), "r", encoding="utf-8") as fp:
                ext = json.load(fp)
        except Exception:
            continue
        for e in ext.get("entries") or []:
            for prd in ((e.get("pr_lineage") or {}).get("pr_documents") or []):
                _add(f"{prd.get('doc_no')}/{prd.get('year')}", prd.get("year"), "cited_pr_reference")
    return sorted(out.values(), key=lambda d: d["year"])


def apply_ec_coverage_policy(items: List[Dict[str, Any]], parents: List[Dict[str, Any]],
                             today: Optional[datetime] = None, years: Optional[int] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Splits failed windows / blockers into (blocking, policy_exempt).
    A failed window that ENDS before (today - years) is non-blocking unless a cited parent deed's
    year falls inside it; then it stays blocking. Anything without a usable date stays blocking.
    """
    today = today or datetime.now()
    years = years if years is not None else ec_policy_years()
    try:
        cutoff = today.replace(year=today.year - years)
    except ValueError:  # 29-Feb
        cutoff = today.replace(year=today.year - years, day=28)
    blocking, exempt = [], []
    for it in items:
        if not isinstance(it, dict):
            blocking.append(it)
            continue
        ds, de = _parse_dt(it.get("date_start")), _parse_dt(it.get("date_end"))
        if not de or de >= cutoff:
            blocking.append(it)
            continue
        hit = [p for p in parents if (ds.year if ds else 0) <= p["year"] <= de.year]
        if hit:
            blocking.append(dict(it, policy_note=f"older than {years} years but cited parent deed "
                                                 f"{', '.join(p['document_id'] for p in hit)} falls in this window - blocking"))
        else:
            exempt.append(dict(it, policy_note=f"window ends {it.get('date_end')} (before {cutoff.strftime('%d-%b-%Y')}, "
                                               f"i.e. older than {years} years) and no cited parent deed falls in it - "
                                               f"non-blocking under the 30-35 year EC rule"))
    return blocking, exempt


def _parse_dt(v: Any) -> Optional[datetime]:
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(v), fmt)
        except (TypeError, ValueError):
            pass
    return None


def _parse_cov_date(v: Any) -> Optional[datetime]:
    s = str(v or "").strip()
    if not s:
        return None
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def _extract_search_period(
    run_dir: str,
    recon: Optional[Dict[str, Any]],
    query_plan: Optional[Dict[str, Any]],
    matrix_plan: Optional[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    """Extract the real EC search period (start/end in DD-Mon-YYYY) from recorded artefacts.
    Never invents a span when no genuine dates exist."""
    def _span_from_items(items: Any) -> Optional[Tuple[str, str]]:
        starts, ends = [], []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            a = _parse_cov_date(it.get("date_start"))
            b = _parse_cov_date(it.get("date_end"))
            if a:
                starts.append(a)
            if b:
                ends.append(b)
        if starts and ends:
            return min(starts).strftime("%d-%b-%Y"), max(ends).strftime("%d-%b-%Y")
        return None

    if isinstance(recon, dict):
        sp = recon.get("search_period")
        if isinstance(sp, dict) and _parse_cov_date(sp.get("start")) and _parse_cov_date(sp.get("end")):
            return {
                "start": _parse_cov_date(sp["start"]).strftime("%d-%b-%Y"),
                "end": _parse_cov_date(sp["end"]).strftime("%d-%b-%Y"),
                "source": str(sp.get("source") or "EC_Coverage_Reconciliation.json"),
            }
        win_span = _span_from_items(recon.get("windows"))
        if win_span:
            return {"start": win_span[0], "end": win_span[1], "source": "EC_Coverage_Reconciliation.json"}

    if isinstance(query_plan, dict):
        q_items: List[Dict[str, Any]] = []
        raw_qs = query_plan.get("queries")
        qs_list = list(raw_qs.values()) if isinstance(raw_qs, dict) else list(raw_qs or [])
        for q in qs_list:
            if not isinstance(q, dict):
                continue
            if isinstance(q.get("windows"), list):
                q_items.extend(q["windows"])
            else:
                q_items.append(q)
        rest_qs = ((query_plan.get("rest_ec") or {}).get("queries") or []) if isinstance(query_plan.get("rest_ec"), dict) else []
        for q in rest_qs:
            if isinstance(q, dict):
                q_items.extend(q.get("windows") or [q])
        qp_span = _span_from_items(q_items)
        if qp_span:
            return {"start": qp_span[0], "end": qp_span[1], "source": "ec_query_plan.json"}

    if isinstance(matrix_plan, dict):
        wo_span = _span_from_items(matrix_plan.get("window_outcomes"))
        if wo_span:
            return {"start": wo_span[0], "end": wo_span[1], "source": "01_ec_search_matrix_plan.json"}
        sj_span = _span_from_items(matrix_plan.get("search_jobs"))
        if sj_span:
            return {"start": sj_span[0], "end": sj_span[1], "source": "01_ec_search_matrix_plan.json"}

    # Fallback: real date spans encoded in certified EC PDF / Master EC filenames on disk
    _win_re = re.compile(r"(\d{2}-[A-Za-z]{3}-\d{4})_to_(\d{2}-[A-Za-z]{3}-\d{4})")
    starts, ends = [], []
    for d in (
        os.path.join(run_dir, "FINAL_OUTPUT"),
        os.path.join(run_dir, "downloaded_ec_pdfs"),
        os.path.join(run_dir, "ec_engine_full_trace", "downloaded_ec_pdfs"),
    ):
        if not os.path.isdir(d):
            continue
        for fname in sorted(os.listdir(d)):
            if not fname.lower().endswith(".pdf"):
                continue
            if "deed_document_copy" in fname.lower() or "not_an_ec" in fname.lower():
                continue
            m = _win_re.search(fname)
            if m:
                a, b = _parse_cov_date(m.group(1)), _parse_cov_date(m.group(2))
                if a:
                    starts.append(a)
                if b:
                    ends.append(b)
    if starts and ends:
        return {
            "start": min(starts).strftime("%d-%b-%Y"),
            "end": max(ends).strftime("%d-%b-%Y"),
            "source": "ec_pdf_filenames",
        }
    return None


def load_coverage(run_dir: str, ledger: Dict[str, Any]) -> Dict[str, Any]:
    """
    Single-source-of-truth EC coverage loader for Engine C.

    Priority:
      1. ``FINAL_OUTPUT/EC_Coverage_Reconciliation.json`` (authoritative when present so
         Engine C and Engine B / ``Bundle_Manifest.json`` never disagree).
      2. ``ec_query_plan.json`` (evaluated via Engine B's ``ec_final_output`` rules when
         reconciliation has not been written yet).
      3. Legacy fallback: ``01_ec_search_matrix_plan.json`` + ``ledger.audit_status`` /
         ``ledger.audit_blockers`` (for unit tests and runs without a query plan).
    """
    sources: List[str] = []
    cov_warnings: List[Dict[str, Any]] = []
    status = ledger.get("audit_status")
    blockers = list(ledger.get("audit_blockers") or [])
    if status:
        sources.append("master_ledger.audit_status")

    recon_path = os.path.join(run_dir, "FINAL_OUTPUT", "EC_Coverage_Reconciliation.json")
    recon: Optional[Dict[str, Any]] = None
    if os.path.isfile(recon_path):
        try:
            with open(recon_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict) and data.get("coverage"):
                recon = data
                sources.append(os.path.relpath(recon_path, run_dir))
        except Exception as e:
            blockers.append({"type": "COVERAGE_AUDIT_UNREADABLE", "reason": str(e)})

    query_plan: Optional[Dict[str, Any]] = None
    for cand in (
        os.path.join(run_dir, "ec_query_plan.json"),
        os.path.join(run_dir, "ec_engine_full_trace", "ec_query_plan.json"),
    ):
        if os.path.isfile(cand):
            try:
                with open(cand, "r", encoding="utf-8") as fp:
                    qp_data = json.load(fp)
                if isinstance(qp_data, dict):
                    query_plan = qp_data
                    if not recon:
                        sources.append(os.path.relpath(cand, run_dir))
                    break
            except Exception:
                pass

    matrix_plan: Optional[Dict[str, Any]] = None
    plan_path = None
    for cand in (os.path.join(run_dir, "ec_engine_full_trace", "01_ec_search_matrix_plan.json"),
                 os.path.join(run_dir, "01_ec_search_matrix_plan.json")):
        if os.path.exists(cand):
            plan_path = cand
            break
    if plan_path:
        try:
            with open(plan_path, "r", encoding="utf-8") as fp:
                matrix_plan = json.load(fp)
            if not recon:
                sources.append(os.path.relpath(plan_path, run_dir))
            cov_warnings = (matrix_plan or {}).get("coverage_warnings") or []
        except Exception as e:  # unreadable audit file is itself a coverage gap
            if not recon:
                blockers.append({"type": "COVERAGE_AUDIT_UNREADABLE", "reason": str(e)})

    search_period = _extract_search_period(run_dir, recon, query_plan, matrix_plan)
    parents = cited_parent_deeds(run_dir)
    pol_years = ec_policy_years()

    # Path 1: Authoritative EC_Coverage_Reconciliation.json exists
    if recon is not None:
        recon_cov = str(recon.get("coverage") or "").upper()
        recon_wins = list(recon.get("windows") or [])
        recon_remaining = list(recon.get("remaining") or [])
        recon_blockers = list(recon.get("open_blockers") or [])
        if not recon_blockers and recon_cov != "COMPLETE":
            recon_blockers = list(blockers)
        verified_statuses = {"MATCHED", "NIL_VERIFIED"}
        failed_wins = [w for w in recon_wins if str(w.get("status") or "").upper() not in verified_statuses]
        by_type: Dict[str, int] = {}
        by_reason: Dict[str, int] = {}
        for b in recon_blockers:
            if isinstance(b, dict):
                t = str(b.get("type") or "UNSPECIFIED")
                by_type[t] = by_type.get(t, 0) + 1
                rk = str(b.get("reason") or t).split(":")[0]
                by_reason[rk] = by_reason.get(rk, 0) + 1
        for w in failed_wins:
            st = str(w.get("status") or "UNVERIFIED")
            by_reason[st] = by_reason.get(st, 0) + 1
        if recon_cov == "COMPLETE":
            verdict = "COMPLETE"
        else:
            verdict = "INCOMPLETE"
            if not by_reason and recon_remaining:
                by_reason[recon_cov or "INCOMPLETE"] = len(recon_remaining)
        return {
            "coverage_verdict": verdict,
            "engine_b_audit_status": status or recon_cov or "NOT_REPORTED",
            "reconciliation_coverage": recon_cov,
            "audit_sources": sources,
            "search_period": search_period,
            "blocker_count": len(recon_blockers),
            "blockers_by_type": by_type,
            "failure_reasons": by_reason,
            "failed_window_count": len(failed_wins),
            "window_count": len(recon_wins),
            "failed_jobs": [],
            "reconciliation_remaining": recon_remaining,
            "cleared_blockers_count": len(recon.get("cleared_blockers") or []),
            "note": ("A portal search that failed or was not executed is NOT evidence that no "
                     "transaction exists for that period / survey.") if verdict not in ("COMPLETE", "COMPLETE_WITHIN_POLICY") else "",
            "policy": {"rule": f"{pol_years}-year EC search is sufficient; older failed windows are non-blocking unless a cited parent deed falls in them",
                       "years": pol_years, "cited_parent_deeds": parents,
                       "policy_exempt_windows": [],
                       "blocking_count_before_policy": len(recon_blockers) + len(failed_wins)},
            "coverage_warnings": cov_warnings,
        }

    # Path 2: ec_query_plan.json exists (without EC_Coverage_Reconciliation.json yet)
    if query_plan is not None:
        try:
            _eng_b = os.path.join(os.path.dirname(_HERE), "engine_b")
            if _eng_b not in sys.path:
                sys.path.insert(0, _eng_b)
            import ec_final_output as _efo
            q_wins = _efo._collect_windows(query_plan, ledger)
            if q_wins:
                rem_blockers, _cleared = _efo._reconcile_prior_blockers(blockers, q_wins)
                q_complete = _efo._coverage_complete(q_wins) and not rem_blockers
                failed_q = [w for w in q_wins if w.get("status") not in (_efo.MATCHED, _efo.NIL_VERIFIED)]
                by_type_q: Dict[str, int] = {}
                by_reason_q: Dict[str, int] = {}
                for b in rem_blockers:
                    if isinstance(b, dict):
                        t = str(b.get("type") or "UNSPECIFIED")
                        by_type_q[t] = by_type_q.get(t, 0) + 1
                        rk = str(b.get("reason") or t).split(":")[0]
                        by_reason_q[rk] = by_reason_q.get(rk, 0) + 1
                for w in failed_q:
                    st = str(w.get("status") or "UNVERIFIED")
                    by_reason_q[st] = by_reason_q.get(st, 0) + 1
                verdict_q = "COMPLETE" if q_complete else "INCOMPLETE"
                return {
                    "coverage_verdict": verdict_q,
                    "engine_b_audit_status": status or ("VERIFIED_EXHAUSTIVE" if q_complete else "INCOMPLETE"),
                    "audit_sources": sources,
                    "search_period": search_period,
                    "blocker_count": len(rem_blockers),
                    "blockers_by_type": by_type_q,
                    "failure_reasons": by_reason_q,
                    "failed_window_count": len(failed_q),
                    "window_count": len(q_wins),
                    "failed_jobs": [],
                    "note": ("A portal search that failed or was not executed is NOT evidence that no "
                             "transaction exists for that period / survey.") if verdict_q != "COMPLETE" else "",
                    "policy": {"rule": f"{pol_years}-year EC search is sufficient; older failed windows are non-blocking unless a cited parent deed falls in them",
                               "years": pol_years, "cited_parent_deeds": parents,
                               "policy_exempt_windows": [],
                               "blocking_count_before_policy": len(rem_blockers) + len(failed_q)},
                    "coverage_warnings": cov_warnings,
                }
        except Exception:
            pass

    # Path 3: Legacy fallback (01_ec_search_matrix_plan.json + ledger.audit_status)
    windows: List[Dict[str, Any]] = []
    if isinstance(matrix_plan, dict):
        windows = matrix_plan.get("window_outcomes") or []
        if matrix_plan.get("audit_status") and (not status or matrix_plan["audit_status"] != "VERIFIED_EXHAUSTIVE"):
            status = matrix_plan["audit_status"] if status in (None, "", "VERIFIED_EXHAUSTIVE") else status
        seen = {json.dumps(b, sort_keys=True, ensure_ascii=False) for b in blockers}
        for b in matrix_plan.get("audit_blockers") or []:
            k = json.dumps(b, sort_keys=True, ensure_ascii=False)
            if k not in seen:
                blockers.append(b)
                seen.add(k)

    failed_all = [w for w in windows if w.get("outcome") == "FAILED"]
    blockers_all = blockers
    blockers, exempt_b = apply_ec_coverage_policy(blockers_all, parents, years=pol_years)
    failed, exempt_w = apply_ec_coverage_policy(failed_all, parents, years=pol_years)
    policy_exempt = []
    _seen_ex = set()
    for it in exempt_b + exempt_w:
        k = (it.get("job_id"), it.get("date_start"), it.get("date_end"))
        if k not in _seen_ex:
            _seen_ex.add(k)
            policy_exempt.append({"job_id": it.get("job_id"), "date_start": it.get("date_start"), "date_end": it.get("date_end"),
                                  "reason": it.get("reason"), "policy_note": it.get("policy_note")})
    by_type = {}
    for b in blockers:
        t = b.get("type") if isinstance(b, dict) else "UNSPECIFIED"
        by_type[t or "UNSPECIFIED"] = by_type.get(t or "UNSPECIFIED", 0) + 1
    by_reason = {}
    failed_jobs: Dict[str, Dict[str, Any]] = {}
    seen_win: Set[Tuple[Any, Any, Any]] = set()

    for b in blockers + failed:
        if not isinstance(b, dict):
            continue
        key = (b.get("job_id"), b.get("date_start"), b.get("date_end"))
        if b.get("job_id") and key in seen_win:
            continue
        seen_win.add(key)
        r_key = str(b.get("reason") or b.get("type") or "").split(":")[0]
        by_reason[r_key] = by_reason.get(r_key, 0) + 1
        jid = b.get("job_id")
        if jid and (b.get("type") in (None, "EC_WINDOW_NOT_CERTIFIED", "EC_JOB_NOT_EXECUTED") or b.get("outcome") == "FAILED"):
            j = failed_jobs.setdefault(jid, {"job_id": jid, "windows": 0, "earliest": None, "latest": None, "reasons": set()})
            j["windows"] += 1
            j["reasons"].add(r_key)
            for k in ("date_start", "date_end"):
                dv = _parse_cov_date(b.get(k) or "")
                if dv:
                    if j["earliest"] is None or dv < _parse_cov_date(j["earliest"]):
                        j["earliest"] = b[k]
                    if j["latest"] is None or dv > _parse_cov_date(j["latest"]):
                        j["latest"] = b[k]
    if not status and not windows:
        verdict = "UNKNOWN"
    elif status == "VERIFIED_EXHAUSTIVE" and not blockers and not failed:
        verdict = "COMPLETE"
    elif status in ("VERIFIED_EXHAUSTIVE", "INCOMPLETE_UNRESOLVED_PARCEL") and not blockers and not failed and policy_exempt:
        verdict = "COMPLETE_WITHIN_POLICY"
    else:
        verdict = "INCOMPLETE"
    return {
        "coverage_verdict": verdict,
        "engine_b_audit_status": status or "NOT_REPORTED",
        "audit_sources": sources,
        "search_period": search_period,
        "blocker_count": len(blockers),
        "blockers_by_type": by_type,
        "failure_reasons": by_reason,
        "failed_window_count": len(failed),
        "window_count": len(windows),
        "failed_jobs": [dict(v, reasons=sorted(v["reasons"])) for v in failed_jobs.values()],
        "note": ("A portal search that failed or was not executed is NOT evidence that no "
                 "transaction exists for that period / survey.") if verdict not in ("COMPLETE", "COMPLETE_WITHIN_POLICY") else "",
        "policy": {"rule": f"{pol_years}-year EC search is sufficient; older failed windows are non-blocking unless a cited parent deed falls in them",
                   "years": pol_years, "cited_parent_deeds": parents,
                   "policy_exempt_windows": policy_exempt,
                   "blocking_count_before_policy": len(blockers_all) + len(failed_all)},
        "coverage_warnings": cov_warnings,
    }
