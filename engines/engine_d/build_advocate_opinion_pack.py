"""Build Advocate Opinion Pack v2 from a completed run (post-run, no portal).

Writes ``FINAL_OUTPUT/Advocate_Opinion_Pack/`` with subject property schedule,
deed dossiers (PDF or EC register), subsequent dealings, and internal hints.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

PROMPT_VERSION = "advocate-opinion-v2"
PACK_VERSION = "2.0"
SCHEMA_VERSION = "advocate_opinion_v2"
ADVOCATE_PACK_DIR_NAME = "Advocate_Opinion_Pack"

_ENGINE_D = Path(__file__).resolve().parent
_PROMPT_PATH = _ENGINE_D / "prompts" / "advocate_opinion_v2.md"
_SCHEMA_PATH = _ENGINE_D / "schemas" / "advocate_opinion_v2.json"
_FETCH_SCHEMA_PATH = _ENGINE_D / "schemas" / "llm_missing_deed_fetch_command_v1.json"

_DOC_RE = re.compile(r"(\d{1,7})[/_](\d{4})")


def counsel_nature(raw: Any) -> str:
    """Map portal/Tamil nature to counsel English label."""
    s = str(raw or "").strip()
    if not s:
        return "Nature not stated on extract"
    low = s.lower()
    if "அதிகார" in s or "power of attorney" in low or re.search(r"\b(poa|gpa|spa)\b", low):
        return "Power of Attorney"
    if "rectif" in low or "திருத்த" in s:
        return "Rectification deed"
    if "construct" in low or "கட்டுமான" in s:
        return "Construction agreement"
    # Deposit of title deeds / MOD (incl. common OCR broken Tamil forms)
    if (
        ("deposit" in low and "title" in low)
        or "வைப்பு" in s
        or "ைவப்பு" in s
        or "ஒப்படை" in s
        or "ஒப்பைட" in s
        or "dotd" in low
        or "mod " in low
        or low.startswith("mod")
    ):
        return "Deposit of Title Deeds"
    if "receipt" in low or "reconvey" in low or "ரசீது" in s or "இரசீது" in s:
        return "Receipt / reconveyance"
    if "mortgage" in low or "அடமான" in s:
        return "Mortgage / deposit of title deeds"
    if "உரிமை மாற்றம்" in s or "மாற்றம்" in s:
        return "Transfer of right"
    if "sale" in low or "விற்பனை" in s or "விற்பைன" in s:
        return "Sale deed"
    if "conveyance" in low:
        return "Conveyance"
    # Never leave raw Tamil nature on counsel-facing pack fields
    if re.search(r"[\u0B80-\u0BFF]", s):
        return "Registered instrument (nature as on extract; obtain certified copy)"
    return s


def _is_charge_nature(nature: str, nature_category: Any = None) -> bool:
    """True when EC nature looks like mortgage / MOD / receipt / discharge."""
    s = str(nature or "")
    nat_u = s.upper()
    if nature_category in ("MORTGAGE", "MORTGAGE_DISCHARGE"):
        return True
    markers = (
        "MORTGAGE",
        "DEPOSIT",
        "TITLE DEED",
        "DOTD",
        "MODIF",
        "RELEASE",
        "RECEIPT",
        "DISCHARGE",
        "அடமான",
        "வைப்பு",
        "ைவப்பு",
        "ஒப்படை",
        "ஒப்பைட",
        "ரசீது",
        "இரசீது",
    )
    return any(k in nat_u or k in s for k in markers)


def classify_property_shape(target: Dict[str, Any], schedule: Dict[str, Any]) -> str:
    pclass = str(target.get("property_class") or schedule.get("property_class") or "").upper()
    extent_kind = str(schedule.get("extent_kind") or target.get("extent_kind") or "").upper()
    if pclass in ("LAYOUT_PLOT", "PLOT_WITH_BUILDING") or extent_kind == "LAND":
        if pclass in ("AGRICULTURAL_LAND",):
            return "rural_ryotwari"
        return "layout_plot"
    if (
        pclass in ("FLAT_APARTMENT", "UNDIVIDED_SHARE")
        or schedule.get("flat_no")
        or (
            schedule.get("uds_sqft")
            and extent_kind == "UDS"
        )
        or schedule.get("super_built_up_sqft")
        or extent_kind == "UDS"
    ):
        return "apartment_uds"
    if pclass in ("AGRICULTURAL_LAND",):
        return "rural_ryotwari"
    if pclass:
        return "mixed_or_unclassified"
    return "mixed_or_unclassified"


def _english_boundary_line(text: Any) -> str:
    """Best-effort English for common TN schedule boundary phrases (pack hint for LLM)."""
    s = str(text or "").strip()
    if not s:
        return ""
    out = s
    out = re.sub(r"பிளாட்\s*எண்\.?\s*", "Plot No. ", out, flags=re.I)
    out = re.sub(r"எஸ்\.?\s*எஃப்\.?\s*நெ\.?\s*", "S.F. No. ", out, flags=re.I)
    out = re.sub(r"அணுகல்\s*வழி\s*சாலை", "access pathway / road", out, flags=re.I)
    out = re.sub(r"கட்டுப்பட்ட\s*இடம்", "bounded land", out, flags=re.I)
    out = re.sub(r"ல்\s*", " ", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def _norm_plot_token(val: Any) -> str:
    return re.sub(r"\D", "", str(val or ""))


def _norm_door_token(val: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(val or "")).upper()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _find_scrutiny(run_dir: Path) -> Tuple[Path, Path]:
    final = run_dir / "FINAL_OUTPUT"
    for p in (final / "Scrutiny_Report.json", run_dir / "06_title_scrutiny_report.json"):
        if p.is_file():
            return p, final
    raise FileNotFoundError(f"No scrutiny report under {run_dir}")


def _title_tree(run_dir: Path, final: Path) -> Dict[str, Any]:
    for p in (final / "Title_Tree.json", run_dir / "07_title_tree.json"):
        if p.is_file():
            data = _load_json(p)
            return data if isinstance(data, dict) else {}
    return {}


def _deed_folders(run_dir: Path) -> List[Path]:
    deeds = run_dir / "deeds"
    if not deeds.is_dir():
        return []
    return [p for p in sorted(deeds.iterdir()) if p.is_dir()]


def _doc_id_from_folder(name: str) -> Optional[str]:
    m = re.search(r"(\d{1,7})_(\d{4})", name)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _norm_doc_id(val: Any) -> Optional[str]:
    s = str(val or "").strip()
    m = _DOC_RE.search(s.replace("-", "/"))
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _load_deed_extraction(folder: Path) -> Optional[Dict[str, Any]]:
    for name in ("02_pdf_detailed_extraction.json", "02_pdf_extraction.json"):
        p = folder / name
        if p.is_file():
            data = _load_json(p)
            return data if isinstance(data, dict) else None
    return None


def _first_entry(ext: Dict[str, Any]) -> Dict[str, Any]:
    entries = ext.get("entries")
    if isinstance(entries, list) and entries and isinstance(entries[0], dict):
        return entries[0]
    return ext if isinstance(ext, dict) else {}


def _facet_val(facets: Dict[str, Any], *path: str) -> Any:
    cur: Any = facets
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    if isinstance(cur, dict) and "value" in cur:
        return cur.get("value")
    return cur


def _party_names(parties: Any, key: str) -> List[str]:
    block = (parties or {}).get(key) if isinstance(parties, dict) else None
    if not isinstance(block, list):
        return []
    out = []
    for p in block:
        if isinstance(p, dict):
            name = p.get("name") or p.get("raw") or ""
            if name:
                out.append(str(name))
        elif p:
            out.append(str(p))
    return out


def _load_final_ledger(run_dir: Path, final: Path) -> Dict[str, Any]:
    for p in (final / "Final_EC_Ledger.json", run_dir / "04_unified_master_property_ledger_1975_2026.json"):
        if p.is_file():
            data = _load_json(p)
            return data if isinstance(data, dict) else {}
    return {}


def _iter_ledger_rows(ledger: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for key in (
        "target_property_ledger_tier1",
        "layout_neighbor_ledger_tier2",
        "transactions",
        "entries",
    ):
        block = ledger.get(key)
        if isinstance(block, list):
            rows.extend(x for x in block if isinstance(x, dict))
    return rows


def _row_doc_id(row: Dict[str, Any]) -> Optional[str]:
    for k in ("document_id", "doc_id", "formatted"):
        did = _norm_doc_id(row.get(k))
        if did:
            return did
    dn = row.get("document_number") or row.get("doc_no") or row.get("doc_number")
    yr = row.get("registration_year") or row.get("year")
    if dn and yr:
        return _norm_doc_id(f"{dn}/{yr}")
    return None


def _ec_snapshot_for(doc_id: str, ledger: Dict[str, Any], tree_node: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    snap: Dict[str, Any] = {
        "document_id": doc_id,
        "nature": None,
        "registration_date": None,
        "parties": {},
        "schedule_snippets": [],
        "sro_name": None,
        "source": "EC_REGISTER",
    }
    if tree_node:
        snap["nature"] = tree_node.get("nature") or tree_node.get("document_nature")
        snap["registration_date"] = tree_node.get("registration_date") or tree_node.get("date")
        snap["sro_name"] = tree_node.get("sro_name")
        if tree_node.get("executant") or tree_node.get("claimant"):
            snap["parties"] = {
                "executants": [tree_node["executant"]] if tree_node.get("executant") else [],
                "claimants": [tree_node["claimant"]] if tree_node.get("claimant") else [],
            }
    for row in _iter_ledger_rows(ledger):
        if _row_doc_id(row) != doc_id:
            continue
        snap["nature"] = snap["nature"] or row.get("nature") or row.get("document_nature") or row.get("deed_type")
        snap["registration_date"] = snap["registration_date"] or row.get("registration_date") or row.get("date")
        snap["sro_name"] = snap["sro_name"] or row.get("sro_name") or row.get("sro")
        ex = row.get("executant") or row.get("executants") or row.get("party1")
        cl = row.get("claimant") or row.get("claimants") or row.get("party2")
        if ex or cl:
            snap["parties"] = {
                "executants": [ex] if isinstance(ex, str) else (ex or []),
                "claimants": [cl] if isinstance(cl, str) else (cl or []),
            }
        sch = row.get("schedule") or row.get("property_description") or row.get("survey_number")
        if sch:
            snap["schedule_snippets"].append(str(sch)[:400])
        # also walk pr_lineage cites mentioning this id
        break
    # Search PR citations nested in ledger for bare cite of this id
    if not snap["nature"]:
        for row in _iter_ledger_rows(ledger):
            pr = row.get("pr_lineage") or {}
            docs = pr.get("pr_documents") if isinstance(pr, dict) else None
            if not isinstance(docs, list):
                continue
            for d in docs:
                if not isinstance(d, dict):
                    continue
                if _norm_doc_id(d.get("formatted") or f"{d.get('doc_no')}/{d.get('year')}") == doc_id:
                    snap["nature"] = snap["nature"] or d.get("nature") or "Cited prior deed (encumbrance register)"
                    if d.get("date"):
                        snap["registration_date"] = snap["registration_date"] or d.get("date")
                    break
    return snap


def _schedule_from_extraction(entry: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, Any]:
    schedules = entry.get("schedules") or []
    s0 = schedules[0] if schedules and isinstance(schedules[0], dict) else {}
    flat = s0.get("flat_details") if isinstance(s0.get("flat_details"), dict) else {}
    facets = s0.get("remarks_facets") if isinstance(s0.get("remarks_facets"), dict) else {}
    amenities = facets.get("amenities") if isinstance(facets.get("amenities"), dict) else {}
    parking = amenities.get("car_parking") if isinstance(amenities.get("car_parking"), dict) else {}
    parking_val = parking.get("value") if isinstance(parking, dict) else None

    uds = (
        flat.get("undivided_share_land_sqft")
        or (s0.get("extent") or {}).get("sqft")
        or target.get("extent_sqft")
        or _facet_val(facets, "tenure_extent", "uds_sqft")
    )
    if isinstance(uds, (int, float)) and uds == 0:
        uds = (s0.get("extent") or {}).get("sqft") or target.get("extent_sqft")

    super_bu = (
        _facet_val(facets, "tenure_extent", "super_built_up_sqft")
        or flat.get("super_built_up_area_sqft")
        or None
    )
    if isinstance(super_bu, (int, float)) and super_bu == 0:
        super_bu = _facet_val(facets, "tenure_extent", "super_built_up_sqft")

    built = _facet_val(facets, "tenure_extent", "built_up_sqft") or flat.get("built_up_area_sqft")
    carpet = _facet_val(facets, "tenure_extent", "carpet_sqft") or flat.get("carpet_area_sqft")

    fp = target.get("identity_fingerprint") if isinstance(target.get("identity_fingerprint"), dict) else {}
    unit = target.get("unit_identity") if isinstance(target.get("unit_identity"), dict) else {}
    doors_used = ((unit.get("doors") or {}).get("used") if isinstance(unit.get("doors"), dict) else None) or []

    flat_no = (
        _facet_val(facets, "identity", "flat")
        or flat.get("flat_no")
        or s0.get("flat_no")
        or fp.get("flat")
    )
    floor = (
        _facet_val(facets, "identity", "floor")
        or flat.get("floor_no")
        or s0.get("floor_no")
        or fp.get("floor")
    )
    block = (
        _facet_val(facets, "identity", "building_block")
        or flat.get("block_no")
        or s0.get("block_no")
        or s0.get("building_block")
        or fp.get("block")
    )
    apartment = (
        _facet_val(facets, "identity", "apartment_name")
        or flat.get("apartment_name")
        or s0.get("apartment_name")
        or fp.get("apartment_name")
    )
    plot_no = (
        s0.get("plot_no")
        or s0.get("plot")
        or target.get("canonical_plot")
        or fp.get("plot")
    )
    door_no = (
        s0.get("door_no")
        or s0.get("door")
        or (doors_used[0] if doors_used else None)
        or ((fp.get("doors") or [None])[0] if isinstance(fp.get("doors"), list) else None)
    )
    street = _facet_val(facets, "identity", "street") or s0.get("street")
    village = s0.get("village") or target.get("village") or fp.get("village")
    surveys = (s0.get("survey_number") or {}).get("raw") or target.get("survey_number")
    boundaries = s0.get("boundaries") if isinstance(s0.get("boundaries"), dict) else {}
    if not any(boundaries.get(k) for k in ("north", "south", "east", "west")):
        boundaries = fp.get("boundaries") if isinstance(fp.get("boundaries"), dict) else boundaries

    car_parking: Dict[str, Any] = {"allotted": None, "slot": None, "evidence": None}
    if isinstance(parking_val, dict):
        car_parking["allotted"] = parking_val.get("allotted")
        car_parking["slot"] = parking_val.get("slot")
        car_parking["evidence"] = parking.get("evidence")
    elif parking_val:
        car_parking["allotted"] = True
        car_parking["slot"] = str(parking_val)
        car_parking["evidence"] = parking.get("evidence") if isinstance(parking, dict) else None

    rp = entry.get("registration_particulars") or {}
    remarks_full = str(s0.get("schedule_remarks_full") or "")
    property_type = s0.get("property_type") or target.get("property_class")
    extent_kind = str(target.get("extent_kind") or fp.get("extent_kind") or "").upper() or "UDS"
    land_extent = None
    uds_out: Any = uds
    if extent_kind == "LAND" or str(target.get("property_class") or "").upper() in (
        "LAYOUT_PLOT",
        "PLOT_WITH_BUILDING",
    ):
        land_extent = (
            (s0.get("extent") or {}).get("sqft")
            if isinstance(s0.get("extent"), dict)
            else None
        ) or target.get("extent_sqft") or fp.get("extent_sqft")
        # Do not treat plot land extent as apartment UDS
        uds_out = flat.get("undivided_share_land_sqft") or _facet_val(facets, "tenure_extent", "uds_sqft")

    bounds = {
        "north": boundaries.get("north"),
        "south": boundaries.get("south"),
        "east": boundaries.get("east"),
        "west": boundaries.get("west"),
        "raw": boundaries.get("raw"),
    }
    return {
        "document_id": target.get("document_id") or rp.get("document_id"),
        "property_class": target.get("property_class") or s0.get("property_type") or "FLAT_APARTMENT",
        "property_type": property_type,
        "flat_no": str(flat_no).strip() if flat_no else None,
        "plot_no": str(plot_no).strip() if plot_no else None,
        "door_no": str(door_no).strip() if door_no else None,
        "floor": str(floor).strip() if floor else None,
        "block": str(block).strip() if block else None,
        "apartment_name": str(apartment).strip() if apartment else None,
        "uds_sqft": float(uds_out) if isinstance(uds_out, (int, float)) or (isinstance(uds_out, str) and str(uds_out).replace(".", "", 1).isdigit()) else uds_out,
        "land_extent_sqft": float(land_extent) if isinstance(land_extent, (int, float)) else land_extent,
        "super_built_up_sqft": super_bu,
        "built_up_sqft": built,
        "carpet_sqft": carpet,
        "car_parking": car_parking,
        "survey_number": surveys,
        "street": street,
        "village": village,
        "boundaries": bounds,
        "boundaries_english": {
            "north": _english_boundary_line(bounds.get("north")),
            "south": _english_boundary_line(bounds.get("south")),
            "east": _english_boundary_line(bounds.get("east")),
            "west": _english_boundary_line(bounds.get("west")),
        },
        "sro_name": target.get("sro_name") or rp.get("sro_name"),
        "extent_kind": extent_kind,
        "schedule_remarks_full": remarks_full,
        "raw_table_properties": s0.get("raw_table_properties") or {},
        "customer_language": "en",
        "language_rule": (
            "Customer memorandum must be English: transliterate party names; "
            "use counsel English natures; use boundaries_english (not raw Tamil script)."
        ),
    }


def _schedule_block_for_llm(sched: Dict[str, Any]) -> Dict[str, Any]:
    """One schedule row for the LLM — full remarks, property type, deed table fields."""
    if not isinstance(sched, dict):
        return {}
    sur = sched.get("survey_number") if isinstance(sched.get("survey_number"), dict) else {}
    flat = sched.get("flat_details") if isinstance(sched.get("flat_details"), dict) else {}
    return {
        "schedule_id": sched.get("schedule_id"),
        "property_type": sched.get("property_type"),
        "village": sched.get("village"),
        "street": sched.get("street"),
        "survey_number": sur.get("raw") if sur else sched.get("survey_number"),
        "survey_number_parsed": sur or None,
        "extent": sched.get("extent"),
        "plot_no": sched.get("plot_no"),
        "flat_no": flat.get("flat_no") or sched.get("flat_no"),
        "floor_no": flat.get("floor_no") or sched.get("floor_no"),
        "block_no": flat.get("block_no") or sched.get("block_no") or sched.get("building_block"),
        "ward_no": sched.get("ward_no") or flat.get("ward_no"),
        "door_no": sched.get("door_no") or flat.get("door_no"),
        "apartment_name": sched.get("apartment_name") or flat.get("apartment_name"),
        "town_survey_no": sched.get("town_survey_no"),
        "boundaries": sched.get("boundaries"),
        "raw_table_properties": sched.get("raw_table_properties") or {},
        "flat_details": flat or None,
        "schedule_remarks_full": str(sched.get("schedule_remarks_full") or ""),
        "remarks_facets": sched.get("remarks_facets"),
    }


def _full_table_record_from_entry(
    doc_id: str,
    entry: Dict[str, Any],
    *,
    source: str,
) -> Dict[str, Any]:
    """Full registration-table + schedule base for LLM assessment (main deed and every PR)."""
    rp = entry.get("registration_particulars") if isinstance(entry.get("registration_particulars"), dict) else {}
    parties = entry.get("parties") if isinstance(entry.get("parties"), dict) else {}
    schedules = [s for s in (entry.get("schedules") or []) if isinstance(s, dict)]
    schedule_blocks = [_schedule_block_for_llm(s) for s in schedules]
    s0 = schedule_blocks[0] if schedule_blocks else {}
    property_type = (
        s0.get("property_type")
        or (schedules[0].get("property_type") if schedules else None)
        or rp.get("property_type")
        or entry.get("property_type")
    )
    remarks_parts = [str(b.get("schedule_remarks_full") or "").strip() for b in schedule_blocks if b.get("schedule_remarks_full")]
    doc_remarks = entry.get("document_remarks") or entry.get("remarks") or rp.get("remarks") or ""
    if isinstance(doc_remarks, dict):
        doc_remarks = doc_remarks.get("raw") or doc_remarks.get("full") or json.dumps(doc_remarks, ensure_ascii=False)
    return {
        "document_id": doc_id,
        "source": source,
        "property_type": property_type,
        "registration_particulars": {
            "document_id": rp.get("document_id") or doc_id,
            "document_number": rp.get("document_number"),
            "registration_year": rp.get("registration_year"),
            "sro_name": rp.get("sro_name"),
            "sro_id": rp.get("sro_id"),
            "nature": rp.get("nature") or rp.get("nature_of_deed") or entry.get("nature"),
            "book_type": rp.get("book_type") or rp.get("book_no"),
            "dates": rp.get("dates") or {
                "registration_date": rp.get("registration_date"),
                "execution_date": rp.get("execution_date"),
            },
            "consideration": rp.get("consideration") or rp.get("market_value") or entry.get("consideration"),
        },
        "parties": {
            "executants": parties.get("executants") or [],
            "claimants": parties.get("claimants") or [],
            "executant_names": _party_names(parties, "executants"),
            "claimant_names": _party_names(parties, "claimants"),
        },
        "schedules": schedule_blocks,
        "schedule_remarks_full": "\n\n".join(remarks_parts) if remarks_parts else str(doc_remarks or ""),
        "document_remarks": str(doc_remarks or ""),
        "pr_lineage": entry.get("pr_lineage") or [],
        "llm_base": (
            "Use this full table record (property_type + schedule_remarks_full + schedules) "
            "as the primary facts for this deed — do not rely on truncated summaries alone."
        ),
    }


def _full_table_record_from_ec_snapshot(doc_id: str, snap: Dict[str, Any], *, source: str) -> Dict[str, Any]:
    """When only EC register facts exist — still expose property_type + remarks text if present."""
    snippets = snap.get("schedule_snippets") or []
    if not isinstance(snippets, list):
        snippets = [snippets]
    remarks = "\n".join(str(s) for s in snippets if s).strip()
    property_type = snap.get("property_type") or snap.get("property_class")
    return {
        "document_id": doc_id,
        "source": source,
        "property_type": property_type,
        "registration_particulars": {
            "document_id": doc_id,
            "sro_name": snap.get("sro_name"),
            "nature": snap.get("nature"),
            "dates": {"registration_date": snap.get("registration_date")},
        },
        "parties": snap.get("parties") or {},
        "schedules": [{
            "property_type": property_type,
            "schedule_remarks_full": remarks,
            "survey_number": snap.get("survey_number"),
            "boundaries": snap.get("boundaries"),
        }] if (remarks or property_type or snap.get("survey_number")) else [],
        "schedule_remarks_full": remarks,
        "document_remarks": remarks,
        "pr_lineage": [],
        "ec_snapshot": snap,
        "llm_base": (
            "Certified PDF not on file — use this EC/register table record; "
            "obtain certified copy to verify schedule remarks."
        ),
    }


def _dossier_from_pdf(doc_id: str, ext: Dict[str, Any], source_kind: str) -> Dict[str, Any]:
    entry = _first_entry(ext)
    rp = entry.get("registration_particulars") or {}
    parties = entry.get("parties") or {}
    schedules = entry.get("schedules") or []
    s0 = schedules[0] if schedules and isinstance(schedules[0], dict) else {}
    src = "PDF" if source_kind == "PDF" else "EC_REGISTER"
    raw_nature = rp.get("nature") or entry.get("nature") or rp.get("document_type") or rp.get("nature_of_deed")
    pr_ids = []
    for pr in entry.get("pr_lineage") or []:
        if isinstance(pr, dict):
            did = _norm_doc_id(pr.get("document_id") or pr.get("formatted") or f"{pr.get('doc_no')}/{pr.get('year')}")
            if did:
                pr_ids.append(did)
    full = _full_table_record_from_entry(doc_id, entry, source=src)
    return {
        "document_id": doc_id,
        "nature": raw_nature,
        "counsel_nature": counsel_nature(raw_nature),
        "registration_date": (rp.get("dates") or {}).get("registration_date") or rp.get("registration_date"),
        "sro": rp.get("sro_name"),
        "property_type": full.get("property_type") or s0.get("property_type"),
        "parties": {
            "executants": _party_names(parties, "executants"),
            "claimants": _party_names(parties, "claimants"),
        },
        "schedule_summary": {
            "survey_number": (s0.get("survey_number") or {}).get("raw"),
            "extent": s0.get("extent"),
            "flat_no": (s0.get("flat_details") or {}).get("flat_no") or s0.get("flat_no"),
            "floor": (s0.get("flat_details") or {}).get("floor_no") or s0.get("floor_no"),
            "boundaries": s0.get("boundaries"),
            "property_type": s0.get("property_type"),
            "schedule_remarks_full": str(s0.get("schedule_remarks_full") or ""),
        },
        "full_table_record": full,
        "schedule_remarks_full": full.get("schedule_remarks_full") or "",
        "pr_citations": pr_ids,
        "source": src,
        "extraction": ext,
        "ec_snapshot": None,
    }


def _related_construction_agreements(tree: Dict[str, Any], schedule: Dict[str, Any], chain_ids: List[str]) -> List[Dict[str, Any]]:
    """Pre-filter construction agreements that share subject flat/UDS surveys — not full neighbour dump."""
    flat = str(schedule.get("flat_no") or "").strip()
    surveys = str(schedule.get("survey_number") or "")
    out: List[Dict[str, Any]] = []
    for n in tree.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        did = _norm_doc_id(n.get("document_id"))
        if not did or did in chain_ids:
            continue
        nature = str(n.get("nature") or n.get("document_nature") or "")
        if not re.search(r"construct|கட்டுமான|agreement", nature, re.I):
            continue
        # Keep as related project CA when same surveys appear in node blob or role is OTHER_TARGET
        blob = json.dumps(n, ensure_ascii=False)
        if flat and flat in blob:
            match = "flat_no"
        elif surveys and any(tok.strip() and tok.strip() in blob for tok in surveys.replace(",", " ").split()[:4]):
            match = "survey_overlap"
        else:
            # still list a short capped set of CAs on same project for apartment_uds narrative context
            if str(n.get("role") or "") != "OTHER_TARGET_PARCEL_RECORD":
                continue
            match = "same_project_other_unit"
        if match == "same_project_other_unit" and len([x for x in out if x.get("match") == "same_project_other_unit"]) >= 3:
            continue
        out.append({
            "document_id": did,
            "nature": nature,
            "counsel_nature": counsel_nature(nature),
            "role": n.get("role"),
            "match": match,
            "note": (
                "Unit-linked construction agreement — narrate if it explains flat formation."
                if match != "same_project_other_unit"
                else "Other-unit construction agreement in same project — do not treat as subject title unless schedule matches."
            ),
        })
    return out


def _python_marked_records(
    audit: Dict[str, Any],
    unit_charges: List[Dict[str, Any]],
    *,
    chain_ids: Optional[List[str]] = None,
    max_handoff: int = 40,
) -> List[Dict[str, Any]]:
    """Frozen Python-marked pointers for the LLM (unit charges + capped handoff)."""
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    chain_set = set(chain_ids or [])
    for c in unit_charges:
        did = str(c.get("document_id") or "")
        if did and did not in seen:
            out.append({**c, "mark_source": "unit_matched_ec"})
            seen.add(did)
    handoff = list(audit.get("llm_handoff_candidates") or [])
    # Prefer handoff docs that touch the chain or look like mortgage/POA/CA
    def _prio(cand: Dict[str, Any]) -> int:
        did = str(cand.get("document_id") or cand.get("doc_id") or "")
        nat = str(cand.get("nature") or cand.get("document_nature") or cand.get("category") or "")
        score = 0
        if did in chain_set:
            score += 10
        if re.search(r"mortgage|deposit|poa|power|construct|rectif|sale", nat, re.I):
            score += 5
        return -score

    handoff.sort(key=_prio)
    for cand in handoff:
        if not isinstance(cand, dict):
            continue
        did = str(cand.get("document_id") or cand.get("doc_id") or "")
        if not did or did in seen:
            continue
        out.append({
            "document_id": did,
            "mark_source": "llm_handoff_candidates",
            "nature": cand.get("nature") or cand.get("document_nature"),
            "counsel_nature": counsel_nature(cand.get("nature") or cand.get("document_nature")),
            "reason": cand.get("reason") or cand.get("why") or cand.get("category"),
            "note": "Python-marked for review — narrate only if schedule matches subject; else caution.",
        })
        seen.add(did)
        if len([x for x in out if x.get("mark_source") == "llm_handoff_candidates"]) >= max_handoff:
            break
    return out


def _pr_route(chain_ids: List[str], dossiers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Chronological chain plus LLM read order (main first, then priors)."""
    by_id = {d["document_id"]: d for d in dossiers if d.get("document_id")}
    route = []
    for i, cid in enumerate(chain_ids):
        d = by_id.get(cid) or {"document_id": cid}
        route.append({
            "step": i + 1,
            "document_id": cid,
            "counsel_nature": d.get("counsel_nature") or counsel_nature(d.get("nature")),
            "source": d.get("source"),
            "pr_citations": d.get("pr_citations") or [],
            "read": "main_target" if i == len(chain_ids) - 1 else "prior_in_chain",
        })
    if len(chain_ids) >= 1:
        ordered_ids = [chain_ids[-1]] + list(reversed(chain_ids[:-1]))
    else:
        ordered_ids = list(chain_ids)
    return {
        "chain_chronological": route,
        "llm_read_order": ordered_ids,
        "instruction": (
            "Read the main/target deed first (last id in title_chain_ids), then each prior "
            "in llm_read_order, following pr_citations where present."
        ),
    }


