"""Validate LLM reasoned-report JSON against schema + pack grounding rules."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "llm_reasoned_report_v1.json"

_FORBIDDEN_CLEAR = {"CLEAR"}
_REQUIRED = {
    "schema_version",
    "prompt_version",
    "overall_title_risk",
    "executive_opinion",
    "title_chain",
    "related_documents_kept",
    "documents_removed_as_unrelated",
    "material_encumbrances",
    "observations",
    "requisitions",
    "disagreements_with_python",
    "cannot_determine",
    "citations_used",
}


def _as_obj(data: Any) -> Dict[str, Any]:
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("LLM report must be a JSON object")
    return data


def _collect_known_ids(pack_input: Optional[Dict[str, Any]]) -> Set[str]:
    if not pack_input:
        return set()
    known = set(str(x) for x in (pack_input.get("known_document_ids") or []) if x)
    for d in pack_input.get("docs_python_marked_related") or []:
        if isinstance(d, dict) and d.get("document_id"):
            known.add(str(d["document_id"]))
    for row in pack_input.get("tier1_records") or []:
        if isinstance(row, dict) and row.get("document_id"):
            known.add(str(row["document_id"]))
    for n in pack_input.get("title_chain") or []:
        if isinstance(n, dict) and n.get("document_id"):
            known.add(str(n["document_id"]))
    for section in ("active", "discharged", "parent_parcel"):
        for e in ((pack_input.get("encumbrances") or {}).get(section) or []):
            if isinstance(e, dict) and e.get("document_id"):
                known.add(str(e["document_id"]))
    for c in pack_input.get("handoff_candidates") or []:
        if isinstance(c, dict) and c.get("document_id"):
            known.add(str(c["document_id"]))
    return known


def validate_llm_reasoned_report(
    data: Any,
    *,
    pack_input: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Return (normalized_obj, errors). errors empty => acceptable."""
    errors: List[str] = []
    try:
        obj = _as_obj(data)
    except Exception as e:
        return {}, [f"parse_error: {e}"]

    missing = sorted(_REQUIRED - set(obj.keys()))
    if missing:
        errors.append(f"missing_keys: {', '.join(missing)}")

    if obj.get("schema_version") != "llm_reasoned_report_v1":
        errors.append("schema_version must be llm_reasoned_report_v1")
    if obj.get("prompt_version") != "reasoned-report-v1":
        errors.append("prompt_version must be reasoned-report-v1")

    opinion = str(obj.get("executive_opinion") or "").strip()
    if len(opinion) < 40:
        errors.append("executive_opinion too short")

    risk = str(obj.get("overall_title_risk") or "").strip().upper()
    if risk in _FORBIDDEN_CLEAR:
        errors.append("overall_title_risk CLEAR is not allowed; use CONDITIONAL_CLEAR or weaker")

    allowed_risk = {
        "CONDITIONAL_CLEAR",
        "HIGH_RISK_DEFECT",
        "INCOMPLETE_EC_COVERAGE",
        "INCONCLUSIVE",
        "INCONCLUSIVE_EC_MISSING",
    }
    if risk and risk not in allowed_risk:
        errors.append(f"overall_title_risk invalid: {risk}")

    chain = obj.get("title_chain")
    if not isinstance(chain, list) or not chain:
        errors.append("title_chain must be a non-empty array")
    elif risk == "CONDITIONAL_CLEAR" and len(chain) < 1:
        errors.append("CONDITIONAL_CLEAR requires a title_chain")

    known = _collect_known_ids(pack_input)
    if known:
        def _check_docs(items: Any, field: str, id_key: str = "document_id") -> None:
            if not isinstance(items, list):
                errors.append(f"{field} must be an array")
                return
            for i, it in enumerate(items):
                if not isinstance(it, dict):
                    errors.append(f"{field}[{i}] must be an object")
                    continue
                did = str(it.get(id_key) or "").strip()
                if did and did not in known:
                    errors.append(f"{field}[{i}].{id_key} unknown in pack: {did}")

        _check_docs(obj.get("title_chain"), "title_chain")
        _check_docs(obj.get("related_documents_kept"), "related_documents_kept")
        _check_docs(obj.get("documents_removed_as_unrelated"), "documents_removed_as_unrelated")
        _check_docs(obj.get("material_encumbrances"), "material_encumbrances")

        for i, cite in enumerate(obj.get("citations_used") or []):
            s = str(cite or "").strip()
            # citations may be prose; if they look like doc ids, ground them
            if "/" in s and len(s) < 20 and s not in known:
                # allow bare doc ids only when known
                if s.replace(" ", "").count("/") == 1 and s[0].isdigit():
                    errors.append(f"citations_used[{i}] unknown doc id: {s}")

    # Lightweight schema shape checks (avoid hard dependency on jsonschema).
    for key in (
        "related_documents_kept",
        "documents_removed_as_unrelated",
        "material_encumbrances",
        "observations",
        "requisitions",
        "disagreements_with_python",
        "cannot_determine",
        "citations_used",
        "title_chain",
    ):
        if key in obj and not isinstance(obj.get(key), list):
            errors.append(f"{key} must be an array")

    return obj, errors


def load_schema() -> Dict[str, Any]:
    return json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
