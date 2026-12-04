"""Customer-facing property card built from the extraction of the target deed.

Pure function. A field that was not read from the deed is ``None`` (the page shows
"Not found on the deed"); nothing is guessed. Technical detail (boundaries, hashes, raw tables)
is left out on purpose: the card is for a customer to recognise their property, not an exhibit.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _clean(value: Any) -> Optional[str]:
    text = " ".join(str(value or "").split()).strip(" -,;/")
    return text or None


def _names(parties: Any) -> List[str]:
    out: List[str] = []
    for party in parties or []:
        if isinstance(party, dict):
            name = _clean(party.get("name") or party.get("raw"))
        else:
            name = _clean(party)
        if name and name not in out:
            out.append(name)
    return out


def _extent(schedule: Dict[str, Any]) -> Optional[str]:
    ext = schedule.get("extent")
    if isinstance(ext, dict):
        raw = _clean(ext.get("raw"))
        if raw:
            return raw
        sqft = ext.get("sqft")
        if sqft:
            return "%s sq ft" % sqft
        return None
    return _clean(ext)


def _survey(schedule: Dict[str, Any]) -> Optional[str]:
    sv = schedule.get("survey_number")
    if isinstance(sv, dict):
        raw = _clean(sv.get("raw"))
        if raw:
            return raw
        main, sub = _clean(sv.get("survey")), _clean(sv.get("subdivision"))
        return "%s/%s" % (main, sub) if main and sub else main
    return _clean(sv)


def _door(schedule: Dict[str, Any]) -> Optional[str]:
    for key in ("new_door_no", "door_no", "old_door_no"):
        value = _clean(schedule.get(key))
        if value:
            return value
    return None


def _property(schedule: Dict[str, Any]) -> Dict[str, Optional[str]]:
    return {
        "type": _clean(schedule.get("property_type")),
        "village": _clean(schedule.get("village")),
        "taluk": _clean(schedule.get("taluk")),
        "district": _clean(schedule.get("district")),
        "street": _clean(schedule.get("street")),
        "survey_no": _survey(schedule),
        "plot_no": _clean(schedule.get("plot_no")),
        "extent": _extent(schedule),
        "flat_no": _clean(schedule.get("flat_no")),
        "floor_no": _clean(schedule.get("floor_no")),
        "door_no": _door(schedule),
        "ward_no": _clean(schedule.get("ward_no")),
        "block_no": _clean(schedule.get("block_no")),
    }


def build_property_card(
    extraction: Optional[Dict[str, Any]],
    doc_no: str,
    year: str,
    sro_name: str,
) -> Dict[str, Any]:
    extraction = extraction or {}
    entries = extraction.get("entries") or []
    entry = entries[0] if entries and isinstance(entries[0], dict) else {}
    reg = entry.get("registration_particulars") or {}
    dates = reg.get("dates") or {}
    parties = entry.get("parties") or {}
    properties = [_property(s) for s in (entry.get("schedules") or []) if isinstance(s, dict)]
    holders = _names(parties.get("claimants"))
    return {
        "document": "%s/%s" % (doc_no, year),
        "office": _clean(sro_name) or _clean((extraction.get("document_metadata") or {}).get("sro_name")),
        "deed_type": _clean(reg.get("nature_of_deed")),
        "deed_date": _clean(dates.get("registration_date") or dates.get("execution_date")
                            or dates.get("presentation_date")),
        "title_holders": holders,
        "sellers": _names(parties.get("executants")),
        "properties": properties,
        "readable": bool(holders or properties),
    }


def card_summary_line(card: Dict[str, Any]) -> str:
    holders = ", ".join(card.get("title_holders") or []) or "name not read"
    return "Document %s: %s" % (card.get("document"), holders)
