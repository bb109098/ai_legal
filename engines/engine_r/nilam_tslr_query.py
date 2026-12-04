"""Urban TSLR (Town Survey Land Register) extract: request bodies, XML rows and name-to-code resolution.

Pure helpers for the captcha-free TN Nilam mobile API (see ``docs/CURSOR_NILAM_TSLR_CAPTCHA_FREE.md``).
No network and no files here; the combo loader is injected.

How the inputs get here (from a deed schedule, a form, ...) is decided later. This module only
takes names or codes for district, taluk, town, ward and block, plus survey and sub-division.
"""
from __future__ import annotations

import difflib
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

NILAM_URBAN_BASE = "https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/"

CASCADE = (
    "getDistrict",
    "getTaluk",
    "getTown",
    "getWard",
    "getBlock",
    "getSurveyNo",
    "getSubDivNo",
)

# POST field names exactly as the portal accepts them. The "*_code" XML attributes are not POST keys.
FIELD_DISTRICT = "district"
FIELD_TALUK = "taluk"
FIELD_TOWN = "town"
FIELD_WARD = "ward"
FIELD_BLOCK = "block"
FIELD_SURVEY = "surveyno"
FIELD_SUBDIV = "subdivno"
_FIELD_ORDER = (FIELD_DISTRICT, FIELD_TALUK, FIELD_TOWN, FIELD_WARD, FIELD_BLOCK, FIELD_SURVEY, FIELD_SUBDIV)

# Code padding observed on the portal. Survey and sub-division are not padded.
_PAD = {FIELD_DISTRICT: 2, FIELD_TALUK: 2, FIELD_TOWN: 3, FIELD_WARD: 3, FIELD_BLOCK: 4}

LoadCombo = Callable[[str, Dict[str, str]], str]


class NilamNameError(ValueError):
    """Zero or ambiguous matches. ``candidates`` is a list of (code, name)."""

    def __init__(self, message: str, candidates: Optional[Sequence[Tuple[str, str]]] = None, kind: str = ""):
        super().__init__(message)
        self.candidates: List[Tuple[str, str]] = list(candidates or [])
        self.kind = kind


class NilamWardUnresolvedError(NilamNameError):
    """The ward name is not in the (possibly incomplete) getWard list and no ward code was given."""


def parse_urban_xml(xml_text: str) -> List[Dict[str, Any]]:
    """Data rows as ``{code, name, attrs}``. The ``Title`` row is dropped. ``name`` is the display name."""
    text = (xml_text or "").strip()
    if not text:
        return []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    rows: List[Dict[str, Any]] = []
    for node in root.iter("response"):
        attrs = dict(node.attrib)
        code = str(attrs.get("name", "")).strip()
        if code == "Title":
            continue
        rows.append({"code": code, "name": " ".join(str(attrs.get("value", "")).split()), "attrs": attrs})
    return rows


def cascade_body(*, district=None, taluk=None, town=None, ward=None,
                 block=None, surveyno=None, subdivno=None) -> Dict[str, str]:
    """Form body with only the fields that are set. A sub-division of "0" is a real value."""
    values = {
        FIELD_DISTRICT: district, FIELD_TALUK: taluk, FIELD_TOWN: town, FIELD_WARD: ward,
        FIELD_BLOCK: block, FIELD_SURVEY: surveyno, FIELD_SUBDIV: subdivno,
    }
    return {k: str(values[k]).strip() for k in _FIELD_ORDER if values[k] is not None and str(values[k]).strip() != ""}


def normalize_name(name: str) -> str:
    """Trim, collapse space, case-fold, drop hyphen/dot/comma and a trailing (P)."""
    text = " ".join(str(name or "").split()).casefold()
    text = re.sub(r"\(\s*p\s*\)\s*$", "", text)
    text = re.sub(r"[-.,()]", " ", text)
    return " ".join(text.split())


def pad_code(kind: str, code: Any) -> str:
    """Zero-pad a district/taluk/town/ward/block code; survey and sub-division are returned unpadded."""
    text = str(code or "").strip()
    width = _PAD.get(kind)
    if width and text.isdigit():
        return text.zfill(width)
    return text


def _unpadded(value: Any) -> str:
    text = str(value or "").strip()
    if text.isdigit():
        return str(int(text))
    return text


def split_survey(survey: str, subdiv: Optional[str]) -> Tuple[str, str]:
    """``'13/0'`` with no sub-division gives ``('13', '0')``. An explicit sub-division wins. ``'0'`` is a value.

    A plain ``'13'`` with no sub-division gives ``('13', '')``: the sub-division is never assumed.
    """
    text = str(survey or "").strip()
    sub = None if subdiv is None else str(subdiv).strip()
    if sub:
        main = text.split("/", 1)[0].strip()
        return _unpadded(main), _unpadded(sub)
    if "/" in text:
        main, rest = text.split("/", 1)
        return _unpadded(main), _unpadded(rest.strip() or "0")
    return _unpadded(text), ""


def _candidates(rows: Sequence[Dict[str, Any]]) -> List[Tuple[str, str]]:
    return [(r["code"], r["name"]) for r in rows]


