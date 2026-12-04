"""Parse TNREGINET multi-office EC headers, Data Availability periods, and remarks SRO cites.

The availability popup / EC header lists a From/To window per office. The earliest
office's From date is the *search start*, not the date that office began
(t95u): Urayur may have records from before 01-Nov-2010 even when the header
says "From 01-Nov-2010". Only a later office's From date is a real
formation/split date (e.g. Thillai Nagar effective_from 29-Jun-2023,
predecessor Urayur).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_DATE = r"[0-9]{1,2}-[A-Za-z]{3}-[0-9]{4}"
HEADER_SRO_RE = re.compile(
    r"S\.R\.O\s*/[^:]*:\s*([^\n\r]+?)(?:\s+Date\s*/|\s+நாள்|\s+Date\b|$)",
    re.I,
)
BLOCK_SRO_RE = re.compile(r"S\.R\.O\s*:\s*([A-Za-z0-9][A-Za-z0-9 .'\-]*)")
AVAIL_VILLAGE_RE = re.compile(
    r"Data Availability Period for Village\s*:?\s*([^\n\r<]+)",
    re.I,
)
PERIOD_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9 .'\-]*?)\s+Sub Registrar Office\s*:\s*From\s+"
    rf"({_DATE})\s+To\s+({_DATE})",
    re.I,
)
SEARCH_PERIOD_RE = re.compile(
    rf"Search Period\s*/[^:]*:\s*({_DATE})\s*[-–]\s*({_DATE})",
    re.I,
)
# R/உறையூர்/புத்தகம் 1/4045/2018  or  R/Urayur/Book 1/4045/2018
REMARKS_SRO_RE = re.compile(
    r"R\s*/\s*([^/\n\r]+?)\s*/\s*(?:புத்தகம்|புத்தக|Book)",
    re.I,
)

# Same-office spellings only (Tamil or English). Not a jurisdiction-split table.
SRO_NAME_ALIASES = {
    "உறையூர்": "Urayur",
    "உறையுர்": "Urayur",
    "uraiyur": "Urayur",
    "woraiyur": "Urayur",
    "urayur": "Urayur",
    "தில்லைநகர்": "Thillai Nagar",
    "தில்லை நகர்": "Thillai Nagar",
    "thillainagar": "Thillai Nagar",
    "thillai nagar": "Thillai Nagar",
}


def _parse_date(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return None


def split_header_sro_names(raw: str) -> List[str]:
    """'Urayur,Thillai Nagar' -> ['Urayur', 'Thillai Nagar']."""
    if not raw:
        return []
    text = raw.strip()
    text = re.split(r"\s+Date\s*/|\s+நாள்|\s+Date\b", text, maxsplit=1)[0].strip()
    names = [p.strip(" ,.") for p in text.split(",") if p.strip(" ,.")]
    # Drop leftover label fragments
    out = []
    for n in names:
        if n.lower().startswith("s.r.o"):
            continue
        if n and n not in out:
            out.append(n)
    return out


def parse_certificate_sro_header(text: str) -> Dict[str, Any]:
    raw = ""
    m = HEADER_SRO_RE.search(text or "")
    if m:
        raw = m.group(1).strip()
    names = split_header_sro_names(raw)
    return {"sro_header_raw": raw, "sro_names": names}


def parse_block_sro(row_text: str) -> str:
    """Office name from a 'Zone: … District: … S.R.O: Urayur' block header row."""
    if not row_text:
        return ""
    m = BLOCK_SRO_RE.search(row_text)
    if not m:
        return ""
    name = m.group(1).strip(" ,.")
    return name


def is_multi_office_header(name: str) -> bool:
    return "," in (name or "")


def parse_sro_availability(text: str) -> Dict[str, Any]:
    """Parse Data Availability Period lines and annotate search-start vs split dates.

    The earliest office's From is marked from_bounded_by_search_start=True;
    it is not treated as the date that office began. Each later office's From
    is a real split: effective_from, predecessor=<previous office>.
    """
    blob = (text or "").replace("\xa0", " ")
    blob = re.sub(r"<br\s*/?>", "\n", blob, flags=re.I)
    blob = re.sub(r"<[^>]+>", " ", blob)

    village = ""
    vm = AVAIL_VILLAGE_RE.search(blob)
    if vm:
        village = re.sub(r"\s+", " ", vm.group(1)).strip(" :.")
        # A trailing 'is 01-Jan-…' form (single-window notice) is not a village name tail
        village = re.sub(r"\s+is\s+" + _DATE + r".*$", "", village, flags=re.I).strip()

    search_period: Optional[Dict[str, str]] = None
    sm = SEARCH_PERIOD_RE.search(blob)
    if sm:
        search_period = {"from": sm.group(1), "to": sm.group(2)}

    periods: List[Dict[str, Any]] = []
    seen = set()
    for m in PERIOD_RE.finditer(blob):
        name = re.sub(r"\s+", " ", m.group(1)).strip()
        rec = {"sro_name": name, "from": m.group(2), "to": m.group(3)}
        key = (name.lower(), rec["from"], rec["to"])
        if key in seen:
            continue
        seen.add(key)
        periods.append(rec)

    periods.sort(key=lambda p: _parse_date(p["from"]) or datetime.min)

    splits: List[Dict[str, str]] = []
    for i, p in enumerate(periods):
        if i == 0:
            p["from_bounded_by_search_start"] = True
            p["role"] = "earliest" if len(periods) > 1 else "sole"
        else:
            p["from_bounded_by_search_start"] = False
            p["effective_from"] = p["from"]
            p["predecessor"] = periods[i - 1]["sro_name"]
            p["role"] = "current" if i == len(periods) - 1 else "successor"
            splits.append({
                "new_sro": p["sro_name"],
                "effective_from": p["from"],
                "predecessor": periods[i - 1]["sro_name"],
            })
    if periods and not search_period:
        search_period = {"from": periods[0]["from"], "to": periods[-1]["to"]}

    current = ""
    if periods:
        current = periods[-1]["sro_name"]

    district = ""
    zone = ""
    name_tok = r"([A-Za-z][A-Za-z0-9.'-]*(?: [A-Za-z][A-Za-z0-9.'-]*){0,3})"
    dm = re.search(r"District\s*:\s*" + name_tok, blob)
    if dm:
        district = dm.group(1).strip()
    zm = re.search(r"Zone\s*:\s*" + name_tok, blob)
    if zm:
        zone = zm.group(1).strip()

    return {
        "village": village,
        "district": district,
        "zone": zone,
        "search_period": search_period,
        "periods": periods,
        "splits": splits,
        "current_sro": current,
    }


def extract_remarks_sro_names(text: str) -> List[Dict[str, str]]:
    """Offices cited in a deed as R/<office>/புத்தகம்|Book … (verbatim + portal spelling)."""
    out: List[Dict[str, str]] = []
    seen = set()
    for m in REMARKS_SRO_RE.finditer(text or ""):
        raw = re.sub(r"\s+", " ", m.group(1)).strip()
        if not raw:
            continue
        portal = resolve_sro_portal_name(raw) or raw
        key = (raw, portal)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "deed_name": raw,
            "portal_option": portal,
            "snippet": (text or "")[m.start(): min(len(text or ""), m.end() + 40)].strip()[:180],
        })
    return out


def resolve_sro_portal_name(name: str) -> str:
    """Map a deed-written office name to the official portal spelling of the same office."""
    raw = re.sub(r"\s+", " ", (name or "")).strip()
    if not raw:
        return ""
    alias = SRO_NAME_ALIASES.get(raw) or SRO_NAME_ALIASES.get(raw.lower())
    if alias:
        raw = alias
    official = _lookup_official_sro_name(raw)
    return official or alias or raw


_OFFICIAL_NAMES: Optional[List[str]] = None
_OFFICIAL_IDS: Optional[Dict[str, str]] = None


def _official_catalog() -> Tuple[List[str], Dict[str, str]]:
    global _OFFICIAL_NAMES, _OFFICIAL_IDS
    if _OFFICIAL_NAMES is not None:
        return _OFFICIAL_NAMES, _OFFICIAL_IDS or {}
    names: List[str] = []
    ids: Dict[str, str] = {}
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [
        os.path.join(here, "engine_a", "sro_hierarchy.json"),
        os.path.join(os.path.dirname(here), "data", "tnreginet_official_sro_master.json"),
        os.path.join(os.path.dirname(here), "tnreginet_official_sro_master.json"),
        os.path.join(here, "..", "data", "tnreginet_official_sro_master.json"),
    ]
    import json
    for path in roots:
        if not os.path.isfile(path):
            continue
        try:
            data = json.loads(open(path, encoding="utf-8").read())
        except Exception:
            continue
        rows = []
        if isinstance(data, dict):
            # official master: {district: [{id, name}]} or hierarchy list-like
            if "districts" in data:
                for d in data.get("districts") or []:
                    rows.extend(d.get("sros") or [])
            else:
                for v in data.values():
                    if isinstance(v, list):
                        rows.extend(v)
                    elif isinstance(v, dict) and (v.get("name") or v.get("sro_name")):
                        rows.append(v)
        elif isinstance(data, list):
            for d in data:
                if not isinstance(d, dict):
                    continue
                if isinstance(d.get("districts"), list):
                    for dist in d.get("districts") or []:
                        if isinstance(dist, dict):
                            rows.extend(dist.get("sros") or [])
                else:
                    rows.extend(d.get("sros") or [d])
        for r in rows:
            if not isinstance(r, dict):
                continue
            n = str(r.get("name") or r.get("sro_name") or "").strip()
            i = str(r.get("id") or r.get("sro_id") or "").strip()
            if n and n not in names:
                names.append(n)
            if n and i and n.lower() not in ids:
                ids[n.lower()] = i
        if names:
            break
    _OFFICIAL_NAMES = names
    _OFFICIAL_IDS = ids
    return names, ids


def _lookup_official_sro_name(name: str) -> str:
    names, _ = _official_catalog()
    low = name.lower()
    for n in names:
        if n.lower() == low:
            return n
    compact = re.sub(r"[^a-z0-9]+", "", low)
    for n in names:
        if re.sub(r"[^a-z0-9]+", "", n.lower()) == compact:
            return n
    return ""


def official_sro_id(name: str) -> str:
    names, ids = _official_catalog()
    resolved = _lookup_official_sro_name(name) or name
    return ids.get(resolved.lower(), "")


# ---------------------------------------------------------------------------
# Device-local office history (data/sro_history.json). Merge across runs.
# Never overwrite a sourced value with a less-sourced one (t96u).
# A real split/formation From (from_bounded_by_search_start=False) outranks a
# search-start bound. When both From dates are only search-bounded, the earlier
# From is kept. A split-bound To (office succeeded the next day) outranks a
# search-end To; when both are search-end bounds, the later To is kept.
# ---------------------------------------------------------------------------

HISTORY_VERSION = 1


def default_sro_history_path() -> str:
    env = (os.environ.get("AI_LEGAL_SRO_HISTORY") or "").strip()
    if env:
        return env
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo, "data", "sro_history.json")


def history_key(district: str, village: str) -> str:
    d = (district or "").strip() or "unknown"
    v = (village or "").strip() or "unknown"
    return f"{d}/{v}"


def _date_rank(raw: str):
    return _parse_date(raw) or datetime.min


def _merge_office_period(existing: Dict[str, Any], incoming: Dict[str, Any], source_run: str) -> Dict[str, Any]:
    out = dict(existing)
    in_from_bounded = bool(incoming.get("from_bounded_by_search_start", True))
    ex_from_bounded = bool(existing.get("from_bounded_by_search_start", True))
    in_to_search_end = bool(incoming.get("to_bounded_by_search_end", incoming.get("role") in ("current", "sole")))
    ex_to_search_end = bool(existing.get("to_bounded_by_search_end", existing.get("role") in ("current", "sole")))

    # From: real split date beats a search-start bound; two bounds -> earlier From.
    if ex_from_bounded and not in_from_bounded:
        out["from"] = incoming.get("from") or out.get("from")
        out["from_bounded_by_search_start"] = False
    elif (not ex_from_bounded) and in_from_bounded:
        pass  # keep existing real From
    elif (not ex_from_bounded) and (not in_from_bounded):
        # both sourced; do not overwrite a sourced From with a different one
        if incoming.get("from") and existing.get("from") and incoming["from"] != existing["from"]:
            notes = list(out.get("notes") or [])
            note = f"kept existing sourced from={existing['from']}; ignored conflicting {incoming['from']}"
            if note not in notes:
                notes.append(note)
            out["notes"] = notes
        elif incoming.get("from") and not existing.get("from"):
            out["from"] = incoming["from"]
            out["from_bounded_by_search_start"] = False
    else:
        # both bounded by search start: keep the earlier From (nearer the true start)
        in_d, ex_d = _date_rank(incoming.get("from") or ""), _date_rank(existing.get("from") or "")
        if incoming.get("from") and (not existing.get("from") or in_d < ex_d):
            out["from"] = incoming["from"]
        out["from_bounded_by_search_start"] = True

    # To: a split-bound To (not search-end) beats a search-end; two search-ends -> later To.
    if ex_to_search_end and not in_to_search_end:
        out["to"] = incoming.get("to") or out.get("to")
        out["to_bounded_by_search_end"] = False
    elif (not ex_to_search_end) and in_to_search_end:
        pass
    elif (not ex_to_search_end) and (not in_to_search_end):
        if incoming.get("to") and existing.get("to") and incoming["to"] != existing["to"]:
            notes = list(out.get("notes") or [])
            note = f"kept existing sourced to={existing['to']}; ignored conflicting {incoming['to']}"
            if note not in notes:
                notes.append(note)
            out["notes"] = notes
        elif incoming.get("to") and not existing.get("to"):
            out["to"] = incoming["to"]
            out["to_bounded_by_search_end"] = False
    else:
        in_d, ex_d = _date_rank(incoming.get("to") or ""), _date_rank(existing.get("to") or "")
        if incoming.get("to") and (not existing.get("to") or in_d > ex_d):
            out["to"] = incoming["to"]
        out["to_bounded_by_search_end"] = True

    if incoming.get("effective_from") and not out.get("effective_from"):
        out["effective_from"] = incoming["effective_from"]
    if incoming.get("predecessor") and not out.get("predecessor"):
        out["predecessor"] = incoming["predecessor"]
    if incoming.get("role"):
        # 'current' may age into 'successor' if a later split appears; don't downgrade 'earliest'
        if out.get("role") != "earliest" or incoming.get("role") == "earliest":
            if incoming.get("role") == "current" or not out.get("role"):
                out["role"] = incoming["role"]
    runs = list(out.get("source_runs") or [])
    if source_run and source_run not in runs:
        runs.append(source_run)
    out["source_runs"] = runs
    return out


def merge_sro_history(
    store: Dict[str, Any],
    avail: Dict[str, Any],
    *,
    district: str = "",
    village: str = "",
    source_run: str = "",
    source: str = "ec_header",
) -> Dict[str, Any]:
    """Merge one availability parse into the device-local office-history store."""
    store = dict(store or {})
    store.setdefault("version", HISTORY_VERSION)
    offices_map = dict(store.get("offices") or {})
    village = village or (avail or {}).get("village") or ""
    district = district or (avail or {}).get("district") or ""
    key = history_key(district, village)
    bucket = dict(offices_map.get(key) or {})
    bucket["district"] = district or bucket.get("district") or ""
    bucket["village"] = village or bucket.get("village") or ""
    existing_offices = {str(o.get("office") or "").lower(): dict(o) for o in (bucket.get("offices") or []) if o.get("office")}
    periods = list((avail or {}).get("periods") or [])
    for i, p in enumerate(periods):
        name = (p.get("sro_name") or "").strip()
        if not name:
            continue
        is_last = i == len(periods) - 1
        incoming = {
            "office": name,
            "from": p.get("from") or "",
            "to": p.get("to") or "",
            "from_bounded_by_search_start": bool(p.get("from_bounded_by_search_start", i == 0)),
            "to_bounded_by_search_end": is_last,  # last To is the search/certificate end, not a close date
            "effective_from": p.get("effective_from") or "",
            "predecessor": p.get("predecessor") or "",
            "role": p.get("role") or "",
            "source": source,
            "source_runs": [source_run] if source_run else [],
        }
        low = name.lower()
        if low in existing_offices:
            existing_offices[low] = _merge_office_period(existing_offices[low], incoming, source_run)
        else:
            existing_offices[low] = incoming
    bucket["offices"] = list(existing_offices.values())
    splits = list(bucket.get("splits") or [])
    seen = {(s.get("new_sro"), s.get("effective_from"), s.get("predecessor")) for s in splits}
    for s in (avail or {}).get("splits") or []:
        sig = (s.get("new_sro"), s.get("effective_from"), s.get("predecessor"))
        if sig in seen:
            continue
        seen.add(sig)
        rec = dict(s)
        if source_run:
            rec["source_run"] = source_run
        rec["source"] = source
        splits.append(rec)
    bucket["splits"] = splits
    offices_map[key] = bucket
    store["offices"] = offices_map
    return store


def load_sro_history(path: Optional[str] = None) -> Dict[str, Any]:
    path = path or default_sro_history_path()
    if not path or not os.path.isfile(path):
        return {"version": HISTORY_VERSION, "offices": {}}
    try:
        data = json.loads(open(path, encoding="utf-8").read())
        if not isinstance(data, dict):
            return {"version": HISTORY_VERSION, "offices": {}}
        data.setdefault("version", HISTORY_VERSION)
        data.setdefault("offices", {})
        return data
    except Exception:
        return {"version": HISTORY_VERSION, "offices": {}}


def persist_sro_periods(
    avail: Dict[str, Any],
    *,
    district: str = "",
    village: str = "",
    source_run: str = "",
    source: str = "ec_header",
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """Load, merge, and atomically write the device-local office-history file."""
    if not avail or not (avail.get("periods") or avail.get("splits")):
        return load_sro_history(path)
    path = path or default_sro_history_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    store = load_sro_history(path)
    store = merge_sro_history(store, avail, district=district, village=village, source_run=source_run, source=source)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return store
