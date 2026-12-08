"""Shared identity helpers for Engine A extraction and Engine C scrutiny.

Prefers explicit flat / plot / ward / block / town-survey / floor values found in
schedule remarks over weak structured fields or leftover defaults (historically
plot "26"). Party repair keeps full names together and treats (முக.) / (முத.)
as relationship markers, not separate parties.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


# Tamil letters commonly used as Latin initialisms on TN registration documents
# (ஏஜே = AJ, சி = C, டி.எஸ் = T.S., etc.).
_TA_INITIAL = {
    "ஏ": "A", "ஏய்": "A", "ஆ": "A",
    "பி": "B",
    "சி": "C",
    "டி": "D",
    "ஈ": "E", "இ": "E",
    "எஃப்": "F",
    "ஜி": "G",
    "எச்": "H", "எச்சு": "H",
    "ஐ": "I",
    "ஜே": "J", "ஜெ": "J",
    "கே": "K",
    "எல்": "L",
    "எம்": "M",
    "என்": "N",
    "ஓ": "O",
    "பி": "P",  # last wins for பி — resolved contextually below
    "க்யூ": "Q",
    "ஆர்": "R",
    "எஸ்": "S",
    "டி": "T",
    "யூ": "U",
    "வி": "V",
    "டபிள்யூ": "W",
    "எக்ஸ்": "X",
    "வை": "Y",
    "இசட்": "Z", "ஜெட்": "Z",
}

# பி is B or P; டி is D or T. For ward/block single letters we keep a preferred map
# and also accept the alternative when matching.
_TA_INITIAL_PREFERRED = {
    "ஏ": "A", "ஏய்": "A", "ஆ": "A",
    "பி": "B",
    "சி": "C",
    "டி": "T",  # T.S. / ward letters; D is rare as a lone டி
    "ஈ": "E", "இ": "E", "எ": "E",
    "எஃப்": "F",
    "ஜி": "G",
    "எச்": "H",
    "ஐ": "I",
    "ஜே": "J", "ஜெ": "J",
    "கே": "K",
    "எல்": "L",
    "எம்": "M",
    "என்": "N",
    "ஓ": "O",
    "ஆர்": "R",
    "எஸ்": "S",
    "யூ": "U",
    "வி": "V",
}

AGENT_TAG_RE = re.compile(
    r"\(\s*(?P<tag>முக(?:வர்)?|முத(?:ல்வர்)?|PoA|GPA|P\.?\s*A\.?|MD)\s*\.?\s*\)",
    re.I,
)
ROLE_ONLY_RE = re.compile(
    r"^\(?\s*(?:முக(?:வர்)?|முத(?:ல்வர்)?|PoA|GPA|P\.?\s*A\.?|MD)\s*\.?\s*\)?$",
    re.I,
)
COMPANY_CONT_RE = re.compile(
    r"^(?:\)|P\)|P\s*\)|&\s*CO\.?|PVT\.?|PRIVATE|LTD\.?|LIMITED|LLC|INC\.?|"
    r"லிமிடெட்|லிமிெடட்|பிரைவேட்)\b",
    re.I,
)
ORG_SUFFIX_RE = re.compile(
    r"\b(?:PVT\.?|PRIVATE|LTD\.?|LIMITED|LLC|LLP|INC\.?|லிமிடெட்|லிமிெடட்|பிரைவேட்)\b",
    re.I,
)

_PLOT_FLAT_LABEL = (
    r"(?:ப்ளாட்|பிளாட்|மனை|மைன|Flat|Plot|அடுக்குமாடி(?:க்|\s*குடியிருப்பு)?)"
    r"\s*(?:எண்|நெ|நம்பர்|No\.?|Number)?"
)


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def tamil_initialism_to_latin(token: str) -> str:
    """Decode a short Tamil initialism such as ஏஜே or சி into Latin letters (AJ, C)."""
    t = _ws(token).replace(".", "").replace(" ", "")
    if not t:
        return ""
    if re.fullmatch(r"[A-Za-z0-9\-]+", t):
        return t.upper()
    out = []
    i = 0
    # longest-first
    keys = sorted(_TA_INITIAL_PREFERRED.keys(), key=len, reverse=True)
    while i < len(t):
        matched = False
        for k in keys:
            if t.startswith(k, i):
                out.append(_TA_INITIAL_PREFERRED[k])
                i += len(k)
                matched = True
                break
        if not matched:
            # leftover vowel/consonant sign: skip
            if t[i] in "்ாிீுூெேைொோௌ":
                i += 1
                continue
            return ""  # not a clean initialism
    return "".join(out)


def normalize_ward(raw: str) -> str:
    """Display form of a ward: Latin initials when the Tamil is an initialism (ஏஜே → AJ)."""
    t = _ws(raw).strip(" ,.-")
    if not t:
        return ""
    latin = tamil_initialism_to_latin(t)
    if latin and 1 <= len(latin) <= 4:
        return latin
    if re.fullmatch(r"[A-Za-z]{1,4}", t):
        return t.upper()
    if re.fullmatch(r"[0-9]{1,4}", t):
        return t.lstrip("0") or "0"
    return t


def normalize_unit(raw: str) -> str:
    """Canonical unit id: 'சி-1319' / 'C-1319' / 'C 1319' → 'C-1319'."""
    t = _ws(raw)
    if not t or t in ("-", "0", ".", "none", "None"):
        return ""
    t = t.replace("–", "-").replace("—", "-")
    m = re.match(
        r"^([A-Za-z\u0B80-\u0BFF]{1,4})\s*[\-\.]?\s*([0-9]{1,6}[A-Za-z]?)$",
        t,
    )
    if m:
        prefix = tamil_initialism_to_latin(m.group(1)) or m.group(1).upper()
        return f"{prefix}-{m.group(2).upper()}"
    m = re.match(r"^([0-9]{1,6})\s*([A-Za-z])?$", t)
    if m:
        return (m.group(1) + (m.group(2) or "")).upper()
    return t.upper()


def units_equal(a: str, b: str) -> bool:
    na, nb = normalize_unit(a), normalize_unit(b)
    return bool(na and nb and na == nb)


def parse_remarks_identity(text: str) -> Dict[str, str]:
    """Pull explicit flat/plot/ward/block/TS/floor/apartment/UDS cues from remarks text.

    Searches remarks only (not boundary text: neighbouring plots live there).
    When schedule_remarks_full has Boundary Details pasted in, that section is stripped
    first so east/west neighbour plot numbers cannot override the deed's own plot.
    """
    t = _ws(text)
    out: Dict[str, str] = {}
    if not t:
        return out
    # Drop appended boundary blocks — neighbour plot numbers are not the subject unit.
    t = re.split(
        r"(?i)Boundary\s*Details\s*:|எல்லை\s*விவர(?:ங்கள்)?\s*:",
        t,
        maxsplit=1,
    )[0].strip()
    if not t:
        return out

    # Town survey (டி.எஸ் / T.S. / நகர அளவை)
    m = re.search(
        r"(?:டி\s*\.?\s*எஸ்(?:\s*\.?\s*எல்(?:\s*\.?\s*ஆர்)?)?|T\.?\s*S\.?(?:\s*L\.?\s*R\.?)?|TSLR|town\s*survey|நகர\s*அளவை)"
        r"[^0-9]{0,40}?([0-9]+(?:/[0-9A-Za-z]+)?)",
        t,
        re.I,
    )
    if m:
        out["town_survey"] = m.group(1)

    # Ward: keep the literal token; do not phonetic-key it (ஏஜே must not become 'esa')
    m = re.search(
        r"(?:வார்டு|ward)\s*(?:எண்|no\.?)?[\s\.:\-]*"
        r"([A-Za-z]{1,4}|[0-9]{1,4}|[\u0B80-\u0BFF]{1,8}(?:\.[\u0B80-\u0BFF]{1,4})*)",
        t,
        re.I,
    )
    if m:
        out["ward_raw"] = m.group(1).strip(" ,.")
        out["ward"] = normalize_ward(out["ward_raw"])

    # Revenue / TSLR block: "புதிய பிளாக் 2" or "Block 2"
    m = re.search(
        r"(?:புதிய\s*)?(?:பிளாக்|block)\s*(?:எண்|no\.?)?[\s\.:\-]*([0-9]{1,5})(?!\s*சதுர)",
        t,
        re.I,
    )
    if m:
        out["block"] = m.group(1).lstrip("0") or "0"

    # Building block of an apartment: "சி.பிளாக்" / "C Block" / "Block C"
    # Require a dot (சி.பிளாக்) or a Latin letter + Block; do not steal "புதிய பிளாக் 2".
    m = re.search(
        r"(?:^|[\s,;])([A-Za-z]|[\u0B80-\u0BFF]{1,3})\s*\.\s*(?:பிளாக்|block)(?![A-Za-z0-9\u0B80-\u0BFF])",
        t,
        re.I,
    )
    if not m:
        m = re.search(r"\b([A-Za-z])\s+Block\b", t, re.I)
    if not m:
        m = re.search(r"\bBlock\s*([A-Za-z])\b", t, re.I)
    if m:
        token = m.group(1)
        if not token.isdigit():
            latin = tamil_initialism_to_latin(token) or token.upper()
            if re.fullmatch(r"[A-Z]", latin):
                out["building_block"] = latin

    # Floor: "13வது தளத்தில்" / "13th floor" / "தரை தளம்" / "Ground Floor" / "First Floor"
    m = re.search(
        r"([0-9]{1,2})\s*(?:வது|ம்|-?வது|th|st|nd|rd)?\s*(?:தளத்தில்|தளம்|floor)(?![A-Za-z0-9\u0B80-\u0BFF])",
        t,
        re.I,
    )
    if m:
        out["floor"] = m.group(1)
    elif re.search(r"(?:தரை\s*தளம்|ground\s*floor|base\s*floor)", t, re.I):
        out["floor"] = "G"
    else:
        ord_m = re.search(
            r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+floor\b",
            t,
            re.I,
        )
        if ord_m:
            _ORD = {
                "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
                "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
            }
            out["floor"] = _ORD[ord_m.group(1).lower()]


    # Plot / flat number. Letter-prefixed ids (சி-1319, C-1319) beat a bare integer.
    unit_rx = re.compile(
        _PLOT_FLAT_LABEL
        + r"[\s\.:]*"
        r"([A-Za-z\u0B80-\u0BFF]{1,4}\s*[\-\.]?\s*[0-9]{1,6}[A-Za-z]?|[0-9]{1,6}[A-Za-z]?)",
        re.I,
    )
    lettered = []
    bare = []
    labels = []
    for m in unit_rx.finditer(t):
        val = _ws(m.group(1)).replace(".", "-")
        label = m.group(0)
        if re.search(r"[A-Za-z\u0B80-\u0BFF]", val) and re.search(r"[0-9]", val):
            lettered.append(val)
        else:
            bare.append(val)
        labels.append(label.lower())
    chosen = (lettered[-1] if lettered else (bare[-1] if bare else ""))
    if chosen:
        unit = normalize_unit(chosen)
        out["unit_raw"] = chosen
        out["unit"] = unit
        # If the cue was a flat / apartment label, or the unit is letter-prefixed, prefer flat
        cue = " ".join(labels)
        if re.search(r"flat|அடுக்குமாடி", cue, re.I) or lettered:
            out["flat"] = unit
        if re.search(r"plot|ப்ளாட்|பிளாட்|மனை|மைன", cue, re.I):
            out["plot"] = unit
        if "flat" not in out and "plot" not in out:
            out["flat"] = unit

    # Apartment / complex name: tokens immediately before "என்ற அடுக்குமாடி",
    # stopping at a clause-break (comma, கட்டுப்பட்ட, நிலத்தில், ...).
    m = re.search(r"(.{0,80}?)என்ற\s+அடுக்குமாடி", t)
    if m:
        chunk = m.group(1)
        parts = re.split(r"(?:கட்டுப்பட்ட|நிலத்தில்|ஆகியவற்றில்|ஆகிய|முழு|கொண்ட|பரப்பளவு|,)\s*", chunk)
        name = _ws(parts[-1] if parts else "")
        name = re.sub(r"^(?:என்ற)\s+", "", name)
        if 1 <= len(name.split()) <= 6 and len(name) >= 3:
            out["apartment_name"] = name
    if not out.get("apartment_name"):
        m = re.search(r"([A-Za-z][A-Za-z0-9\. ]{2,60})\s+Apartment(?:s)?", t, re.I)
        if m:
            out["apartment_name"] = _ws(m.group(1))
    if not out.get("apartment_name"):
        # "North block Sinthu Bairavi in which Flat No.4…" / "building known as X"
        m = re.search(
            r"(?:(?:North|South|East|West)\s+)?(?:block|wing)\s+"
            r"([A-Za-z][A-Za-z0-9\.\' ]{2,50}?)"
            r"(?=\s+in\s+which|\s+Flat|\s+with\b|\s*,|\s*$)",
            t,
            re.I,
        )
        if not m:
            m = re.search(
                r"(?:building|apartment|complex)\s+(?:known\s+as|named|called)\s+"
                r"([A-Za-z][A-Za-z0-9\.\' ]{2,50}?)"
                r"(?=\s+in\s+which|\s+Flat|\s+,|\s+with\b|\s*$)",
                t,
                re.I,
            )
        if not m:
            m = re.search(
                r"\b([A-Za-z][A-Za-z0-9\.\' ]{2,40}?)\s+Flats?\b",
                t,
                re.I,
            )
        if m:
            name = _ws(m.group(1))
            # Drop trailing direction/utility noise
            name = re.sub(
                r"\b(?:Flat|Floor|Door|Pathway|Steps|Common|Electric|Meter)\b.*$",
                "",
                name,
                flags=re.I,
            ).strip(" ,.-")
            if 1 <= len(name.split()) <= 6 and len(name) >= 3:
                out["apartment_name"] = name

    # Door numbers (English + Tamil). Prefer New Door when both appear.
    m = re.search(
        r"(?:New\s+)?Door\s*No\.?\s*:?\s*([0-9][0-9A-Za-z/\-]*)",
        t,
        re.I,
    )
    if m:
        out["door"] = m.group(1).strip("-/")
        if re.search(r"(?i)New\s+Door\s*No", m.group(0)):
            out["new_door"] = out["door"]
    m_old = re.search(
        r"Old\s+Door\s*No\.?\s*:?\s*([0-9][0-9A-Za-z/\-]*)",
        t,
        re.I,
    )
    if m_old:
        out["old_door"] = m_old.group(1).strip("-/")
    if not out.get("door"):
        m = re.search(
            r"கதவு\s*(?:எண்|நெ|நம்பர்)[\s\.:]*([0-9][0-9A-Za-z/\-]*)",
            t,
        )
        if m:
            out["door"] = m.group(1).strip("-/")

    # UDS extent
    m = re.search(
        r"(?:பொதுவில்\s*)?(?:பிரிபடாத|பிரிக்கப்படாத|உரிமையற்ற\s*பங்கு|உரிமை(?:யற்ற)?\s*பங்கு|undivided(?:\s+share)?|\buds\b)"
        r"[^0-9]{0,24}?([0-9]+(?:\.[0-9]+)?)\s*(?:சதுர\s*அடி|சதுரடி|sq\.?\s*ft|sft)",
        t,
        re.I,
    )
    if m:
        out["uds_sqft"] = m.group(1)

    # Super built-up: "1250சதுரடியில் கட்டப்பட்டுள்ள" (do not grab the UDS figure)
    m = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:சதுரடியில்|சதுர\s*அடியில்)\s*கட்டப்பட்டுள்ள",
        t,
    )
    if not m:
        m = re.search(
            r"([0-9]+(?:\.[0-9]+)?)\s*(?:சதுரடி|சதுர\s*அடி)\s*பரப்பளவு",
            t,
        )
    if not m:
        m = re.search(
            r"([0-9]+(?:\.[0-9]+)?)\s*(?:sq\.?\s*ft|sft)\s+(?:super\s*)?built[\-\s]*up",
            t,
            re.I,
        )
    if m:
        out["built_up_sqft"] = m.group(1)

    if (
        out.get("flat")
        or out.get("floor")
        or out.get("apartment_name")
        or out.get("uds_sqft")
        or out.get("door")
        or re.search(r"அடுக்குமாடி|apartment|\bflats?\b|undivided|\buds\b|பிரிபடாத", t, re.I)
    ):
        out["is_flat"] = "true"
    return out


def is_apartment_uds_mode(fp: Dict[str, Any], remarks: str = "") -> bool:
    if not fp and not remarks:
        return False
    fp = fp or {}
    if fp.get("property_class") in ("FLAT_APARTMENT", "UNDIVIDED_SHARE"):
        return True
    if str(fp.get("extent_kind") or "").upper() == "UDS":
        return True
    if fp.get("flat") or fp.get("floor") or fp.get("apartment_name"):
        return True
    ident = parse_remarks_identity(remarks)
    return ident.get("is_flat") == "true"


def apply_remarks_to_schedule(sched: Dict[str, Any]) -> Dict[str, Any]:
    """Fill empty (or weak) schedule identity fields from remarks. Mutates and returns sched."""
    if not isinstance(sched, dict):
        return sched
    rem = str(sched.get("schedule_remarks_full") or "")
    ident = parse_remarks_identity(rem)
    if not ident:
        return sched

    if ident.get("flat") and not _filled(sched.get("flat_no")):
        sched["flat_no"] = ident["flat"]
    weak_plot = (not _filled(sched.get("plot_no"))) or bool(
        re.search(r"(?i)^(?:plot|flat|மனை|பிளாட்|ப்ளாட்)\s", str(sched.get("plot_no") or ""))
    )
    if ident.get("plot") and weak_plot:
        sched["plot_no"] = ident["plot"]
    elif ident.get("flat") and weak_plot:
        # Deed often labels a flat/unit as "plot" (e.g. ப்ளாட் எண் சி-1319)
        sched["plot_no"] = ident["flat"]
    if ident.get("floor") and not _filled(sched.get("floor_no")):
        sched["floor_no"] = ident["floor"]
    if ident.get("ward") and not _filled(sched.get("ward_no")):
        sched["ward_no"] = ident["ward"]
    if ident.get("block") and not _filled(sched.get("block_no")):
        sched["block_no"] = ident["block"]
    if ident.get("town_survey") and not _filled(sched.get("town_survey_no")):
        sched["town_survey_no"] = ident["town_survey"]
    if ident.get("building_block"):
        sched["building_block"] = ident["building_block"]
    if ident.get("apartment_name") and not _filled(sched.get("apartment_name")):
        sched["apartment_name"] = ident["apartment_name"]
    if ident.get("door"):
        if not _filled(sched.get("door_no")):
            sched["door_no"] = ident["door"]
            sched.setdefault("door_no_source", "SCHEDULE_REMARKS")
        if ident.get("new_door") and not _filled(sched.get("new_door_no")):
            sched["new_door_no"] = ident["new_door"]
        elif not ident.get("new_door") and not _filled(sched.get("new_door_no")) and not _filled(sched.get("old_door_no")):
            # Bare "Door No." in English remarks → treat as new_door when empty
            sched["new_door_no"] = ident["door"]
    if ident.get("old_door") and not _filled(sched.get("old_door_no")):
        sched["old_door_no"] = ident["old_door"]

    fd = dict(sched.get("flat_details") or {})
    is_flat = ident.get("is_flat") == "true" or bool(fd.get("is_flat")) or _filled(sched.get("flat_no"))
    if is_flat:
        fd["is_flat"] = True
        if ident.get("flat"):
            fd["flat_no"] = ident["flat"]
        if ident.get("floor"):
            fd["floor_no"] = ident["floor"]
        if ident.get("building_block"):
            fd["block_no"] = ident.get("building_block")
        if ident.get("ward"):
            fd["ward_no"] = ident["ward"]
        if ident.get("uds_sqft"):
            try:
                fd["undivided_share_land_sqft"] = float(ident["uds_sqft"])
            except ValueError:
                pass
        if ident.get("built_up_sqft"):
            try:
                fd["super_built_up_area_sqft"] = float(ident["built_up_sqft"])
            except ValueError:
                pass
        if ident.get("apartment_name"):
            fd["apartment_name"] = ident["apartment_name"]
        if ident.get("door"):
            fd["door_no"] = ident["door"]
        # Prefer the unit as flat_no even when the portal typed the property as Plot
        if ident.get("flat") and not _filled(sched.get("flat_no")):
            sched["flat_no"] = ident["flat"]
        sched["flat_details"] = fd
    return sched


def _filled(v: Any) -> bool:
    s = str(v or "").strip()
    return bool(s) and s not in ("-", "0", "None")


def format_target_caption(doc_id: str, fp: Dict[str, Any]) -> str:
    """Human-readable report header; never invents Plot 26 or ward 'esa'."""
    parts = [f"Doc {doc_id}"] if doc_id else []
    if fp.get("flat"):
        parts.append(f"Flat {fp['flat']}")
    elif fp.get("plot"):
        parts.append(f"Plot No. {fp['plot']}")
    if fp.get("building_block"):
        parts.append(f"{fp['building_block']} Block")
    if fp.get("floor"):
        fl = str(fp["floor"])
        parts.append("Ground floor" if fl in ("G", "0") else f"{fl} floor")
    if fp.get("ward"):
        parts.append(f"Ward {fp['ward']}")
    if fp.get("block"):
        parts.append(f"Block {fp['block']}")
    if fp.get("town_survey"):
        parts.append(f"TS {fp['town_survey']}")
    sf = fp.get("survey_raw") or fp.get("survey_number") or ""
    ext = fp.get("extent_sqft")
    kind = str(fp.get("extent_kind") or "")
    if sf or ext:
        ext_s = ""
        if ext not in (None, "", 0, 0.0):
            try:
                ext_s = f"{float(ext):g} sqft"
            except (TypeError, ValueError):
                ext_s = f"{ext} sqft"
            if kind.upper() == "UDS":
                ext_s += " UDS"
        if sf and ext_s:
            parts.append(f"SF {sf} ({ext_s})")
        elif sf:
            parts.append(f"SF {sf}")
        elif ext_s:
            parts.append(ext_s)
    if fp.get("apartment_name"):
        parts.append(fp["apartment_name"])
    return " | ".join(parts)


# --------------------------------------------------------------------------------------
# Party repair
# --------------------------------------------------------------------------------------

_RELATION_FROM_TAG = {
    "முக": "POWER_AGENT",
    "முகவர்": "POWER_AGENT",
    "poa": "POWER_AGENT",
    "gpa": "POWER_AGENT",
    "p.a": "POWER_AGENT",
    "p.a.": "POWER_AGENT",
    "pa": "POWER_AGENT",
    "முத": "AUTHORIZED_SIGNATORY",
    "முதல்வர்": "AUTHORIZED_SIGNATORY",
    "md": "AUTHORIZED_SIGNATORY",
}


def relationship_from_tag(tag: str) -> str:
    t = (tag or "").strip().replace(" ", "").lower().rstrip(".")
    # Tamil keys are case-sensitive in the map (we stored lowercase latin only)
    for k, v in _RELATION_FROM_TAG.items():
        if t == k.lower() or t.startswith(k.lower()):
            return v
    if t.startswith("முக"):
        return "POWER_AGENT"
    if t.startswith("முத"):
        return "AUTHORIZED_SIGNATORY"
    return "POWER_AGENT"


def _party_text(p: Any) -> str:
    if isinstance(p, dict):
        return _ws(str(p.get("raw") or p.get("name") or ""))
    return _ws(str(p or ""))


def _should_stitch_party(prev: str, curr: str) -> bool:
    prev, curr = _ws(prev), _ws(curr)
    if not prev or not curr:
        return False
    if curr in (")", "(", "(P)", "(P"):
        return True
    if ROLE_ONLY_RE.match(curr):
        return True
    if COMPANY_CONT_RE.match(curr):
        return True
    if prev.endswith((",", "-", "/", "&", "(")) or re.search(r"\(P\s*$", prev):
        return True
    # "Given names," + "Surname(முக.)"
    if AGENT_TAG_RE.search(curr) and not AGENT_TAG_RE.search(prev) and len(curr.split()) <= 4:
        return True
    return False


def annotate_party_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Keep the full name; lift (முக.) / (முத.) into a relationship field."""
    raw = _party_text(entry)
    rel = ""
    tags = list(AGENT_TAG_RE.finditer(raw))
    if tags:
        rel = relationship_from_tag(tags[-1].group("tag"))
    name = entry.get("name") or raw
    # Do not drop the surname; only make a clean display name without forcing a split
    clean_name = AGENT_TAG_RE.sub("", name).strip(" ,")
    clean_name = re.sub(r"\s+", " ", clean_name).strip()
    out = dict(entry)
    if clean_name:
        out["name"] = clean_name
    if rel:
        out["relationship"] = rel
        out["relationship_tag"] = tags[-1].group(0) if tags else ""
    if raw:
        out["raw"] = raw
    return out



