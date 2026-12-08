"""Build a filtered LLM Review Pack from a completed Engine C run.

Read-only on existing artefacts. Writes only under ``FINAL_OUTPUT/LLM_Review_Pack/``.
Does not modify ``Scrutiny_Report.*`` or re-run Engines A/B/C.
"""
from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

PROMPT_VERSION = "reasoned-report-v1"
PACK_VERSION = "1.0"
SCHEMA_VERSION = "llm_reasoned_report_v1"
PACK_DIR_NAME = "LLM_Review_Pack"

_ENGINE_D = Path(__file__).resolve().parent
_PROMPT_PATH = _ENGINE_D / "prompts" / "reasoned_report_v1.md"
_SCHEMA_PATH = _ENGINE_D / "schemas" / "llm_reasoned_report_v1.json"

# Caps keep the pack token-safe for a single-shot experiment.
_MAX_HANDOFF = 120
_MAX_ELIM_EXAMPLES_PER_BUCKET = 12
_MAX_TIER2_EXAMPLES = 40
_RELATED_DISPOSITIONS = {
    "CONFIRMED_CHAIN_OF_TITLE",
    "SAME_PARCEL",
    "SAME_LAND_DIFFERENT_UNIT",
    "PARENT_PARCEL",
    "NEIGHBOR",
    "SIBLING_OR_REMAINDER",
    "CONFLICTING_IDENTITY",
}


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _party_names(parties: Any, role: str) -> List[str]:
    block = (parties or {}).get(role) or []
    out: List[str] = []
    for p in block:
        if not isinstance(p, dict):
            continue
        name = (p.get("name") or p.get("raw") or "").strip()
        if name:
            out.append(name)
    return out


def _compact_schedule(sched: Dict[str, Any]) -> Dict[str, Any]:
    sn = sched.get("survey_number") or {}
    if not isinstance(sn, dict):
        sn = {"raw": sn}
    ext = sched.get("extent") or {}
    if not isinstance(ext, dict):
        ext = {"raw": ext}
    return {
        "schedule_id": sched.get("schedule_id"),
        "property_type": sched.get("property_type"),
        "village": sched.get("village"),
        "street": sched.get("street"),
        "survey_raw": sn.get("raw") or sn.get("survey"),
        "plot": sched.get("plot_number") or sched.get("plot") or sched.get("site_number"),
        "flat": sched.get("flat_number") or sched.get("flat"),
        "floor": sched.get("floor"),
        "door": sched.get("door_number") or sched.get("door"),
        "extent_raw": ext.get("raw"),
        "extent_sqft": ext.get("sqft"),
        "boundaries": sched.get("boundaries") or sched.get("four_boundaries"),
    }


def _compact_tier_row(row: Dict[str, Any]) -> Dict[str, Any]:
    rp = row.get("registration_particulars") or {}
    dates = (rp.get("dates") or {}) if isinstance(rp, dict) else {}
    schedules = row.get("schedules") or []
    return {
        "document_id": row.get("document_id") or rp.get("document_id"),
        "nature_category": row.get("nature_category"),
        "nature_of_deed": rp.get("nature_of_deed") if isinstance(rp, dict) else None,
        "disposition": row.get("disposition"),
        "tier": row.get("tier"),
        "tier_label": row.get("tier_label"),
        "entry_plot": row.get("entry_plot"),
        "registration_date": dates.get("registration_date"),
        "sro_name": rp.get("sro_name") if isinstance(rp, dict) else None,
        "executants": _party_names(row.get("parties"), "executants"),
        "claimants": _party_names(row.get("parties"), "claimants"),
        "schedules": [_compact_schedule(s) for s in schedules if isinstance(s, dict)][:3],
        "is_in_pr_lineage": row.get("is_in_pr_lineage"),
        "risk_level": row.get("risk_level"),
        "risk_reasons": list(row.get("risk_reasons") or [])[:6],
    }


def _compact_encumbrance(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_id": e.get("mortgage_document_id") or e.get("document_id"),
        "registration_date": e.get("registration_date"),
        "nature": e.get("nature") or e.get("encumbrance_type"),
        "mortgagor": e.get("mortgagor"),
        "lender": e.get("lender"),
        "status": e.get("status"),
        "matching_discharge_deed": e.get("matching_discharge_deed"),
        "discharge_verification": e.get("discharge_verification"),
        "mandatory_requisitions": list(e.get("mandatory_requisitions") or [])[:4],
    }