def _compact_charge(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_id": e.get("mortgage_document_id") or e.get("document_id"),
        "registration_date": e.get("registration_date"),
        "nature": e.get("nature") or e.get("encumbrance_type"),
        "mortgagor": e.get("mortgagor"),
        "lender": e.get("lender"),
        "status": e.get("status"),
        "matching_discharge_deed": e.get("matching_discharge_deed"),
        "note": "Candidate only — re-judge whether it burdens the subject unit.",
    }


def _schedule_remarks_text(entry: Dict[str, Any]) -> str:
    for s in entry.get("schedules") or []:
        if isinstance(s, dict) and s.get("schedule_remarks_full"):
            return str(s["schedule_remarks_full"])
    return ""


def _apartment_formation_facts(entry: Dict[str, Any], schedule: Dict[str, Any]) -> Dict[str, Any]:
    """Pull Schedule A/B formation facts only from remarks text — no invention."""
    remarks = _schedule_remarks_text(entry)
    facts: Dict[str, Any] = {
        "schedule_a_extent_sqm": None,
        "schedule_a_extent_sqft": None,
        "dtcp_approval": None,
        "exclusions_noted": [],
        "schedule_b_uds_sqft": schedule.get("uds_sqft"),
        "schedule_b_flat": schedule.get("flat_no"),
        "schedule_b_super_built_up_sqft": schedule.get("super_built_up_sqft"),
        "car_parking": schedule.get("car_parking"),
        "house_tax_assessment": None,
        "eb_service_no": None,
        "remarks_excerpt": remarks[:1200] if remarks else None,
    }
    if not remarks:
        return facts
    m = re.search(r"total extent of\s*([0-9.]+)\s*Sq\.?\s*Mts?\s*equivalent to\s*([0-9.]+)\s*Sq\.?\s*ft", remarks, re.I)
    if m:
        facts["schedule_a_extent_sqm"] = m.group(1)
        facts["schedule_a_extent_sqft"] = m.group(2)
    m = re.search(
        r"(DTCP\s*(?:vide\s*)?Letter\s*No\.?\s*[0-9/A-Z-]+\s*(?:TLPA-?\d+)?\s*dated\s*:?\s*[0-9./-]+)",
        remarks,
        re.I,
    )
    if not m:
        m = re.search(r"(DTCP[^.]{0,100}dated:?\s*[0-9./-]+)", remarks, re.I)
    if m:
        facts["dtcp_approval"] = re.sub(r"\s+", " ", m.group(1)).strip()
    # compressed OCR: DTCPvideLetterNo.867/2012TLPA-2dated:08.04.2013
    if not facts["dtcp_approval"]:
        m = re.search(r"DTCP.*?LetterNo\.?\s*([0-9/A-Z-]+).*?dated:?\s*([0-9./-]+)", remarks, re.I)
        if m:
            facts["dtcp_approval"] = f"DTCP Letter No. {m.group(1)} dated {m.group(2)}"
    for m in re.finditer(r"excluding[^.]{10,120}", remarks, re.I):
        facts["exclusions_noted"].append(m.group(0).strip()[:160])
    m = re.search(r"House Tax Assessment\s*No\.?\s*([0-9/]+)", remarks, re.I)
    if m:
        facts["house_tax_assessment"] = m.group(1)
    m = re.search(r"EB Service No\.?\s*([0-9-]+)", remarks, re.I)
    if m:
        facts["eb_service_no"] = m.group(1)
    return facts