def _tidy_party_text(s: str) -> str:
    """Drop a dangling unmatched closing parenthesis left by a split cell (e.g. 'LTD)')."""
    s = _ws(s)
    while s.endswith(")") and s.count("(") < s.count(")"):
        s = s[:-1].rstrip()
    return s


def _glue_party_fragments(prev: str, curr: str) -> str:
    prev, curr = prev or "", curr or ""
    if prev.endswith(","):
        return prev + " " + curr
    glue = " " if not (prev.endswith("(") or curr.startswith(")")) else ""
    return prev.rstrip(" ,") + glue + curr


def repair_party_list(parties: List[Any]) -> List[Dict[str, Any]]:
    """Merge broken splits (company line wraps, agent surnames) and annotate roles.

    Structured fields already produced by the extractor (party_ref, unicode-normalized
    name, party_type, initial_verbatim) are preserved when a row does not need stitching.
    """
    src = list(parties or [])
    if not src:
        return []
    merged_raws: List[str] = []
    merged_names: List[str] = []
    extras: List[Dict[str, Any]] = []
    stitched: List[bool] = []
    for p in src:
        text = _party_text(p)
        extra = dict(p) if isinstance(p, dict) else {}
        raw = _ws(str(extra.get("raw") or text))
        name = _ws(str(extra.get("name") or text))
        if not text:
            continue
        if merged_raws and _should_stitch_party(merged_raws[-1], text):
            merged_raws[-1] = _glue_party_fragments(merged_raws[-1], raw or text)
            merged_names[-1] = _glue_party_fragments(merged_names[-1], name or text)
            extras[-1] = {**extras[-1], **{k: v for k, v in extra.items() if k not in ("name", "raw")}}
            stitched[-1] = True
        else:
            merged_raws.append(raw or text)
            merged_names.append(name or text)
            extras.append(extra)
            stitched.append(False)
    out = []
    for raw, name, extra, was_stitched in zip(merged_raws, merged_names, extras, stitched):
        raw = _tidy_party_text(raw)
        name = _tidy_party_text(AGENT_TAG_RE.sub("", name).strip(" ,") or name)
        entry = dict(extra)
        if was_stitched or not entry.get("name"):
            entry["raw"] = raw
            entry["name"] = name
        else:
            # Keep extractor formatting (ref-stripped name, verbatim raw, party_type).
            entry["raw"] = entry.get("raw") or raw
            entry["name"] = entry.get("name") or name
        out.append(annotate_party_entry(entry))
    return out


def repair_parties_in_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    parties = entry.get("parties") or {}
    for role in ("executants", "claimants"):
        if role in parties:
            parties[role] = repair_party_list(parties[role])
    entry["parties"] = parties
    return entry