def match_code_or_name(
    rows: Sequence[Dict[str, Any]],
    *,
    code: Optional[str] = None,
    name: Optional[str] = None,
    kind: str,
) -> Dict[str, Any]:
    """A supplied code that is in the list wins. Then an exact normalised name. Then one clearly closest name.

    Anything else fails loud. For a ward that is simply absent the error is ``NilamWardUnresolvedError``.
    """
    rows = list(rows)
    if code not in (None, ""):
        wanted = pad_code(kind, code)
        for row in rows:
            if pad_code(kind, row["code"]) == wanted or row["code"] == str(code).strip():
                return row
    if name in (None, ""):
        raise NilamNameError("no %s code or name given, or the code is not in the list" % kind, _candidates(rows), kind)
    target = normalize_name(name)
    exact = [r for r in rows if normalize_name(r["name"]) == target]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise NilamNameError("more than one %s is called '%s'" % (kind, name), _candidates(exact), kind)

    near = [r for r in rows if len(target) >= 4 and (target in normalize_name(r["name"]) or normalize_name(r["name"]) in target)
            and len(normalize_name(r["name"])) >= 4]
    if len(near) == 1:
        return near[0]
    if len(near) > 1:
        raise NilamNameError("'%s' could be more than one %s" % (name, kind), _candidates(near), kind)

    scored = sorted(
        ((difflib.SequenceMatcher(None, target, normalize_name(r["name"])).ratio(), r) for r in rows),
        key=lambda x: x[0], reverse=True,
    )
    if scored and scored[0][0] >= 0.88 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.08):
        return scored[0][1]
    message = "no %s matches '%s'" % (kind, name)
    if kind == "ward":
        raise NilamWardUnresolvedError(
            message + "; the portal's ward list can be incomplete, so give the ward code. No ward is guessed.",
            _candidates(rows), kind,
        )
    raise NilamNameError(message, _candidates(rows), kind)


def _pick(inputs: Dict[str, Any], kind: str) -> Tuple[Optional[str], Optional[str]]:
    code = inputs.get(kind + "_code")
    if code in (None, ""):
        code = None
    name = inputs.get(kind)
    if name in (None, ""):
        name = None
    if code is None and name is not None and str(name).strip().isdigit() and kind in (FIELD_BLOCK,):
        code, name = str(name).strip(), None
    return (None if code is None else str(code).strip()), (None if name is None else str(name).strip())


def resolve_codes(inputs: Dict[str, Any], *, load_combo: LoadCombo) -> Dict[str, Any]:
    """Walk the cascade through ``load_combo(path, body) -> xml_text`` and return codes, names, warnings.

    Each step sends every parent code already resolved. The ward code, when given, is used as is: the
    portal's ward list can leave real wards out, so it is not used to check or find the ward.
    """
    codes: Dict[str, str] = {}
    names: Dict[str, str] = {}
    warnings: List[str] = []

    def step(path: str, body: Dict[str, str]) -> List[Dict[str, Any]]:
        return parse_urban_xml(load_combo(path, body))

    levels = (
        (FIELD_DISTRICT, "getDistrict"),
        (FIELD_TALUK, "getTaluk"),
        (FIELD_TOWN, "getTown"),
    )
    for kind, path in levels:
        code, name = _pick(inputs, kind)
        row = match_code_or_name(step(path, cascade_body(**codes)), code=code, name=name, kind=kind)
        codes[kind] = pad_code(kind, row["code"])
        names[kind] = row["name"]

    ward_code, ward_name = _pick(inputs, FIELD_WARD)
    if ward_code is not None:
        codes[FIELD_WARD] = pad_code(FIELD_WARD, ward_code)
        names[FIELD_WARD] = ward_name or ""
        warnings.append("ward code %s was used as given; the portal's ward list can be incomplete, so it was not checked" % codes[FIELD_WARD])
    else:
        row = match_code_or_name(step("getWard", cascade_body(**codes)), name=ward_name, kind="ward")
        codes[FIELD_WARD] = pad_code(FIELD_WARD, row["code"])
        names[FIELD_WARD] = row["name"]

    block_code, block_name = _pick(inputs, FIELD_BLOCK)
    row = match_code_or_name(step("getBlock", cascade_body(**codes)), code=block_code, name=block_name, kind="block")
    codes[FIELD_BLOCK] = pad_code(FIELD_BLOCK, row["code"])
    names[FIELD_BLOCK] = row["name"]

    survey, subdiv = split_survey(str(inputs.get(FIELD_SURVEY) or ""), inputs.get(FIELD_SUBDIV))
    if not survey:
        raise NilamNameError("a survey number is required", kind=FIELD_SURVEY)
    rows = step("getSurveyNo", cascade_body(**codes))
    hit = [r for r in rows if _unpadded(r["code"]) == survey]
    if not hit:
        raise NilamNameError("survey %s is not listed for this block" % survey, _candidates(rows), FIELD_SURVEY)
    codes[FIELD_SURVEY] = _unpadded(hit[0]["code"])

    rows = step("getSubDivNo", cascade_body(**codes))
    if subdiv == "":
        if len(rows) != 1:
            raise NilamNameError(
                "a sub-division is required: the deed gives none and the portal lists %d for survey %s" % (len(rows), survey),
                _candidates(rows), FIELD_SUBDIV)
        subdiv = _unpadded(rows[0]["code"])
        warnings.append("the deed gives no sub-division; the portal lists only %s for survey %s, so that was used" % (subdiv, survey))
    hit = [r for r in rows if _unpadded(r["code"]) == subdiv]
    if not hit:
        raise NilamNameError("sub-division %s is not listed for survey %s" % (subdiv, survey), _candidates(rows), FIELD_SUBDIV)
    codes[FIELD_SUBDIV] = _unpadded(hit[0]["code"])

    return {"codes": codes, "names": names, "warnings": warnings}