def _party_needles_from_target(target: Dict[str, Any], tree: Optional[Dict[str, Any]] = None) -> Set[str]:
    """Collect party-name fragments from target / chain for optional identity boost."""
    needles: Set[str] = set()
    for key in ("claimants", "executants", "title_holders", "sellers"):
        for n in target.get(key) or []:
            s = str(n or "").strip()
            if len(s) >= 3:
                needles.add(s)
    for n in (tree or {}).get("nodes") or []:
        if not isinstance(n, dict):
            continue
        for key in ("claimants", "executants"):
            for name in n.get(key) or []:
                s = str(name or "").strip()
                if len(s) >= 3:
                    needles.add(s)
    return needles


def _survey_overlap(subject_surveys: str, entry_surveys: str) -> bool:
    subj = {tok.strip().upper() for tok in re.split(r"[,;/]+", subject_surveys or "") if tok.strip()}
    ent = str(entry_surveys or "").upper()
    if not subj or not ent:
        return False
    return any(tok in ent for tok in subj)


def _ledger_entry_matches_unit(entry: Dict[str, Any], schedule: Dict[str, Any], party_needles: Set[str]) -> bool:
    """True when flat, plot, door, or (extent+survey) match the subject unit."""
    flat = str(schedule.get("flat_no") or "").strip()
    plot = _norm_plot_token(schedule.get("plot_no"))
    door = _norm_door_token(schedule.get("door_no"))
    uds = schedule.get("uds_sqft")
    land = schedule.get("land_extent_sqft")
    try:
        uds_f = float(uds) if uds is not None else None
    except (TypeError, ValueError):
        uds_f = None
    try:
        land_f = float(land) if land is not None else None
    except (TypeError, ValueError):
        land_f = None
    surveys = str(schedule.get("survey_number") or "")
    for s in entry.get("schedules") or []:
        if not isinstance(s, dict):
            continue
        s_flat = str(s.get("flat_no") or (s.get("flat_details") or {}).get("flat_no") or "").strip()
        if flat and flat in s_flat:
            return True
        if flat and s_flat and flat == re.sub(r"\D", "", s_flat):
            return True
        s_plot = _norm_plot_token(s.get("plot_no") or s.get("plot") or s.get("entry_plot"))
        if plot and s_plot and plot == s_plot:
            return True
        s_door = _norm_door_token(s.get("door_no") or s.get("door"))
        if door and s_door and door == s_door:
            return True
        ext = (s.get("extent") or {}).get("sqft") if isinstance(s.get("extent"), dict) else s.get("extent")
        try:
            ext_f = float(ext) if ext is not None else None
        except (TypeError, ValueError):
            ext_f = None
        s_surv = str((s.get("survey_number") or {}).get("raw") or s.get("survey_raw") or "")
        # Apartment UDS: extent + survey + party overlap
        if uds_f is not None and ext_f is not None and abs(ext_f - uds_f) < 0.15:
            if _survey_overlap(surveys, s_surv):
                names = json.dumps(entry.get("parties") or {}, ensure_ascii=False)
                if not party_needles or any(p and p in names for p in party_needles):
                    return True
        # Plot / building: same land extent + survey overlap (party optional)
        if land_f is not None and ext_f is not None and abs(ext_f - land_f) < 1.0:
            if _survey_overlap(surveys, s_surv):
                return True
    return False


