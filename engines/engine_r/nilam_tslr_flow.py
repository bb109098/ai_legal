"""Fetch the urban TSLR for one run: plan, download, read, check, and hand the file to the revenue cross-check.

Runs between the evidence fetch (Engines A and B) and the offline analysis (Engine C). The analysis stays
offline: this step only drops a checked PDF into ``<run>/revenue_records/``, which Engine C already reads.

A certificate is handed over only when its header matches what was asked for and also what the deed says
about the ward. Anything else stays in ``revenue_downloads/`` with the reason, and the report gets no revenue
section from it. Nothing here raises: every outcome is written to ``revenue_fetch.json`` (no owner names).
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Any, Callable, Dict, Optional

from engines.engine_r.nilam_tslr_http import NilamCaptchaRequiredError, NilamTslrClient, RequestsTransport

try:
    from nilam_tslr_parse import MISMATCH, VERIFIED, VERIFIED_WITHOUT_WARD_NAME, parse_nilam_tslr_pdf, verify_tslr_header
    from nilam_tslr_query import normalize_name
    from nilam_urban_inputs import NEEDS_CHOICE, READY, plan_urban_request, remember_ward_code
    from revenue_identity_resolver import resolve_revenue_identity
except ImportError:  # pragma: no cover - package import
    from engines.engine_r.nilam_tslr_parse import MISMATCH, VERIFIED, VERIFIED_WITHOUT_WARD_NAME, parse_nilam_tslr_pdf, verify_tslr_header
    from engines.engine_r.nilam_tslr_query import normalize_name
    from engines.engine_r.nilam_urban_inputs import NEEDS_CHOICE, READY, plan_urban_request, remember_ward_code
    from engines.engine_r.revenue_identity_resolver import resolve_revenue_identity

STATUS_FILE = "revenue_fetch.json"
CHOICES_ENV = "AI_LEGAL_NILAM_CHOICES"
DEED_EXTRACTION = "02_pdf_detailed_extraction.json"

FETCHED = "FETCHED"
SKIPPED_NOT_URBAN = "SKIPPED_NOT_URBAN"
NOT_FETCHED = "NOT_FETCHED"
REJECTED = "REJECTED"
ERROR = "ERROR"


def choices_from_env() -> Dict[str, str]:
    """User answers (``town_code``, ``ward_code``, ``subdivno``) passed by the caller as a small JSON object."""
    raw = (os.environ.get(CHOICES_ENV) or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}


def ward_matches_deed(header_ward: str, letters: str, village: str) -> bool:
    """The certificate's ward starts with the deed's ward letters and names the deed's village."""
    found = normalize_name(header_ward).split()
    if not found or not letters or not village:
        return False
    return found[0] == normalize_name(letters) and normalize_name(village) in " ".join(found[1:])


def _write(run_dir: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        with open(os.path.join(run_dir, STATUS_FILE), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return payload


def fetch_urban_tslr_for_run(run_dir: str, *, client: Optional[NilamTslrClient] = None,
                             choices: Optional[Dict[str, str]] = None,
                             log: Callable[[str], None] = print) -> Dict[str, Any]:
    try:
        return _fetch(run_dir, client=client, choices=choices if choices is not None else choices_from_env(), log=log)
    except NilamCaptchaRequiredError as err:
        return _write(run_dir, {"status": NOT_FETCHED, "reason": "captcha_required", "message": str(err)})
    except Exception as err:  # noqa: BLE001 - a revenue lookup must never stop the case
        return _write(run_dir, {"status": ERROR, "message": "%s: %s" % (type(err).__name__, err)})


def _fetch(run_dir: str, *, client: Optional[NilamTslrClient], choices: Dict[str, str],
           log: Callable[[str], None]) -> Dict[str, Any]:
    path = os.path.join(run_dir, DEED_EXTRACTION)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            extraction = json.load(fh)
    except (OSError, ValueError):
        return _write(run_dir, {"status": NOT_FETCHED, "reason": "no_deed_data",
                                "message": "the target deed's details were not available"})
    entries = extraction.get("entries") or []
    root_entry = entries[0] if entries and isinstance(entries[0], dict) else {}

    profile = resolve_revenue_identity(target_property={}, root_entry=root_entry, all_deed_extractions=[extraction])
    client = client or NilamTslrClient(RequestsTransport())

    plan = plan_urban_request(profile, load_combo=client.get_combo, choices=choices)
    if plan["status"] == "NOT_URBAN":
        return _write(run_dir, {"status": SKIPPED_NOT_URBAN, "message": plan.get("reason", "")})
    if plan["status"] != READY:
        question = {k: plan.get(k) for k in ("field", "answer_key", "label", "candidates", "free_text_allowed")}
        return _write(run_dir, {"status": NOT_FETCHED, "reason": "needs_choice" if plan["status"] == NEEDS_CHOICE else plan["status"].lower(),
                                "message": plan.get("message") or plan.get("reason", ""), "missing": plan.get("missing", []),
                                "question": question if plan["status"] == NEEDS_CHOICE else None,
                                "portal_calls": client.calls})

    log("[Engine R] Urban TSLR request resolved (%s). Generating the official extract..." % plan.get("source"))
    got = client.fetch_tslr_pdf(plan["codes"], dest_dir=os.path.join(run_dir, "revenue_downloads"))
    parsed = parse_nilam_tslr_pdf(got["pdf_path"])
    check = verify_tslr_header(parsed, names=plan["names"], codes=plan["codes"])
    header_ward = (parsed.get("header") or {}).get("ward", "")
    deed_ward_ok = ward_matches_deed(header_ward, plan["letters"], plan["village"])

    report = {
        "portal_calls": client.calls, "codes": plan["codes"], "file": os.path.basename(got["pdf_path"]),
        "page_count": got.get("page_count"), "generated_at": got.get("generated_at"),
        "header_check": check["status"], "mismatches": check["mismatches"], "ward_matches_deed": deed_ward_ok,
        "request_source": plan.get("source"), "warnings": plan.get("warnings", []),
    }
    if check["status"] == MISMATCH or not deed_ward_ok or not parsed.get("records"):
        report["status"] = REJECTED
        report["message"] = ("the certificate does not match the property; it was not used" if check["status"] == MISMATCH
                             else "the certificate's ward does not match the deed's ward; it was not used" if not deed_ward_ok
                             else "the certificate could not be read; it was not used")
        return _write(run_dir, report)

    dest_dir = os.path.join(run_dir, "revenue_records")
    os.makedirs(dest_dir, exist_ok=True)
    shutil.copy2(got["pdf_path"], os.path.join(dest_dir, "TSLR_EXTRACT__nilam_%s" % os.path.basename(got["pdf_path"])))
    if check["status"] in (VERIFIED, VERIFIED_WITHOUT_WARD_NAME):
        loc = profile.get("location") or {}
        remember_ward_code(district=loc.get("revenue_district") or "", taluk=loc.get("taluk") or "",
                           ward_letters=plan["letters"], village=plan["village"], codes=plan["codes"])
    report["status"] = FETCHED
    return _write(run_dir, report)
