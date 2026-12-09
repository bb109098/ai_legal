"""Validate advocate_opinion_v1 JSON (customer fields + optional fetch commands)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_FORBIDDEN_CLEAR = {"CLEAR"}
_BOTTOM = {
    "PROCEED_WITH_CONDITIONS",
    "PROVISIONAL_INCOMPLETE_SEARCH",
    "NOT_SAFE_YET",
    "HIGH_RISK_DEFECT",
}
_ENGINE_NOISE = re.compile(
    r"\b(TIER\s*[12]|DISPOSITION|WARD_BLOCK|PORTAL_DAILY_LIMIT|EC_SERIAL|"
    r"documents_removed|disagreements_with_python)\b",
    re.I,
)


def _as_obj(data: Any) -> Dict[str, Any]:
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("advocate opinion must be a JSON object")
    return data


def _validate_fetch_cmd(cmd: Dict[str, Any], errors: List[str], idx: int) -> None:
    if cmd.get("schema_version") != "llm_missing_deed_fetch_command_v1":
        errors.append(f"fetch_commands[{idx}].schema_version invalid")
    if cmd.get("command") != "FETCH_MISSING_DEED":
        errors.append(f"fetch_commands[{idx}].command must be FETCH_MISSING_DEED")
    if cmd.get("approval") != "human_required":
        errors.append(f"fetch_commands[{idx}].approval must be human_required")
    if not cmd.get("document_id") or not cmd.get("document_number") or not cmd.get("registration_year"):
        errors.append(f"fetch_commands[{idx}] missing document identity fields")
    if cmd.get("priority") not in ("required", "helpful"):
        errors.append(f"fetch_commands[{idx}].priority invalid")


def validate_advocate_opinion(
    data: Any,
    *,
    pack_input: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    errors: List[str] = []
    try:
        obj = _as_obj(data)
    except Exception as e:
        return {}, [f"parse_error: {e}"]

    if obj.get("schema_version") != "advocate_opinion_v1":
        errors.append("schema_version must be advocate_opinion_v1")
    if obj.get("prompt_version") != "advocate-opinion-v1":
        errors.append("prompt_version must be advocate-opinion-v1")
    if obj.get("bottom_line") not in _BOTTOM:
        errors.append(f"bottom_line invalid: {obj.get('bottom_line')}")
    if str(obj.get("bottom_line") or "").upper() in _FORBIDDEN_CLEAR:
        errors.append("CLEAR bottom_line is not allowed")

    for key in ("opinion_heading", "property_description", "opinion_narrative", "encumbrances_narrative"):
        if not str(obj.get(key) or "").strip():
            errors.append(f"{key} required")

    chain = obj.get("chain_narrative")
    if not isinstance(chain, list) or not chain:
        errors.append("chain_narrative must be a non-empty array")

    for field in ("opinion_narrative", "property_description", "encumbrances_narrative"):
        if _ENGINE_NOISE.search(str(obj.get(field) or "")):
            errors.append(f"{field} contains engine/process tokens")

    for i, g in enumerate(obj.get("gaps_and_cautions") or []):
        if _ENGINE_NOISE.search(str(g)):
            errors.append(f"gaps_and_cautions[{i}] contains engine/process tokens")
    for i, r in enumerate(obj.get("requisitions") or []):
        if _ENGINE_NOISE.search(str(r)):
            errors.append(f"requisitions[{i}] contains engine/process tokens")

    known: Set[str] = set()
    if pack_input:
        known = set(str(x) for x in (pack_input.get("known_document_ids") or []) if x)
    if known:
        for i, step in enumerate(chain or []):
            if isinstance(step, dict):
                did = str(step.get("document_id") or "")
                if did and did not in known:
                    errors.append(f"chain_narrative[{i}].document_id unknown: {did}")

    cmds = obj.get("fetch_commands")
    if cmds is None:
        obj["fetch_commands"] = []
        cmds = obj["fetch_commands"]
    if not isinstance(cmds, list):
        errors.append("fetch_commands must be an array")
    else:
        for i, c in enumerate(cmds):
            if not isinstance(c, dict):
                errors.append(f"fetch_commands[{i}] must be an object")
            else:
                _validate_fetch_cmd(c, errors, i)

    if "internal_notes" not in obj:
        obj["internal_notes"] = []

    return obj, errors