def _unit_matched_ledger_charges(
    ledger: Dict[str, Any],
    schedule: Dict[str, Any],
    target: Dict[str, Any],
    chain_ids: List[str],
    *,
    tree: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Mortgage / DOTD / modification / release rows that match the subject unit on EC JSON."""
    party_needles = _party_needles_from_target(target, tree)

    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()

    def consider(entry: Dict[str, Any]) -> None:
        rp = entry.get("registration_particulars") or {}
        did = _norm_doc_id(entry.get("document_id") or rp.get("document_id"))
        if not did or did in seen or did in chain_ids:
            return
        nature = str(rp.get("nature_of_deed") or entry.get("nature_category") or "")
        if not _is_charge_nature(nature, entry.get("nature_category")):
            return
        if not _ledger_entry_matches_unit(entry, schedule, party_needles):
            return
        seen.add(did)
        parties = entry.get("parties") or {}
        sch0 = (entry.get("schedules") or [{}])[0] if entry.get("schedules") else {}
        out.append({
            "document_id": did,
            "kind": "unit_matched_ec_charge",
            "nature": nature or entry.get("nature_category"),
            "counsel_nature": counsel_nature(nature or entry.get("nature_category")),
            "registration_date": (rp.get("dates") or {}).get("registration_date"),
            "sro": rp.get("sro_name"),
            "sro_english": "Trichy Joint 1" if "திருச்சி" in str(rp.get("sro_name") or "") else rp.get("sro_name"),
            "executants": _party_names(parties, "executants"),
            "claimants": _party_names(parties, "claimants"),
            "schedule_summary": {
                "flat_no": sch0.get("flat_no") if isinstance(sch0, dict) else None,
                "plot_no": (sch0.get("plot_no") or sch0.get("plot")) if isinstance(sch0, dict) else None,
                "door_no": (sch0.get("door_no") or sch0.get("door")) if isinstance(sch0, dict) else None,
                "extent": sch0.get("extent") if isinstance(sch0, dict) else None,
                "survey_number": (
                    ((sch0.get("survey_number") or {}).get("raw") if isinstance(sch0.get("survey_number"), dict) else sch0.get("survey_number"))
                    if isinstance(sch0, dict) else None
                ),
            },
            "match_basis": "flat / plot / door / land-extent+survey (or UDS+survey+party) on EC ledger JSON",
            "note": "Material unit-matched charge from EC — must appear in encumbrances narrative.",
            "customer_language": "en",
        })

    for row in _iter_ledger_rows(ledger):
        consider(row)
    # also deep-walk nested copies (tier2 misfiles)
    def walk(o: Any) -> None:
        if isinstance(o, dict):
            if o.get("registration_particulars") and o.get("parties"):
                consider(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(ledger)
    return out


def _subsequent_dealings(
    tree: Dict[str, Any],
    chain_ids: List[str],
    audit: Dict[str, Any],
    *,
    unit_charges: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Unit-linked later acts; prefer EC unit-matched charges over neighbour dumps."""
    chain_set = set(chain_ids)
    out: List[Dict[str, Any]] = list(unit_charges or [])
    seen = {str(x.get("document_id")) for x in out if x.get("document_id")}

    # Scrutiny active charges — keep but flag for re-judge (may be neighbours)
    for e in (audit.get("active_encumbrances") or [])[:12]:
        if not isinstance(e, dict):
            continue
        did = str(e.get("mortgage_document_id") or e.get("document_id") or "")
        if did in seen:
            continue
        out.append({
            "document_id": did,
            "kind": "scrutiny_active_candidate",
            "nature": e.get("nature") or e.get("encumbrance_type"),
            "registration_date": e.get("registration_date"),
            "mortgagor": e.get("mortgagor"),
            "lender": e.get("lender"),
            "status": e.get("status"),
            "note": "Scrutiny candidate — narrate only if schedule matches subject flat/UDS.",
        })
        seen.add(did)
    for e in (audit.get("discharged_encumbrances") or [])[:8]:
        if not isinstance(e, dict):
            continue
        did = str(e.get("mortgage_document_id") or e.get("document_id") or "")
        if did in seen:
            continue
        out.append({
            "document_id": did,
            "kind": "scrutiny_discharged_candidate",
            "nature": e.get("nature") or e.get("encumbrance_type"),
            "registration_date": e.get("registration_date"),
            "matching_discharge_deed": e.get("matching_discharge_deed"),
            "note": "Discharged candidate — confirm identity match to subject unit.",
        })
        seen.add(did)
    for n in tree.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        did = _norm_doc_id(n.get("document_id"))
        if not did or did in chain_set or did in seen:
            continue
        role = str(n.get("role") or "").upper()
        nature = str(n.get("nature") or n.get("document_nature") or "")
        if role in ("CONVEYANCE_OUTSIDE_CHAIN", "OTHER_TARGET_PARCEL_RECORD"):
            continue
        if any(k in role for k in ("MORTGAGE", "RELEASE", "DISCHARGE", "RECTIF", "MODIF", "POA", "ENCUMBRANCE")) or _is_charge_nature(nature):
            out.append({
                "document_id": did,
                "kind": "tree_subsequent",
                "role": n.get("role"),
                "nature": nature,
                "counsel_nature": counsel_nature(nature),
                "registration_date": n.get("registration_date"),
            })
            seen.add(did)
    return out


def build_advocate_opinion_input(run_dir: Path) -> Dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    report_path, final = _find_scrutiny(run_dir)
    report = _load_json(report_path)
    audit = (report.get("title_scrutiny_audit") or {}) if isinstance(report, dict) else {}
    tree = _title_tree(run_dir, final)
    chain_ids = [str(x) for x in (tree.get("chain") or []) if x]
    target = audit.get("target_property") or {}
    if not chain_ids and target.get("document_id"):
        chain_ids = [str(target["document_id"])]

    tree_by_id: Dict[str, Dict[str, Any]] = {}
    for n in tree.get("nodes") or []:
        if isinstance(n, dict) and n.get("document_id"):
            tree_by_id[str(n["document_id"])] = n

    ledger = _load_final_ledger(run_dir, final)

    # Load extractions from deeds/ and also root run extraction for target
    extractions: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for folder in _deed_folders(run_dir):
        did = _doc_id_from_folder(folder.name)
        if not did:
            continue
        ext = _load_deed_extraction(folder)
        if not ext:
            continue
        src = "PDF"
        blob = json.dumps(ext, ensure_ascii=False)
        if "EC_LEDGER_RESOLVED" in blob or ext.get("source") == "EC_LEDGER_RESOLVED":
            src = "EC_LEDGER_RESOLVED"
        for e in ext.get("entries") or []:
            if isinstance(e, dict) and str(e.get("source") or "").upper().startswith("EC_LEDGER"):
                src = "EC_LEDGER_RESOLVED"
                break
        extractions[did] = (ext, src)

    # Target root extraction if missing from deeds/
    root_ext = run_dir / "02_pdf_detailed_extraction.json"
    tid = str(target.get("document_id") or "")
    if tid and tid not in extractions and root_ext.is_file():
        extractions[tid] = (_load_json(root_ext), "PDF")

    deed_dossiers: List[Dict[str, Any]] = []
    deed_blobs: List[Dict[str, Any]] = []
    source_kinds: Dict[str, str] = {}
    present_ids: Set[str] = set(extractions.keys())

    for cid in chain_ids:
        if cid in extractions:
            ext, sk = extractions[cid]
            source_kinds[cid] = sk
            dossier = _dossier_from_pdf(cid, ext, sk)
            deed_dossiers.append(dossier)
            deed_blobs.append({
                "document_id": cid,
                "source_kind": sk,
                "extraction": ext,
            })
        else:
            snap = _ec_snapshot_for(cid, ledger, tree_by_id.get(cid))
            # CITED_ONLY if literally nothing in register; else EC_REGISTER
            has_facts = bool(snap.get("nature") or snap.get("registration_date") or snap.get("parties"))
            source = "EC_REGISTER" if has_facts else "CITED_ONLY"
            source_kinds[cid] = source
            raw_n = snap.get("nature")
            # Prefer tree nature when snap is thin
            if tree_by_id.get(cid):
                raw_n = raw_n or tree_by_id[cid].get("nature") or tree_by_id[cid].get("document_nature")
            full_ec = _full_table_record_from_ec_snapshot(cid, snap, source=source)
            deed_dossiers.append({
                "document_id": cid,
                "nature": raw_n,
                "counsel_nature": counsel_nature(raw_n),
                "registration_date": snap.get("registration_date"),
                "sro": snap.get("sro_name"),
                "property_type": full_ec.get("property_type"),
                "parties": snap.get("parties") or {},
                "schedule_summary": {
                    "snippets": snap.get("schedule_snippets") or [],
                    "property_type": full_ec.get("property_type"),
                    "schedule_remarks_full": full_ec.get("schedule_remarks_full") or "",
                },
                "full_table_record": full_ec,
                "schedule_remarks_full": full_ec.get("schedule_remarks_full") or "",
                "pr_citations": [],
                "source": source,
                "extraction": None,
                "ec_snapshot": snap,
            })

    # Subject schedule from target extraction
    subject_schedule: Dict[str, Any] = {}
    target_entry: Dict[str, Any] = {}
    if tid and tid in extractions:
        target_entry = _first_entry(extractions[tid][0])
        subject_schedule = _schedule_from_extraction(target_entry, target)
    elif extractions:
        first_ext = next(iter(extractions.values()))[0]
        target_entry = _first_entry(first_ext)
        subject_schedule = _schedule_from_extraction(target_entry, target)
    else:
        subject_schedule = {
            "document_id": tid,
            "property_class": target.get("property_class"),
            "flat_no": (target.get("identity_fingerprint") or {}).get("flat"),
            "uds_sqft": target.get("extent_sqft"),
            "survey_number": target.get("survey_number"),
            "sro_name": target.get("sro_name"),
            "extent_kind": target.get("extent_kind"),
            "boundaries": target.get("boundaries") or {},
            "car_parking": {"allotted": None, "slot": None},
        }

    apartment_formation = _apartment_formation_facts(target_entry, subject_schedule)
    unit_charges = _unit_matched_ledger_charges(
        ledger, subject_schedule, target, chain_ids, tree=tree
    )
    property_shape = classify_property_shape(target, subject_schedule)
    related_cas = _related_construction_agreements(tree, subject_schedule, chain_ids)
    python_marked = _python_marked_records(audit, unit_charges, chain_ids=chain_ids)
    pr_route = _pr_route(chain_ids, deed_dossiers)

    missing: List[Dict[str, Any]] = []
    for d in deed_dossiers:
        if d.get("source") in ("EC_REGISTER", "CITED_ONLY"):
            missing.append({
                "document_id": d["document_id"],
                "reason": (
                    "Certified copy not yet on the file; particulars available from the "
                    "encumbrance register / chain citation. Obtain certified copy for confirmation."
                ),
                "suggested_command": "FETCH_MISSING_DEED",
                "source": d.get("source"),
            })

    charges = {
        "active_candidates": [
            _compact_charge(e) for e in (audit.get("active_encumbrances") or []) if isinstance(e, dict)
        ],
        "discharged_candidates": [
            _compact_charge(e) for e in (audit.get("discharged_encumbrances") or []) if isinstance(e, dict)
        ][:15],
        "parent_parcel_candidates": [
            _compact_charge(e) for e in (audit.get("parent_parcel_encumbrances") or []) if isinstance(e, dict)
        ][:15],
        "filter_note": "Candidates only — narrate solely charges that burden the subject unit.",
    }

    subsequent = _subsequent_dealings(tree, chain_ids, audit, unit_charges=unit_charges)

    internal_hints = {
        "overall_title_risk": audit.get("overall_title_risk"),
        "legal_opinion_summary": audit.get("legal_opinion_summary"),
        "requisitions": audit.get("requisitions"),
        "chain_continuity_status": audit.get("chain_continuity_status"),
        "label": "INTERNAL ONLY — never copy process wording into customer fields.",
    }

    known: Set[str] = set(chain_ids) | present_ids
    for section in ("active_candidates", "discharged_candidates", "parent_parcel_candidates"):
        for e in charges[section]:
            if e.get("document_id"):
                known.add(str(e["document_id"]))
    for m in missing:
        known.add(str(m["document_id"]))
    for s in subsequent:
        if s.get("document_id"):
            known.add(str(s["document_id"]))
    for c in unit_charges:
        if c.get("document_id"):
            known.add(str(c["document_id"]))

    # Main + each PR: expose full table record (property_type + full schedule remarks) as LLM base.
    dossiers_by_id = {str(d.get("document_id")): d for d in deed_dossiers if d.get("document_id")}
    main_full = None
    if tid and tid in dossiers_by_id:
        main_full = dossiers_by_id[tid].get("full_table_record")
    if main_full is None and tid and tid in extractions:
        main_full = _full_table_record_from_entry(tid, _first_entry(extractions[tid][0]), source=extractions[tid][1])

    target_for_llm = dict(target) if isinstance(target, dict) else {}
    if main_full:
        target_for_llm["property_type"] = main_full.get("property_type") or target_for_llm.get("property_type")
        target_for_llm["schedule_remarks_full"] = main_full.get("schedule_remarks_full") or ""
        target_for_llm["full_table_record"] = main_full

    return {
        "pack_version": PACK_VERSION,
        "prompt_version": PROMPT_VERSION,
        "schema_version_expected": SCHEMA_VERSION,
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "target": target_for_llm,
        "main_deed_full_table_record": main_full,
        "property_shape": property_shape,
        "subject_property_schedule": subject_schedule,
        "apartment_formation": apartment_formation,
        "title_chain_ids": chain_ids,
        "pr_route": pr_route,
        "deed_dossiers": deed_dossiers,
        "deed_records": deed_blobs,
        "deed_source_kinds": source_kinds,
        "python_marked_records": python_marked,
        "related_construction_agreements": related_cas,
        "unit_matched_charges": unit_charges,
        "subsequent_dealings": subsequent,
        "material_charge_candidates": charges,
        "product": {
            "kind": "preliminary_title_check",
            "not_a_legal_opinion": True,
            "ai_generated": True,
            "not_advocates": True,
            "customer_promise": (
                "On a reading of the target deed, the prior deeds in this brief, and the "
                "encumbrance extract, narrate how title appears to derive and state unit "
                "mortgages/deposits; tell where to obtain certified copies — do not assure clear title. "
                "Never mention internal systems or how this brief was assembled."
            ),
            "voice": "advocate_trace_ec_and_deeds",
        },
        "evidence_rules": {
            "no_hallucination": True,
            "use_only_ec_and_deed_json": True,
            "must_narrate_unit_matched_charges": True,
            "must_use_pr_and_deed_records": True,
            "must_use_full_table_record_and_schedule_remarks": True,
            "forbid_disbursement_language": True,
            "forbid_no_encumbrance_when_unit_charges": True,
        },
        "internal_hints": internal_hints,
        "python_hints": internal_hints,
        "missing_cited_documents": missing,
        "known_document_ids": sorted(known),
        "customer_output_rules": {
            "no_disposition_codes": True,
            "no_removed_tables": True,
            "no_python_disagreement_section": True,
            "no_process_language": True,
            "strip_internal_notes_from_html": True,
            "narrate_ec_register_when_no_certified_copy": True,
            "forbid_unable_to_trace": True,
            "customer_language": "en",
            "transliterate_party_names": True,
            "use_counsel_nature_english": True,
            "use_boundaries_english": True,
            "forbid_tamil_script_in_customer_fields": True,
        },
    }


def build_advocate_opinion_pack(run_dir: Path) -> Path:
    run_dir = Path(run_dir).resolve()
    _, final = _find_scrutiny(run_dir)
    final.mkdir(parents=True, exist_ok=True)
    pack_dir = final / ADVOCATE_PACK_DIR_NAME
    if pack_dir.exists():
        shutil.rmtree(pack_dir)
    pack_dir.mkdir(parents=True)

    review_input = build_advocate_opinion_input(run_dir)
    try:
        from engines.engine_d.compose_system_prompt import compose_advocate_system_prompt
        system_prompt = compose_advocate_system_prompt(
            property_shape=str(review_input.get("property_shape") or "")
        )
    except Exception:
        system_prompt = _PROMPT_PATH.read_text(encoding="utf-8")
    schema = _load_json(_SCHEMA_PATH)
    fetch_schema = _load_json(_FETCH_SCHEMA_PATH)

    (pack_dir / "00_SYSTEM_PROMPT.md").write_text(system_prompt, encoding="utf-8")
    _write_json(pack_dir / "01_INPUT.json", review_input)
    _write_json(pack_dir / "02_OUTPUT_SCHEMA.json", schema)
    _write_json(pack_dir / "02b_FETCH_COMMAND_SCHEMA.json", fetch_schema)
    (pack_dir / "README.txt").write_text(
        f"""Advocate Opinion Pack ({PACK_VERSION}) — Preliminary Title Check
================================================================
00_SYSTEM_PROMPT.md — skill-composed (advocate-title-opinion-tn)
01_INPUT.json — main_deed_full_table_record, property_shape, schedule (+ full remarks),
                pr_route, dossiers (each with full_table_record), python_marked_records, unit charges
02_OUTPUT_SCHEMA.json — advocate_opinion_v2
02b_FETCH_COMMAND_SCHEMA.json — FETCH_MISSING_DEED (staff only)

Product: narrate title derivation + unit mortgages; AI-generated preliminary check; not a legal opinion.
Customer HTML: FINAL_OUTPUT/customer/Advocate_Opinion.html
""",
        encoding="utf-8",
    )
    return pack_dir
