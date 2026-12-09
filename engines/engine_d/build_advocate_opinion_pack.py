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

    flat_no = (
        _facet_val(facets, "identity", "flat")
        or flat.get("flat_no")
        or s0.get("flat_no")
        or (target.get("identity_fingerprint") or {}).get("flat")
    )
    floor = (
        _facet_val(facets, "identity", "floor")
        or flat.get("floor_no")
        or s0.get("floor_no")
    )
    block = (
        _facet_val(facets, "identity", "building_block")
        or flat.get("block_no")
        or s0.get("block_no")
        or s0.get("building_block")
    )
    apartment = (
        _facet_val(facets, "identity", "apartment_name")
        or flat.get("apartment_name")
        or s0.get("apartment_name")
    )
    street = _facet_val(facets, "identity", "street") or s0.get("street")
    village = s0.get("village") or target.get("village")
    surveys = (s0.get("survey_number") or {}).get("raw") or target.get("survey_number")
    boundaries = s0.get("boundaries") if isinstance(s0.get("boundaries"), dict) else {}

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
    return {
        "document_id": target.get("document_id") or rp.get("document_id"),
        "property_class": target.get("property_class") or s0.get("property_type") or "FLAT_APARTMENT",
        "flat_no": str(flat_no).strip() if flat_no else None,
        "floor": str(floor).strip() if floor else None,
        "block": str(block).strip() if block else None,
        "apartment_name": str(apartment).strip() if apartment else None,
        "uds_sqft": float(uds) if isinstance(uds, (int, float)) or (isinstance(uds, str) and uds.replace(".", "", 1).isdigit()) else uds,
        "super_built_up_sqft": super_bu,
        "built_up_sqft": built,
        "carpet_sqft": carpet,
        "car_parking": car_parking,
        "survey_number": surveys,
        "street": street,
        "village": village,
        "boundaries": {
            "north": boundaries.get("north"),
            "south": boundaries.get("south"),
            "east": boundaries.get("east"),
            "west": boundaries.get("west"),
            "raw": boundaries.get("raw"),
        },
        "sro_name": target.get("sro_name") or rp.get("sro_name"),
        "extent_kind": target.get("extent_kind") or "UDS",
    }


def _dossier_from_pdf(doc_id: str, ext: Dict[str, Any], source_kind: str) -> Dict[str, Any]:
    entry = _first_entry(ext)
    rp = entry.get("registration_particulars") or {}
    parties = entry.get("parties") or {}
    schedules = entry.get("schedules") or []
    s0 = schedules[0] if schedules and isinstance(schedules[0], dict) else {}
    src = "PDF" if source_kind == "PDF" else "EC_REGISTER"
    return {
        "document_id": doc_id,
        "nature": rp.get("nature") or entry.get("nature") or rp.get("document_type"),
        "registration_date": (rp.get("dates") or {}).get("registration_date") or rp.get("registration_date"),
        "sro": rp.get("sro_name"),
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
        },
        "source": src,
        "extraction": ext,
        "ec_snapshot": None,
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