def _compact_handoff(c: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "candidate_id": c.get("candidate_id"),
        "reason_code": c.get("reason_code"),
        "document_id": c.get("document_id"),
        "summary_facts": c.get("summary_facts") or {},
    }


def _compact_tree_node(n: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_id": n.get("document_id"),
        "role": n.get("role"),
        "chain_position": n.get("chain_position"),
        "nature_category": n.get("nature_category") or n.get("nature"),
        "registration_date": n.get("registration_date_raw") or n.get("date_iso"),
        "executants": list(n.get("executants") or [])[:8],
        "claimants": list(n.get("claimants") or [])[:8],
        "plot": n.get("plot"),
        "survey_number": n.get("survey_number"),
        "extent_sqft": n.get("extent_sqft"),
        "evidence_status": n.get("evidence_status"),
    }


def _find_scrutiny_paths(run_dir: Path) -> Tuple[Path, Optional[Path], Path]:
    """Return (report_json, report_html, final_output_dir)."""
    final = run_dir / "FINAL_OUTPUT"
    candidates = [
        final / "Scrutiny_Report.json",
        run_dir / "06_title_scrutiny_report.json",
    ]
    report_json = next((p for p in candidates if p.is_file()), None)
    if report_json is None:
        raise FileNotFoundError(f"No Scrutiny_Report.json / 06_title_scrutiny_report.json under {run_dir}")
    html_candidates = [
        final / "Scrutiny_Report.html",
        run_dir / "06_title_scrutiny_dossier.html",
    ]
    report_html = next((p for p in html_candidates if p.is_file()), None)
    final.mkdir(parents=True, exist_ok=True)
    return report_json, report_html, final


def _load_title_tree(run_dir: Path, final: Path) -> Optional[Dict[str, Any]]:
    for p in (final / "Title_Tree.json", run_dir / "07_title_tree.json"):
        if p.is_file():
            data = _load_json(p)
            return data if isinstance(data, dict) else None
    return None


def _elimination_summary(
    identity_trace: List[Dict[str, Any]],
    tier2: List[Dict[str, Any]],
) -> Dict[str, Any]:
    disp_counts: Counter = Counter()
    examples: Dict[str, List[Dict[str, Any]]] = {}
    for row in identity_trace:
        if not isinstance(row, dict):
            continue
        disp = str(row.get("disposition") or "UNKNOWN")
        disp_counts[disp] += 1
        bucket = examples.setdefault(disp, [])
        if len(bucket) < _MAX_ELIM_EXAMPLES_PER_BUCKET:
            bucket.append({
                "document_id": row.get("document_id"),
                "nature_category": row.get("nature_category"),
                "survey_relation": row.get("survey_relation"),
                "disposition": disp,
            })
    tier2_examples = []
    for row in tier2:
        if not isinstance(row, dict):
            continue
        if len(tier2_examples) >= _MAX_TIER2_EXAMPLES:
            break
        tier2_examples.append({
            "document_id": row.get("document_id"),
            "disposition": row.get("disposition"),
            "nature_category": row.get("nature_category"),
            "entry_plot": row.get("entry_plot"),
            "tier_label": row.get("tier_label"),
        })
    return {
        "identity_disposition_counts": dict(disp_counts),
        "examples_by_disposition": examples,
        "tier2_sample": tier2_examples,
        "note": (
            "Python disposition labels are hints. Prefer target flat/plot/UDS + chain "
            "over shared village/survey alone."
        ),
    }


def _docs_python_marked_related(
    tier1: List[Dict[str, Any]],
    identity_trace: List[Dict[str, Any]],
    chain_ids: Iterable[str],
) -> List[Dict[str, str]]:
    seen: Set[str] = set()
    out: List[Dict[str, str]] = []

    def _add(doc_id: Any, hint: str) -> None:
        did = str(doc_id or "").strip()
        if not did or did in seen:
            return
        seen.add(did)
        out.append({"document_id": did, "python_hint": hint})

    for cid in chain_ids:
        _add(cid, "TITLE_CHAIN")
    for row in tier1:
        if isinstance(row, dict):
            _add(row.get("document_id"), str(row.get("disposition") or "TIER1"))
    for row in identity_trace:
        if not isinstance(row, dict):
            continue
        disp = str(row.get("disposition") or "")
        if disp in _RELATED_DISPOSITIONS:
            _add(row.get("document_id"), disp)
    return out


