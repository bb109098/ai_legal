"""Approved FETCH_MISSING_DEED runner (never called by the LLM itself).

Dry-run by default. Live fetch requires ``--execute`` and explicit approval
record. Re-packs the advocate opinion pack after a successful fetch when asked.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional


def validate_fetch_command(cmd: Dict[str, Any]) -> List[str]:
    errs: List[str] = []
    if cmd.get("schema_version") != "llm_missing_deed_fetch_command_v1":
        errs.append("schema_version")
    if cmd.get("command") != "FETCH_MISSING_DEED":
        errs.append("command")
    if cmd.get("approval") != "human_required":
        errs.append("approval must remain human_required")
    if not cmd.get("document_id") or not cmd.get("document_number") or not cmd.get("registration_year"):
        errs.append("document identity incomplete")
    return errs


def write_fetch_commands_file(run_dir: Path, commands: List[Dict[str, Any]]) -> Path:
    final = Path(run_dir) / "FINAL_OUTPUT"
    final.mkdir(parents=True, exist_ok=True)
    path = final / "pending_fetch_commands.json"
    payload = {
        "schema_version": "pending_fetch_commands_v1",
        "run_dir": str(Path(run_dir).resolve()),
        "commands": commands,
        "note": "Human approval required. LLM must not call the portal.",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def dry_run_fetch_command(cmd: Dict[str, Any]) -> Dict[str, Any]:
    errs = validate_fetch_command(cmd)
    return {
        "ok": not errs,
        "errors": errs,
        "would_fetch": {
            "document_id": cmd.get("document_id"),
            "document_number": cmd.get("document_number"),
            "registration_year": cmd.get("registration_year"),
            "sro_name_hint": cmd.get("sro_name_hint"),
            "sro_id_hint": cmd.get("sro_id_hint"),
            "book_hint": cmd.get("book_hint") or "1",
            "idempotency_key": cmd.get("idempotency_key"),
        },
        "executed": False,
        "message": "Dry-run only. Pass execute=True after human approval to call Engine A getDocument.",
    }


def execute_fetch_command(
    cmd: Dict[str, Any],
    *,
    run_dir: Path,
    approved: bool = False,
    execute: bool = False,
) -> Dict[str, Any]:
    """Execute one FETCH_MISSING_DEED after human approval.

    When execute is False, returns dry-run. When True, requires approved=True
    and calls EngineACore.fetch_portal_document (portal hit — intentional).
    """
    preview = dry_run_fetch_command(cmd)
    if not preview["ok"]:
        return preview
    if not execute:
        return preview
    if not approved:
        return {**preview, "ok": False, "errors": ["approved=False — refusing portal call"]}

    # Live path — only when explicitly requested by operator tooling.
    import sys
    repo = Path(__file__).resolve().parents[2]
    eng_a = str(repo / "engines" / "engine_a")
    eng = str(repo / "engines")
    for p in (eng_a, eng, str(repo)):
        if p not in sys.path:
            sys.path.insert(0, p)
    from engine_a_core import EngineACore  # type: ignore

    doc_no = str(cmd.get("document_number"))
    year = str(cmd.get("registration_year"))
    sro_name = cmd.get("sro_name_hint") or ""
    sro_id = cmd.get("sro_id_hint") or ""
    result = EngineACore.fetch_portal_document(
        document_number=doc_no,
        year=year,
        sro_name=sro_name,
        sro_id=sro_id or None,
    )
    out = {
        "ok": bool(result and result.get("success")),
        "executed": True,
        "approved": True,
        "document_id": cmd.get("document_id"),
        "idempotency_key": cmd.get("idempotency_key"),
        "result_keys": sorted(result.keys()) if isinstance(result, dict) else [],
        "run_dir": str(Path(run_dir).resolve()),
        "repack": None,
    }
    # Persist raw result pointer for audit (never secrets)
    final = Path(run_dir) / "FINAL_OUTPUT"
    final.mkdir(parents=True, exist_ok=True)
    stamp = str(cmd.get("document_id") or "doc").replace("/", "_")
    (final / f"fetch_result_{stamp}.json").write_text(
        json.dumps({"command": cmd, "ok": out["ok"], "summary": {k: result.get(k) for k in ("success", "error", "pdf_path", "document_id") if isinstance(result, dict)}},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if out["ok"]:
        out["repack"] = repack_advocate_opinion_after_fetch(Path(run_dir))
    return out


def repack_advocate_opinion_after_fetch(run_dir: Path) -> Dict[str, Any]:
    """Rebuild Advocate Opinion Pack after an approved deed fetch (no LLM call)."""
    from engines.engine_d.build_advocate_opinion_pack import build_advocate_opinion_pack

    pack_dir = build_advocate_opinion_pack(Path(run_dir))
    return {"ok": True, "pack_dir": str(pack_dir)}
