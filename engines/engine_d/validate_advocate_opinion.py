"""Validate advocate_opinion_v1 / v2 JSON (customer fields + optional fetch commands)."""
from __future__ import annotations

import json
import re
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
    r"documents_removed|disagreements_with_python|EC_LEDGER_RESOLVED|"
    r"python(?:[\s\-]?marked)?|python scrutiny|the pack\b|this pack\b|advocate pack|"
    r"portal budget|daily limit|unable to trace|not on disk|"
    r"not on the pack|automated coverage|run_dir|job id|engine [abcd]|"
    r"elimination funnel|llm handoff|handoff candidates|count[\s\-]?first|"
    r"delta ec|pass[\s\-]?1|webapp|internal_hints|property_shape|"
    r"disbursement|lending bank|fit for disbursement|credit sanction)\b"
    r"|pack facts|/run_|webapp_data|\bLLM\b|\bAI pipeline\b|\bsystem marked\b",
    re.I,
)
_UNABLE = re.compile(r"unable to trace|cannot trace|could not be traced|not on disk", re.I)
_TAMIL_SCRIPT = re.compile(r"[\u0B80-\u0BFF]")
_WORKSHOP = re.compile(r"\bunit[\s\-]?matched\b|\bmaterials list\b|\bpython[\s\-]?marked\b", re.I)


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


def _scan_noise(label: str, text: str, errors: List[str]) -> None:
    if _ENGINE_NOISE.search(text or ""):
        errors.append(f"{label} contains process/engine tokens")
    if _UNABLE.search(text or ""):
        errors.append(f"{label} uses forbidden 'unable to trace' style language")
    if _TAMIL_SCRIPT.search(text or ""):
        errors.append(f"{label} contains Tamil script; use English / transliteration for customer fields")
    if _WORKSHOP.search(text or ""):
        errors.append(f"{label} contains workshop phrasing (unit-matched / this brief / materials list)")


def _validate_v1(
    obj: Dict[str, Any],
    *,
    pack_input: Optional[Dict[str, Any]],
    errors: List[str],
) -> None:
    if obj.get("prompt_version") != "advocate-opinion-v1":
        errors.append("prompt_version must be advocate-opinion-v1")
    if obj.get("bottom_line") not in _BOTTOM:
        errors.append(f"bottom_line invalid: {obj.get('bottom_line')}")
    for key in ("opinion_heading", "property_description", "opinion_narrative", "encumbrances_narrative"):
        if not str(obj.get(key) or "").strip():
            errors.append(f"{key} required")
        _scan_noise(key, str(obj.get(key) or ""), errors)
    chain = obj.get("chain_narrative")
    if not isinstance(chain, list) or not chain:
        errors.append("chain_narrative must be a non-empty array")
    known: Set[str] = set()
    if pack_input:
        known = set(str(x) for x in (pack_input.get("known_document_ids") or []) if x)
    if known:
        for i, step in enumerate(chain or []):
            if isinstance(step, dict):
                did = str(step.get("document_id") or "")
                if did and did not in known:
                    errors.append(f"chain_narrative[{i}].document_id unknown: {did}")
                _scan_noise(f"chain_narrative[{i}]", str(step.get("prose") or ""), errors)