def build_llm_review_input(run_dir: Path) -> Dict[str, Any]:
    """Build the ``llm_review_input_v1`` object (does not write files)."""
    run_dir = Path(run_dir).resolve()
    report_json_path, _, final = _find_scrutiny_paths(run_dir)
    report = _load_json(report_json_path)
    if not isinstance(report, dict):
        raise ValueError("Scrutiny report JSON root must be an object")

    audit = report.get("title_scrutiny_audit") or {}
    if not isinstance(audit, dict):
        audit = {}
    tier1 = [r for r in (report.get("tier1_target_property_ledger") or []) if isinstance(r, dict)]
    tier2 = [r for r in (report.get("tier2_layout_neighbor_context") or []) if isinstance(r, dict)]
    identity_trace = [r for r in (report.get("identity_trace") or []) if isinstance(r, dict)]

    tree = _load_title_tree(run_dir, final) or {}
    chain_ids = [str(x) for x in (tree.get("chain") or []) if x]
    if not chain_ids:
        # Fall back to continuity steps
        steps = audit.get("chain_continuity_steps") or []
        for st in steps:
            if not isinstance(st, dict):
                continue
            for k in ("predecessor", "successor"):
                v = st.get(k)
                if v and str(v) not in chain_ids:
                    chain_ids.append(str(v))
        target_doc = (audit.get("target_property") or {}).get("document_id")
        if target_doc and str(target_doc) not in chain_ids:
            chain_ids.append(str(target_doc))

    nodes = [n for n in (tree.get("nodes") or []) if isinstance(n, dict)]
    chain_nodes = []
    node_by_id = {str(n.get("document_id")): n for n in nodes if n.get("document_id")}
    for cid in chain_ids:
        if cid in node_by_id:
            chain_nodes.append(_compact_tree_node(node_by_id[cid]))
        else:
            chain_nodes.append({"document_id": cid, "role": "CHAIN", "note": "present in chain list only"})

    handoff = [
        _compact_handoff(c)
        for c in (audit.get("llm_handoff_candidates") or [])
        if isinstance(c, dict)
    ][:_MAX_HANDOFF]

    coverage = audit.get("coverage_assessment") or {}
    python_findings = {
        "overall_title_risk": audit.get("overall_title_risk"),
        "legal_opinion_summary": audit.get("legal_opinion_summary"),
        "opinion_qualifications": audit.get("opinion_qualifications"),
        "requisitions": audit.get("requisitions"),
        "chain_continuity_status": audit.get("chain_continuity_status"),
        "coverage_assessment": {
            "status": coverage.get("status") or coverage.get("audit_status"),
            "blocker_count": len(coverage.get("blockers") or coverage.get("critical_blockers") or []),
            "blockers_sample": list(coverage.get("blockers") or coverage.get("critical_blockers") or [])[:8],
        },
        "hint": "Treat these as Python hints that may over-include unrelated layout/neighbor records.",
    }

    target = audit.get("target_property") or {}
    docs_related = _docs_python_marked_related(tier1, identity_trace, chain_ids)

    # Index of known document ids for the validator / LLM grounding.
    known_ids: Set[str] = {d["document_id"] for d in docs_related if d.get("document_id")}
    for row in tier1:
        if row.get("document_id"):
            known_ids.add(str(row["document_id"]))
    for c in handoff:
        if c.get("document_id"):
            known_ids.add(str(c["document_id"]))
    for e in (audit.get("active_encumbrances") or []):
        if isinstance(e, dict) and (e.get("mortgage_document_id") or e.get("document_id")):
            known_ids.add(str(e.get("mortgage_document_id") or e.get("document_id")))

    return {
        "pack_version": PACK_VERSION,
        "prompt_version": PROMPT_VERSION,
        "schema_version_expected": SCHEMA_VERSION,
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "target": {
            "document_id": target.get("document_id"),
            "sro_name": target.get("sro_name"),
            "district": target.get("district"),
            "taluk": target.get("taluk"),
            "property_class": target.get("property_class"),
            "canonical_plot": target.get("canonical_plot"),
            "survey_number": target.get("survey_number"),
            "extent_sqft": target.get("extent_sqft"),
            "extent_kind": target.get("extent_kind"),
            "unit_identity": target.get("unit_identity"),
            "identity_fingerprint": target.get("identity_fingerprint"),
        },
        "title_chain": chain_nodes,
        "tier1_records": [_compact_tier_row(r) for r in tier1],
        "encumbrances": {
            "active": [_compact_encumbrance(e) for e in (audit.get("active_encumbrances") or []) if isinstance(e, dict)],
            "discharged": [
                _compact_encumbrance(e)
                for e in (audit.get("discharged_encumbrances") or [])
                if isinstance(e, dict)
            ][:20],
            "parent_parcel": [
                _compact_encumbrance(e)
                for e in (audit.get("parent_parcel_encumbrances") or [])
                if isinstance(e, dict)
            ][:20],
        },
        "python_findings": python_findings,
        "handoff_candidates": handoff,
        "elimination_summary": _elimination_summary(identity_trace, tier2),
        "docs_python_marked_related": docs_related,
        "known_document_ids": sorted(known_ids),
        "python_report_excerpt": {
            "overall_title_risk": audit.get("overall_title_risk"),
            "legal_opinion_summary": audit.get("legal_opinion_summary"),
            "requisition_count": len(audit.get("requisitions") or []),
            "tier1_count": len(tier1),
            "tier2_count": len(tier2),
            "identity_trace_count": len(identity_trace),
            "handoff_candidate_count": len(audit.get("llm_handoff_candidates") or []),
            "handoff_included": len(handoff),
        },
    }


