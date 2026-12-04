"""Map a deed's revenue identity profile onto the Nilam urban TSLR request.

Pure planning. The portal lookups are injected (``load_combo``), so nothing here touches the network
on its own and tests run offline.

What the deed gives: district, taluk, ward letters (e.g. ``AG``), village (e.g. ``K.Abishekapuram``),
block and T.S. number. What the deed does not give: the Nilam town (the corporation zone) and the ward code.

Rules:
  * The town is never inferred. It comes from the owner-confirmed table below, or the user picks it
    from the portal's own list.
  * The ward code is never guessed. The portal's ward list is incomplete, so a ward that is not listed
    comes from the table or from the user.
  * A sub-division the deed does not give is taken only when the portal lists exactly one for that survey.
Every question is returned as ``NEEDS_CHOICE`` with the portal's own candidates, never answered silently.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Any, Callable, Dict, List, Optional

try:
    from nilam_tslr_query import (
        FIELD_BLOCK, FIELD_DISTRICT, FIELD_SUBDIV, FIELD_SURVEY, FIELD_TALUK, FIELD_TOWN, FIELD_WARD,
        NilamNameError, normalize_name, resolve_codes,
    )
except ImportError:  # pragma: no cover - package import
    from engines.engine_r.nilam_tslr_query import (
        FIELD_BLOCK, FIELD_DISTRICT, FIELD_SUBDIV, FIELD_SURVEY, FIELD_TALUK, FIELD_TOWN, FIELD_WARD,
        NilamNameError, normalize_name, resolve_codes,
    )

READY = "READY"
NEEDS_CHOICE = "NEEDS_CHOICE"
MISSING_DETAILS = "MISSING_DETAILS"
NOT_FOUND = "NOT_FOUND"
NOT_URBAN = "NOT_URBAN"

TABLE_ENV = "AI_LEGAL_NILAM_WARD_TABLE"
DEFAULT_TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "nilam_ward_codes.json")

# Plain words for the question shown to the customer, per field.
FIELD_LABELS = {
    FIELD_DISTRICT: "district", FIELD_TALUK: "taluk", FIELD_TOWN: "town or corporation zone",
    FIELD_WARD: "ward", FIELD_BLOCK: "block", FIELD_SURVEY: "survey number", FIELD_SUBDIV: "sub-division",
}

LoadCombo = Callable[[str, Dict[str, str]], str]


def table_path() -> str:
    return (os.environ.get(TABLE_ENV) or "").strip() or DEFAULT_TABLE


def load_ward_table(path: Optional[str] = None) -> List[Dict[str, Any]]:
    try:
        with open(path or table_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    entries = data.get("entries") if isinstance(data, dict) else None
    return [e for e in (entries or []) if isinstance(e, dict) and isinstance(e.get("codes"), dict)]


def _key(entry_or_values: Dict[str, Any]) -> tuple:
    return (
        normalize_name(entry_or_values.get("district")),
        normalize_name(entry_or_values.get("taluk")),
        normalize_name(entry_or_values.get("ward_letters")),
        normalize_name(entry_or_values.get("village")),
    )


def lookup_ward_entry(table: List[Dict[str, Any]], *, district: str, taluk: str, ward_letters: str,
                      village: str) -> Optional[Dict[str, Any]]:
    wanted = _key({"district": district, "taluk": taluk, "ward_letters": ward_letters, "village": village})
    if not all(wanted):
        return None
    for entry in table:
        if _key(entry) == wanted:
            return entry
    return None


def remember_ward_code(*, district: str, taluk: str, ward_letters: str, village: str,
                       codes: Dict[str, str], path: Optional[str] = None) -> bool:
    """Record a ward whose codes were confirmed by a certificate header. Returns False when nothing was added."""
    target = path or table_path()
    needed = (FIELD_DISTRICT, FIELD_TALUK, FIELD_TOWN, FIELD_WARD)
    if not all(codes.get(k) for k in needed):
        return False
    table = load_ward_table(target)
    if lookup_ward_entry(table, district=district, taluk=taluk, ward_letters=ward_letters, village=village):
        return False
    table.append({
        "district": district, "taluk": taluk, "ward_letters": ward_letters, "village": village,
        "codes": {k: str(codes[k]) for k in needed},
    })
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"entries": table}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, target)
    return True


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def urban_inputs_from_profile(profile: Dict[str, Any], *, choices: Optional[Dict[str, str]] = None,
                              table: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Build the request inputs. ``choices`` are answers the user gave: ``town_code``, ``ward_code``, ``subdivno``."""
    choices = choices or {}
    regime = str(profile.get("tenure_regime") or "")
    if regime != "URBAN_TSLR":
        return {"status": NOT_URBAN, "inputs": {}, "missing": [], "reason": "tenure regime is %s" % (regime or "unknown")}

    loc = profile.get("location") or {}
    urb = profile.get("urban_tslr") or {}
    district = _clean(loc.get("revenue_district"))
    taluk = _clean(loc.get("taluk"))
    village = _clean(loc.get("revenue_village_or_town"))
    letters = _clean(urb.get("ward"))
    block = _clean(urb.get("block"))
    ts_no = _clean(urb.get("ts_no"))
    ts_sub = _clean(urb.get("ts_subdivision"))

    missing = [name for name, value in (("district", district), ("taluk", taluk), ("ward", letters),
                                        ("block", block), ("survey number", ts_no)) if not value]
    if missing:
        return {"status": MISSING_DETAILS, "inputs": {}, "missing": missing,
                "reason": "the deed does not give: " + ", ".join(missing)}

    inputs: Dict[str, Any] = {
        FIELD_DISTRICT: district, FIELD_TALUK: taluk, FIELD_BLOCK: block, FIELD_SURVEY: ts_no,
        FIELD_SUBDIV: ts_sub or choices.get(FIELD_SUBDIV) or "",
        FIELD_WARD: ("%s %s" % (letters, village)).strip(),
    }
    source = "deed"
    entry = lookup_ward_entry(load_ward_table() if table is None else table, district=district, taluk=taluk,
                              ward_letters=letters, village=village)
    if entry:
        for kind in (FIELD_DISTRICT, FIELD_TALUK, FIELD_TOWN, FIELD_WARD):
            inputs[kind + "_code"] = entry["codes"].get(kind)
        source = "confirmed ward table"
    if choices.get("town_code"):
        inputs[FIELD_TOWN + "_code"] = choices["town_code"]
        source = "your choice"
    if choices.get("ward_code"):
        inputs[FIELD_WARD + "_code"] = choices["ward_code"]
        source = "your choice"
    return {"status": READY, "inputs": inputs, "missing": [], "source": source,
            "letters": letters, "village": village, "ts_no": ts_no, "ts_subdivision": ts_sub}