def _validate_v2(
    obj: Dict[str, Any],
    *,
    pack_input: Optional[Dict[str, Any]],
    errors: List[str],
) -> None:
    if obj.get("prompt_version") != "advocate-opinion-v2":
        errors.append("prompt_version must be advocate-opinion-v2")
    if obj.get("bottom_line") not in _BOTTOM:
        errors.append(f"bottom_line invalid: {obj.get('bottom_line')}")
    if str(obj.get("bottom_line") or "").upper() in _FORBIDDEN_CLEAR:
        errors.append("CLEAR bottom_line is not allowed")
    label = str(obj.get("bottom_line_label") or "").strip()
    if len(label) < 8:
        errors.append("bottom_line_label required (plain English)")
    _scan_noise("bottom_line_label", label, errors)
    if label.upper() == str(obj.get("bottom_line") or "").upper():
        errors.append("bottom_line_label must not be the raw enum code")

    sched = obj.get("property_schedule")
    if not isinstance(sched, dict):
        errors.append("property_schedule required")
    else:
        prose = str(sched.get("schedule_prose") or "")
        if len(prose) < 40:
            errors.append("property_schedule.schedule_prose too short")
        _scan_noise("property_schedule.schedule_prose", prose, errors)

    paras = obj.get("opinion_paragraphs")
    if not isinstance(paras, list) or len(paras) < 2:
        errors.append("opinion_paragraphs must have at least 2 paragraphs")
    else:
        for i, p in enumerate(paras):
            if len(str(p or "")) < 80:
                errors.append(f"opinion_paragraphs[{i}] too short")
            _scan_noise(f"opinion_paragraphs[{i}]", str(p or ""), errors)

    flow = obj.get("title_flow")
    if not isinstance(flow, dict) or not isinstance(flow.get("nodes"), list) or not flow.get("nodes"):
        errors.append("title_flow.nodes required")
    if not isinstance(flow, dict) or not isinstance(flow.get("edges"), list):
        errors.append("title_flow.edges required")
    if isinstance(flow, dict):
        for i, n in enumerate(flow.get("nodes") or []):
            if isinstance(n, dict):
                _scan_noise(f"title_flow.nodes[{i}].label", str(n.get("label") or ""), errors)
        for i, e in enumerate(flow.get("edges") or []):
            if isinstance(e, dict):
                _scan_noise(f"title_flow.edges[{i}].label", str(e.get("label") or ""), errors)

    chapters = obj.get("deed_chapters")
    if not isinstance(chapters, list) or not chapters:
        errors.append("deed_chapters required")
    known: Set[str] = set()
    chain_ids: List[str] = []
    dossiers_by_id: Dict[str, Dict[str, Any]] = {}
    if pack_input:
        known = set(str(x) for x in (pack_input.get("known_document_ids") or []) if x)
        chain_ids = [str(x) for x in (pack_input.get("title_chain_ids") or []) if x]
        for d in pack_input.get("deed_dossiers") or []:
            if isinstance(d, dict) and d.get("document_id"):
                dossiers_by_id[str(d["document_id"])] = d

    chapter_ids: Set[str] = set()
    for i, ch in enumerate(chapters or []):
        if not isinstance(ch, dict):
            errors.append(f"deed_chapters[{i}] must be object")
            continue
        did = str(ch.get("document_id") or "")
        chapter_ids.add(did)
        if known and did and did not in known:
            errors.append(f"deed_chapters[{i}].document_id unknown: {did}")
        narr = str(ch.get("narrative") or "")
        if len(narr) < 80:
            errors.append(f"deed_chapters[{i}].narrative too short (min 80)")
        _scan_noise(f"deed_chapters[{i}].narrative", narr, errors)
        _scan_noise(f"deed_chapters[{i}].heading", str(ch.get("heading") or ""), errors)

    for cid in chain_ids:
        if cid not in chapter_ids:
            errors.append(f"missing deed chapter for chain document {cid}")

    # EC_REGISTER / CITED_ONLY must have certified-copy caution or requisition
    need_cc = [
        did for did, d in dossiers_by_id.items()
        if d.get("source") in ("EC_REGISTER", "CITED_ONLY")
    ]
    caution_blob = " ".join(str(x) for x in (obj.get("cautions") or []))
    req_blob = " ".join(str(x) for x in (obj.get("requisitions") or []))
    for did in need_cc:
        blob = (caution_blob + " " + req_blob).lower()
        short = did.split("/")[0]
        if short not in blob and did.lower() not in blob:
            errors.append(f"certified-copy caution/requisition missing for {did}")
        # must not claim unknown/untraceable
        for i, c in enumerate(obj.get("cautions") or []):
            if short in str(c) and _UNABLE.search(str(c)):
                errors.append(f"cautions[{i}] must not say unable to trace for register-known deed")

    for key in ("subsequent_dealings_narrative", "encumbrances_narrative"):
        text = str(obj.get(key) or "")
        if len(text) < 20:
            errors.append(f"{key} too short")
        _scan_noise(key, text, errors)

    for i, g in enumerate(obj.get("cautions") or []):
        _scan_noise(f"cautions[{i}]", str(g), errors)
    for i, r in enumerate(obj.get("requisitions") or []):
        _scan_noise(f"requisitions[{i}]", str(r), errors)

    # Unit-matched EC charges must be mentioned in encumbrances or subsequent narrative
    unit_charges = []
    if pack_input:
        unit_charges = [
            str(c.get("document_id"))
            for c in (pack_input.get("unit_matched_charges") or [])
            if isinstance(c, dict) and c.get("document_id")
        ]
    enc_blob = (
        str(obj.get("encumbrances_narrative") or "")
        + " "
        + str(obj.get("subsequent_dealings_narrative") or "")
    ).lower()
    for did in unit_charges:
        short = did.split("/")[0]
        if short not in enc_blob and did.lower() not in enc_blob:
            errors.append(f"unit-matched charge {did} not narrated in encumbrances/subsequent dealings")
    if unit_charges and re.search(r"\bno encumbrance\b|\bno charge\b|\bno mortgage\b", enc_blob):
        errors.append("must not claim no encumbrance/charge when unit_matched_charges exist")

    # Incomplete EC from Engine C → provisional framing required
    if pack_input:
        hints = pack_input.get("internal_hints") or pack_input.get("python_hints") or {}
        risk = str(hints.get("overall_title_risk") or "")
        if "INCOMPLETE" in risk.upper():
            label = str(obj.get("bottom_line_label") or "") + " " + str(obj.get("bottom_line") or "")
            paras = " ".join(str(p) for p in (obj.get("opinion_paragraphs") or []))
            blob = (label + " " + paras).lower()
            if obj.get("bottom_line") not in (
                "PROVISIONAL_INCOMPLETE_SEARCH",
                "PROCEED_WITH_CONDITIONS",
                "NOT_SAFE_YET",
            ):
                errors.append("incomplete EC coverage requires provisional/conditional bottom_line")
            if not re.search(r"provisional|subject to|verify|certified copy|incomplete", blob):
                errors.append("incomplete EC: customer text must signal provisional / verify framing")

    # Ban "authority deed" when a dossier is labelled Power of Attorney
    has_poa = False
    if pack_input:
        for d in pack_input.get("deed_dossiers") or []:
            if isinstance(d, dict) and str(d.get("counsel_nature") or "") == "Power of Attorney":
                has_poa = True
                break
    if has_poa:
        cust = json.dumps({k: obj.get(k) for k in obj if k != "internal_notes"}, ensure_ascii=False)
        if re.search(r"authority deed", cust, re.I):
            errors.append("use Power of Attorney, not authority deed")
        if not re.search(r"Power of Attorney", cust):
            errors.append("Power of Attorney deed present in pack but not named in customer text")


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

    ver = obj.get("schema_version")
    if ver == "advocate_opinion_v2":
        _validate_v2(obj, pack_input=pack_input, errors=errors)
    elif ver == "advocate_opinion_v1":
        _validate_v1(obj, pack_input=pack_input, errors=errors)
    else:
        errors.append("schema_version must be advocate_opinion_v1 or advocate_opinion_v2")

    if str(obj.get("bottom_line") or "").upper() in _FORBIDDEN_CLEAR:
        errors.append("CLEAR bottom_line is not allowed")

    cmds = obj.get("fetch_commands")
    if cmds is None:
        obj["fetch_commands"] = []
        cmds = obj["fetch_commands"]
    if not isinstance(cmds, list):
        errors.append("fetch_commands must be an array")
    else:
        for i, c in enumerate(cmds):
            if isinstance(c, dict):
                _validate_fetch_cmd(c, errors, i)
            else:
                errors.append(f"fetch_commands[{i}] must be object")

    return obj, errors