def build_llm_review_pack(run_dir: Path) -> Path:
    """Write ``FINAL_OUTPUT/LLM_Review_Pack/`` and return that directory."""
    run_dir = Path(run_dir).resolve()
    report_json_path, report_html, final = _find_scrutiny_paths(run_dir)
    pack_dir = final / PACK_DIR_NAME
    if pack_dir.exists():
        shutil.rmtree(pack_dir)
    pack_dir.mkdir(parents=True)

    if not _PROMPT_PATH.is_file():
        raise FileNotFoundError(_PROMPT_PATH)
    if not _SCHEMA_PATH.is_file():
        raise FileNotFoundError(_SCHEMA_PATH)

    system_prompt = _PROMPT_PATH.read_text(encoding="utf-8")
    schema = _load_json(_SCHEMA_PATH)
    review_input = build_llm_review_input(run_dir)

    (pack_dir / "00_SYSTEM_PROMPT.md").write_text(system_prompt, encoding="utf-8")
    _write_json(pack_dir / "01_INPUT.json", review_input)
    _write_json(pack_dir / "02_OUTPUT_SCHEMA.json", schema)

    if report_html and report_html.is_file():
        shutil.copy2(report_html, pack_dir / "03_PYTHON_REPORT.html")
    else:
        (pack_dir / "03_PYTHON_REPORT.html").write_text(
            "<html><body><p>Python HTML report not found in this run.</p></body></html>\n",
            encoding="utf-8",
        )

    # Keep a pointer copy of the source JSON path (not the 7MB file).
    _write_json(pack_dir / "04_SOURCE_POINTERS.json", {
        "scrutiny_report_json": str(report_json_path),
        "scrutiny_report_html": str(report_html) if report_html else None,
        "final_output": str(final),
        "pack_version": PACK_VERSION,
        "prompt_version": PROMPT_VERSION,
    })

    readme = f"""LLM Review Pack ({PACK_VERSION})
================================

This pack is for a side-by-side experiment. The original Python Scrutiny_Report is untouched.

Files
-----
00_SYSTEM_PROMPT.md   — paste as the system / developer prompt
01_INPUT.json         — paste as the user message (or wrap in <evidence>)
02_OUTPUT_SCHEMA.json — required JSON shape from the model
03_PYTHON_REPORT.html — Python customer report for comparison
04_SOURCE_POINTERS.json — paths to the frozen run artefacts

How to use (manual)
-------------------
1. Open your LLM chat (Claude / ChatGPT).
2. Paste 00_SYSTEM_PROMPT.md as the system prompt.
3. Paste the contents of 01_INPUT.json as the user message.
4. Ask the model to return ONLY JSON matching 02_OUTPUT_SCHEMA.json.
5. Save the model JSON as FINAL_OUTPUT/LLM_Reasoned_Report.json in the run folder
   (or pass it to: python scripts/llm_reasoned_report.py --run_dir <run> --from-json <file>).

How to use (API)
----------------
Set AI_LEGAL_LLM_API_KEY (and optionally AI_LEGAL_LLM_PROVIDER / AI_LEGAL_LLM_MODEL),
then run:
  python scripts/llm_reasoned_report.py --run_dir <run> --call-llm

Outputs (written beside this pack, not inside it)
-------------------------------------------------
FINAL_OUTPUT/LLM_Reasoned_Report.json
FINAL_OUTPUT/LLM_Reasoned_Report.html
"""
    (pack_dir / "README.txt").write_text(readme, encoding="utf-8")
    return pack_dir