def _subsequent_dealings(
    tree: Dict[str, Any],
    chain_ids: List[str],
    audit: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Unit-linked later acts; exclude neighbour layout sales dumps."""
    chain_set = set(chain_ids)
    out: List[Dict[str, Any]] = []
    # Active / discharged encumbrances already unit-filtered by scrutiny (still re-judge)
    for e in (audit.get("active_encumbrances") or [])[:12]:
        if not isinstance(e, dict):
            continue
        out.append({
            "document_id": e.get("mortgage_document_id") or e.get("document_id"),
            "kind": "encumbrance_active",
            "nature": e.get("nature") or e.get("encumbrance_type"),
            "registration_date": e.get("registration_date"),
            "status": e.get("status"),
            "note": "Confirm this charge binds the subject flat/UDS before narrating.",
        })
    for e in (audit.get("discharged_encumbrances") or [])[:8]:
        if not isinstance(e, dict):
            continue
        out.append({
            "document_id": e.get("mortgage_document_id") or e.get("document_id"),
            "kind": "encumbrance_discharged",
            "nature": e.get("nature") or e.get("encumbrance_type"),
            "registration_date": e.get("registration_date"),
            "matching_discharge_deed": e.get("matching_discharge_deed"),
            "note": "Discharged candidate — confirm identity match to subject unit.",
        })
    # Tree nodes: keep RECTIFICATION / MORTGAGE / RELEASE style roles that are not neighbour conveyances
    for n in tree.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        did = _norm_doc_id(n.get("document_id"))
        if not did or did in chain_set:
            continue
        role = str(n.get("role") or "").upper()
        nature = str(n.get("nature") or n.get("document_nature") or "")
        if role in ("CONVEYANCE_OUTSIDE_CHAIN", "OTHER_TARGET_PARCEL_RECORD"):
            # Skip other-flat project conveyances / construction agreements by default
            continue
        if any(k in role for k in ("MORTGAGE", "RELEASE", "DISCHARGE", "RECTIF", "MODIF", "POA")) or any(
            k in nature.lower() for k in ("mortgage", "discharge", "release", "rectif", "deposit")
        ):
            out.append({
                "document_id": did,
                "kind": "tree_subsequent",
                "role": n.get("role"),
                "nature": nature,
                "registration_date": n.get("registration_date"),
            })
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
            deed_dossiers.append({
                "document_id": cid,
                "nature": snap.get("nature"),
                "registration_date": snap.get("registration_date"),
                "sro": snap.get("sro_name"),
                "parties": snap.get("parties") or {},
                "schedule_summary": {"snippets": snap.get("schedule_snippets") or []},
                "source": source,
                "extraction": None,
                "ec_snapshot": snap,
            })

    # Subject schedule from target extraction
    subject_schedule: Dict[str, Any] = {}
    if tid and tid in extractions:
        subject_schedule = _schedule_from_extraction(_first_entry(extractions[tid][0]), target)
    elif extractions:
        # fallback any
        first_ext = next(iter(extractions.values()))[0]
        subject_schedule = _schedule_from_extraction(_first_entry(first_ext), target)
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

    subsequent = _subsequent_dealings(tree, chain_ids, audit)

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

    return {
        "pack_version": PACK_VERSION,
        "prompt_version": PROMPT_VERSION,
        "schema_version_expected": SCHEMA_VERSION,
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "target": target,
        "subject_property_schedule": subject_schedule,
        "title_chain_ids": chain_ids,
        "deed_dossiers": deed_dossiers,
        "deed_records": deed_blobs,
        "deed_source_kinds": source_kinds,
        "subsequent_dealings": subsequent,
        "material_charge_candidates": charges,
        "internal_hints": internal_hints,
        # keep python_hints alias for older callers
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

    system_prompt = _PROMPT_PATH.read_text(encoding="utf-8")
    schema = _load_json(_SCHEMA_PATH)
    fetch_schema = _load_json(_FETCH_SCHEMA_PATH)
    review_input = build_advocate_opinion_input(run_dir)

    (pack_dir / "00_SYSTEM_PROMPT.md").write_text(system_prompt, encoding="utf-8")
    _write_json(pack_dir / "01_INPUT.json", review_input)
    _write_json(pack_dir / "02_OUTPUT_SCHEMA.json", schema)
    _write_json(pack_dir / "02b_FETCH_COMMAND_SCHEMA.json", fetch_schema)
    (pack_dir / "README.txt").write_text(
        f"""Advocate Opinion Pack ({PACK_VERSION})
=====================================
00_SYSTEM_PROMPT.md — advocate-opinion-v2 (bank-style customer memo)
01_INPUT.json — subject schedule + deed dossiers (PDF|EC_REGISTER) + subsequent dealings
02_OUTPUT_SCHEMA.json — advocate_opinion_v2
02b_FETCH_COMMAND_SCHEMA.json — FETCH_MISSING_DEED (staff only)

Customer HTML: FINAL_OUTPUT/customer/Advocate_Opinion.html
Staff Scrutiny_Report remains unchanged. Never expose internal_hints to the client.
""",
        encoding="utf-8",
    )
    return pack_dir
