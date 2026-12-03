"""Package the base-tier title scrutiny deliverable into ``<run_dir>/FINAL_OUTPUT/``.

Offline only: reads artefacts that already exist in the run folder and copies / indexes them.
Never talks to the portal.

The base-tier bundle is exactly these files (``REQUIRED_FILES``):

    Title_Tree.json / Title_Tree.html      written by Engine C (WP-5)
    Scrutiny_Report.json / .html           copies of 06_title_scrutiny_report.json / _dossier.html
    ec_elimination_log.json                the append-only EC elimination audit log
    Final_EC_Ledger.json                   Engine B final ledger  (ec_final_output)
    EC_Coverage_Reconciliation.json        Engine B reconciliation (ec_final_output)

``Bundle_Manifest.json`` lists every file with its size and SHA-256, the verdict, and an explicit
``complete`` flag with the list of anything missing. A bundle is never silently partial.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from typing import Any, Callable, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
_ENGINE_B = os.path.join(_ENGINES, "engine_b")
for _p in (_HERE, _ENGINE_B, _ENGINES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FINAL_DIRNAME = "FINAL_OUTPUT"

SCRUTINY_REPORT_JSON = "Scrutiny_Report.json"
SCRUTINY_REPORT_HTML = "Scrutiny_Report.html"
ELIMINATION_LOG_NAME = "ec_elimination_log.json"
TITLE_TREE_JSON = "Title_Tree.json"
TITLE_TREE_HTML = "Title_Tree.html"
LEDGER_NAME = "Final_EC_Ledger.json"
RECON_NAME = "EC_Coverage_Reconciliation.json"
REVENUE_LOG_RUN_NAME = "revenue_verification_log.json"
REVENUE_FINAL_NAME = "Revenue_Verification.json"
MANIFEST_NAME = "Bundle_Manifest.json"
README_MARKER = "Title scrutiny bundle"

REQUIRED_FILES = (
    TITLE_TREE_JSON,
    TITLE_TREE_HTML,
    SCRUTINY_REPORT_JSON,
    SCRUTINY_REPORT_HTML,
    ELIMINATION_LOG_NAME,
    LEDGER_NAME,
    RECON_NAME,
)

_RUN_REPORT_JSON = "06_title_scrutiny_report.json"
_RUN_REPORT_HTML = "06_title_scrutiny_dossier.html"
_RUN_LEDGER_CANDIDATES = (
    "04_unified_master_property_ledger_1975_2026.json",
    os.path.join("ec_engine_full_trace", "unified_master_property_ledger_1975_2026.json"),
)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _ledger_count(ledger: Optional[Dict[str, Any]]) -> Optional[int]:
    if not ledger:
        return None
    txs = ledger.get("transactions")
    return len(txs) if isinstance(txs, list) else None


def _copy(src: str, dst: str) -> bool:
    if not os.path.isfile(src) or os.path.getsize(src) == 0:
        return False
    shutil.copyfile(src, dst)
    return True


def publish_scrutiny_bundle(
    run_dir: str,
    log_callback: Optional[Callable[[str], None]] = None,
    *,
    refresh_ec_files: bool = False,
) -> Dict[str, Any]:
    """Assemble ``FINAL_OUTPUT/`` for the base tier and write ``Bundle_Manifest.json``.

    ``refresh_ec_files`` forces Engine B's ``write_final_output`` (offline recompile of the final
    ledger and reconciliation). By default it only runs when either EC file is missing, so a good
    earlier ledger is never silently overwritten.
    """
    log = log_callback or print
    run_dir = os.path.abspath(run_dir)
    out_dir = os.path.join(run_dir, FINAL_DIRNAME)
    os.makedirs(out_dir, exist_ok=True)
    problems: List[str] = []

    need_ec = refresh_ec_files or not all(
        os.path.isfile(os.path.join(out_dir, n)) and os.path.getsize(os.path.join(out_dir, n)) > 0
        for n in (LEDGER_NAME, RECON_NAME))
    if need_ec:
        try:
            from ec_final_output import write_final_output
            # Hand Engine B the very ledger Engine C scrutinised: no re-extraction, so the
            # bundle's ledger cannot differ from the one the report was built on.
            analysed = next((d for d in (_load_json(os.path.join(run_dir, rel)) for rel in _RUN_LEDGER_CANDIDATES) if d), None)
            write_final_output(run_dir, ledger=analysed, log_callback=log)
        except Exception as e:  # noqa: BLE001
            problems.append(f"EC final output could not be written ({type(e).__name__}: {e})")
            log(f"  [!] {problems[-1]}")

    copies = (
        (_RUN_REPORT_JSON, SCRUTINY_REPORT_JSON),
        (_RUN_REPORT_HTML, SCRUTINY_REPORT_HTML),
        (ELIMINATION_LOG_NAME, ELIMINATION_LOG_NAME),
    )
    for src_name, dst_name in copies:
        if not _copy(os.path.join(run_dir, src_name), os.path.join(out_dir, dst_name)):
            problems.append(f"{src_name} is missing or empty in the run folder")

    # Optional Engine R revenue verification audit log (copied when present)
    revenue_copied = _copy(
        os.path.join(run_dir, REVENUE_LOG_RUN_NAME),
        os.path.join(out_dir, REVENUE_FINAL_NAME),
    )

    missing = [n for n in REQUIRED_FILES
               if not (os.path.isfile(os.path.join(out_dir, n)) and os.path.getsize(os.path.join(out_dir, n)) > 0)]

    report = _load_json(os.path.join(out_dir, SCRUTINY_REPORT_JSON)) or {}
    audit = report.get("title_scrutiny_audit") or {}
    tree = _load_json(os.path.join(out_dir, TITLE_TREE_JSON)) or {}
    tree_ver = (tree.get("verification") or {})
    if SCRUTINY_REPORT_JSON not in missing and not audit:
        problems.append("Scrutiny_Report.json has no title_scrutiny_audit block")
    if TITLE_TREE_JSON not in missing and not tree_ver:
        problems.append("Title_Tree.json carries no verification block")

    final_count = _ledger_count(_load_json(os.path.join(out_dir, LEDGER_NAME)))
    scrutiny_count = None
    for rel in _RUN_LEDGER_CANDIDATES:
        scrutiny_count = _ledger_count(_load_json(os.path.join(run_dir, rel)))
        if scrutiny_count is not None:
            break
    ledger_consistency = {
        "final_ledger_entries": final_count,
        "scrutiny_ledger_entries": scrutiny_count,
        "match": (final_count == scrutiny_count) if (final_count is not None and scrutiny_count is not None) else None,
    }
    if ledger_consistency["match"] is False:
        problems.append(
            f"Final_EC_Ledger.json has {final_count} entries but the ledger scrutinised has {scrutiny_count}; "
            "regenerate FINAL_OUTPUT with refresh_ec_files before relying on the bundle")

    files = []
    for name in REQUIRED_FILES:
        path = os.path.join(out_dir, name)
        if name in missing:
            files.append({"file": name, "present": False})
        else:
            files.append({"file": name, "present": True, "bytes": os.path.getsize(path), "sha256": _sha256(path)})

    report_cov = (audit.get("coverage_assessment") or {}).get("coverage_verdict")
    recon_cov = (_load_json(os.path.join(out_dir, RECON_NAME)) or {}).get("coverage")
    coverage_agreement = {
        "scrutiny_report": report_cov,
        "reconciliation": recon_cov,
        "agree": ((report_cov in ("COMPLETE", "COMPLETE_WITHIN_POLICY")) == (recon_cov == "COMPLETE"))
        if (report_cov and recon_cov) else None,
    }
    if coverage_agreement["agree"] is False:
        problems.append(
            f"The scrutiny report says EC coverage is {report_cov} but EC_Coverage_Reconciliation.json says {recon_cov}; "
            "the two documents disagree and must be reconciled before the bundle is relied on")

    optional_files = []
    if revenue_copied:
        rev_path = os.path.join(out_dir, REVENUE_FINAL_NAME)
        optional_files.append({
            "file": REVENUE_FINAL_NAME,
            "present": True,
            "bytes": os.path.getsize(rev_path),
            "sha256": _sha256(rev_path),
        })

    rev_audit = audit.get("revenue_verification") if isinstance(audit.get("revenue_verification"), dict) else None
    revenue_summary = (
        {
            "overall_identity_gate": rev_audit.get("overall_identity_gate"),
            "customer_display_allowed": rev_audit.get("customer_display_allowed"),
            "records_evaluated_count": rev_audit.get("records_evaluated_count"),
            "records_confirmed_count": rev_audit.get("records_confirmed_count"),
            "recommended_risk_floor": rev_audit.get("recommended_risk_floor"),
            "verdict_escalation": rev_audit.get("verdict_escalation"),
        }
        if rev_audit else None
    )

    gate = audit.get("title_tree_gate") or {}
    manifest = {
        "bundle_tier": "BASE_199",
        "run_label": os.path.basename(run_dir),
        "complete": not missing and not problems,
        "missing_files": missing,
        "problems": problems,
        "overall_title_risk": audit.get("overall_title_risk"),
        "chain_continuity_status": audit.get("chain_continuity_status"),
        "ec_coverage_verdict": (audit.get("coverage_assessment") or {}).get("coverage_verdict"),
        "title_tree_verification_passed": tree_ver.get("passed"),
        "title_tree_gate": gate or None,
        "records_displayed_without_chain_basis":
            (audit.get("elimination_audit") or {}).get("records_displayed_without_chain_basis"),
        "ledger_consistency": ledger_consistency,
        "ec_coverage_agreement": coverage_agreement,
        "revenue_verification": revenue_summary,
        "files": files,
        "optional_files": optional_files,
    }
    manifest_path = os.path.join(out_dir, MANIFEST_NAME)
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(manifest, fp, indent=2, ensure_ascii=False)
        fp.write("\n")

    _append_readme(out_dir, manifest)
    status = "COMPLETE" if manifest["complete"] else "INCOMPLETE"
    log(f"  [{'✓' if manifest['complete'] else '!'}] Title scrutiny bundle {status} -> {out_dir}")
    for m in missing:
        log(f"      missing: {m}")
    for p in problems:
        log(f"      problem: {p}")
    return {"success": manifest["complete"], "output_dir": out_dir, "manifest": manifest, "manifest_path": manifest_path}


def _append_readme(out_dir: str, manifest: Dict[str, Any]) -> None:
    path = os.path.join(out_dir, "README.txt")
    existing = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fp:
            existing = fp.read()
    idx = existing.find(README_MARKER)
    if idx != -1:
        existing = existing[:idx].rstrip() + "\n"
    lines = [
        "",
        README_MARKER,
        "-" * len(README_MARKER),
        f"Bundle: {'COMPLETE' if manifest['complete'] else 'INCOMPLETE'}   Title risk: {manifest.get('overall_title_risk')}",
        "Scrutiny_Report.html / .json   CUSTOMER-FACING Preliminary Title Scrutiny Report (deliverable for client).",
        "Title_Tree.html / .json        INTERNAL technical audit trail & self-verified ownership graph (advocate / QA review only).",
        "ec_elimination_log.json        why each EC record was kept, parked or eliminated.",
        "Final_EC_Ledger.json           every unique EC transaction used.",
        "EC_Coverage_Reconciliation.json  EC search coverage, window by window.",
        "Bundle_Manifest.json           file sizes, SHA-256 and the completeness check of this bundle.",
        "",
    ]
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(existing + "\n".join(lines))
