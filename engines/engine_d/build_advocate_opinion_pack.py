"""Build Advocate Opinion Pack from a completed run (post-run, no portal).

Writes ``FINAL_OUTPUT/Advocate_Opinion_Pack/`` with full deed JSON when present,
material charge candidates, Python hints, and missing-doc list.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

PROMPT_VERSION = "advocate-opinion-v1"
PACK_VERSION = "1.0"
SCHEMA_VERSION = "advocate_opinion_v1"
ADVOCATE_PACK_DIR_NAME = "Advocate_Opinion_Pack"

_ENGINE_D = Path(__file__).resolve().parent
_PROMPT_PATH = _ENGINE_D / "prompts" / "advocate_opinion_v1.md"
_SCHEMA_PATH = _ENGINE_D / "schemas" / "advocate_opinion_v1.json"
_FETCH_SCHEMA_PATH = _ENGINE_D / "schemas" / "llm_missing_deed_fetch_command_v1.json"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _find_scrutiny(run_dir: Path) -> Tuple[Path, Path]:
    final = run_dir / "FINAL_OUTPUT"
    for p in (final / "Scrutiny_Report.json", run_dir / "06_title_scrutiny_report.json"):
        if p.is_file():
            html = final / "Scrutiny_Report.html"
            if not html.is_file():
                html = run_dir / "06_title_scrutiny_dossier.html"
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
    import re
    m = re.search(r"(\d{1,7})_(\d{4})", name)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _load_deed_extraction(folder: Path) -> Optional[Dict[str, Any]]:
    for name in ("02_pdf_detailed_extraction.json", "02_pdf_extraction.json"):
        p = folder / name
        if p.is_file():
            data = _load_json(p)
            return data if isinstance(data, dict) else None
    return None


def _compact_charge(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_id": e.get("mortgage_document_id") or e.get("document_id"),
        "registration_date": e.get("registration_date"),
        "nature": e.get("nature") or e.get("encumbrance_type"),
        "mortgagor": e.get("mortgagor"),
        "lender": e.get("lender"),
        "status": e.get("status"),
        "matching_discharge_deed": e.get("matching_discharge_deed"),
        "python_hint": "May over-include other flats — re-judge for subject unit.",
    }


def _ec_floor_disclosure() -> str:
    try:
        from engines.engine_b.ec_constants import ec_coverage_disclosure, ec_system_start_date
        return ec_coverage_disclosure(ec_system_start_date())
    except Exception:
        return (
            "Encumbrance Certificate searches use the configured EC start floor "
            "(default 01-Jan-1975; pilot AI_LEGAL_EC_START_DATE=01-Jan-1990). "
            "History before that floor is expected via PR/citation deeds only."
        )


def _coverage_disclosure(audit: Dict[str, Any]) -> str:
    cov = audit.get("coverage_assessment") or {}
    status = cov.get("status") or cov.get("audit_status") or audit.get("overall_title_risk") or ""
    return (
        f"Automated coverage status: {status or 'UNKNOWN'}. "
        + _ec_floor_disclosure()
    )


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

    deed_blobs: List[Dict[str, Any]] = []
    present_ids: Set[str] = set()
    source_kinds: Dict[str, str] = {}
    for folder in _deed_folders(run_dir):
        did = _doc_id_from_folder(folder.name)
        if not did:
            continue
        ext = _load_deed_extraction(folder)
        if not ext:
            # empty folder = missing
            continue
        present_ids.add(did)
        # Detect EC-ledger projection vs PDF
        src = "PDF"
        blob = json.dumps(ext, ensure_ascii=False)
        if "EC_LEDGER_RESOLVED" in blob or (ext.get("source") == "EC_LEDGER_RESOLVED"):
            src = "EC_LEDGER_RESOLVED"
        # also check entries meta
        for e in ext.get("entries") or []:
            if isinstance(e, dict) and str(e.get("source") or "").upper().startswith("EC_LEDGER"):
                src = "EC_LEDGER_RESOLVED"
                break
        source_kinds[did] = src
        deed_blobs.append({
            "document_id": did,
            "folder": folder.name,
            "source_kind": src,
            "extraction": ext,
        })

    missing: List[Dict[str, Any]] = []
    for cid in chain_ids:
        if cid not in present_ids:
            missing.append({
                "document_id": cid,
                "reason": "Cited in title chain but no deed extraction folder on disk.",
                "suggested_command": "FETCH_MISSING_DEED",
            })
    # empty deed folders
    for folder in _deed_folders(run_dir):
        did = _doc_id_from_folder(folder.name)
        if did and did not in present_ids:
            missing.append({
                "document_id": did,
                "reason": f"Folder {folder.name} exists but has no extraction JSON.",
                "suggested_command": "FETCH_MISSING_DEED",
            })

    # Material charge candidates: active + parent (LLM re-judges)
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
        "filter_note": (
            "These are Python candidates. Drop other-unit / neighbour charges that do not "
            "burden the subject flat/plot/UDS."
        ),
    }

    python_hints = {
        "overall_title_risk": audit.get("overall_title_risk"),
        "legal_opinion_summary": audit.get("legal_opinion_summary"),
        "requisitions": audit.get("requisitions"),
        "chain_continuity_status": audit.get("chain_continuity_status"),
        "coverage_disclosure": _coverage_disclosure(audit),
        "label": "Automated hints — may over-include neighbours; you must re-judge.",
    }

    known: Set[str] = set(chain_ids) | present_ids
    for section in ("active_candidates", "discharged_candidates", "parent_parcel_candidates"):
        for e in charges[section]:
            if e.get("document_id"):
                known.add(str(e["document_id"]))
    for m in missing:
        known.add(str(m["document_id"]))

    return {
        "pack_version": PACK_VERSION,
        "prompt_version": PROMPT_VERSION,
        "schema_version_expected": SCHEMA_VERSION,
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "target": target,
        "title_chain_ids": chain_ids,
        "deed_records": deed_blobs,
        "deed_source_kinds": source_kinds,
        "material_charge_candidates": charges,
        "python_hints": python_hints,
        "missing_cited_documents": missing,
        "known_document_ids": sorted(known),
        "ec_coverage_disclosure": _ec_floor_disclosure(),
        "customer_output_rules": {
            "no_disposition_codes": True,
            "no_removed_tables": True,
            "no_python_disagreement_section": True,
            "strip_internal_notes_from_html": True,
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
00_SYSTEM_PROMPT.md — advocate-opinion-v1 system prompt
01_INPUT.json — full deed JSON (when on disk) + charges + Python hints + missing docs
02_OUTPUT_SCHEMA.json — advocate_opinion_v1
02b_FETCH_COMMAND_SCHEMA.json — FETCH_MISSING_DEED command shape

Customer HTML is written to FINAL_OUTPUT/customer/Advocate_Opinion.html (and a copy at FINAL_OUTPUT/Advocate_Opinion.html).
Staff Python Scrutiny_Report remains unchanged.
""",
        encoding="utf-8",
    )
    return pack_dir