def plan_urban_request(profile: Dict[str, Any], *, load_combo: LoadCombo, choices: Optional[Dict[str, str]] = None,
                       table: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Resolve to portal codes, or say exactly which one question must be answered first."""
    built = urban_inputs_from_profile(profile, choices=choices, table=table)
    if built["status"] != READY:
        return built
    try:
        resolved = resolve_codes(built["inputs"], load_combo=load_combo)
    except NilamNameError as err:
        field = err.kind or ""
        answer_key = {FIELD_TOWN: "town_code", FIELD_WARD: "ward_code", FIELD_SUBDIV: "subdivno"}.get(field)
        return {
            "status": NEEDS_CHOICE if answer_key else NOT_FOUND,
            "field": field, "answer_key": answer_key, "label": FIELD_LABELS.get(field, field),
            "message": str(err), "candidates": [{"code": c, "name": n} for c, n in err.candidates],
            "free_text_allowed": field == FIELD_WARD,
            "inputs": built["inputs"], "missing": [], "source": built.get("source"),
        }
    return {"status": READY, "codes": resolved["codes"], "names": resolved["names"],
            "warnings": resolved["warnings"], "inputs": built["inputs"], "source": built.get("source"),
            "letters": built["letters"], "village": built["village"]}


def answer_is_plausible(field: str, value: str) -> bool:
    """A typed town or ward code is 1 to 3 digits; a sub-division is up to 4 letters or digits. Else it is refused."""
    text = str(value or "").strip()
    if field in (FIELD_TOWN, FIELD_WARD):
        return bool(re.fullmatch(r"\d{1,3}", text))
    if field == FIELD_SUBDIV:
        return bool(re.fullmatch(r"[0-9A-Za-z]{1,4}", text))
    return False
