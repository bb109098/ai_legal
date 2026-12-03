"""Resolve deed place names to TNGIS codes and the official sub-division list (public, anonymous).

Rules encoded here:
  - Public master endpoints only (header ``X-APP-NAME: demo``). No login, no cookies, no tokens.
  - Live network is OFF unless the caller passes a fetcher built with ``build_live_fetcher``;
    every live call is counted in the shared budget ledger (source ``tngis_public``).
  - A name that matches more than one official row is returned as AMBIGUOUS with the
    candidates. A sub-division is never guessed: if the deed has none, the official list is
    returned for a human to choose.
  - Urban survey lists are often empty in the public master (observed for Trichy ward 017);
    that is reported as URBAN_SURVEY_LIST_EMPTY, not as "survey does not exist".
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .revenue_identity_resolver import (
    _ascii_key,
    extract_tngis_ward_letters,
    extract_tngis_ward_village,
    normalize_village_or_town_name,
    revenue_district_to_tngis_code,
)

GENERIC_BASE = "https://tngis.tn.gov.in/apps/generic_api"
PUBLIC_HEADERS = {"X-APP-NAME": "demo"}
PUBLIC_SOURCE = "tngis_public"

RESOLVED = "RESOLVED"
AMBIGUOUS = "AMBIGUOUS"
NOT_FOUND = "NOT_FOUND"

Fetcher = Callable[[str, Dict[str, str]], Dict[str, Any]]


def build_live_fetcher(budget: Any = None, *, timeout: int = 30) -> Fetcher:
    """Return a fetcher that performs real anonymous GETs. Only call this when a live run is approved."""
    import requests

    def _fetch(path: str, params: Dict[str, str]) -> Dict[str, Any]:
        if budget is not None:
            ok, why = budget.can_make_live_request(PUBLIC_SOURCE)
            if not ok:
                return {"success": -1, "message": f"BUDGET_BLOCKED: {why}", "data": []}
        r = requests.get(GENERIC_BASE + path, params=params, headers=PUBLIC_HEADERS, timeout=timeout)
        if budget is not None:
            budget.record_live_request(PUBLIC_SOURCE, endpoint=path, status=str(r.status_code))
        try:
            return r.json()
        except ValueError:
            return {"success": -1, "message": f"HTTP {r.status_code} non-JSON", "data": []}

    return _fetch


def _rows(resp: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = resp.get("data") if isinstance(resp, dict) else None
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _match(name: str, rows: List[Dict[str, Any]], name_key: str, code_key: str) -> Dict[str, Any]:
    want = _ascii_key(name)
    if not want:
        return {"status": NOT_FOUND, "candidates": []}
    exact = [r for r in rows if _ascii_key(r.get(name_key, "")) == want]
    def _loose(r: Dict[str, Any]) -> bool:
        k = _ascii_key(r.get(name_key, ""))
        return bool(k) and (want in k or k in want)

    pool = exact or [r for r in rows if _loose(r)]
    cands = [{"code": str(r.get(code_key, "")), "name": str(r.get(name_key, ""))} for r in pool]
    if len(cands) == 1:
        return {"status": RESOLVED, "code": cands[0]["code"], "name": cands[0]["name"], "candidates": cands}
    if not cands:
        return {"status": NOT_FOUND, "candidates": []}
    return {"status": AMBIGUOUS, "candidates": cands}


def resolve_district(name: str) -> Dict[str, Any]:
    code = revenue_district_to_tngis_code(name)
    return {"status": RESOLVED, "code": code, "name": name} if code else {"status": NOT_FOUND, "candidates": []}


def resolve_taluk(fetch: Fetcher, district_code: str, taluk_name: str) -> Dict[str, Any]:
    resp = fetch("/v2/admin_master_taluk", {"request_type": "taluk", "district_code": district_code})
    return _match(taluk_name, _rows(resp), "taluk_english_name", "taluk_code")


def official_subdivisions(fetch: Fetcher, dc: str, tc: str, vc: str, survey: str) -> Dict[str, Any]:
    """Public rural sub-division list (survey asked with sub-division ``jjj`` = all)."""
    resp = fetch(
        "/v1/check_Areg",
        {
            "district_code": dc.zfill(2), "taluk_code": tc.zfill(2), "village_code": vc.zfill(3),
            "survey_number": survey, "sub_division_number": "jjj", "area_type": "rural",
        },
    )
    if isinstance(resp, dict) and resp.get("success") == 2 and isinstance(resp.get("data"), list):
        subs = [str(x.get("subdiv_no")) for x in resp["data"] if isinstance(x, dict) and x.get("subdiv_no") is not None]
        return {"status": "LISTED", "subdivisions": subs}
    msg = (resp or {}).get("message") if isinstance(resp, dict) else None
    return {"status": "NOT_AVAILABLE_ANONYMOUSLY", "subdivisions": [], "message": msg}


def check_deed_subdivision(deed_subdivision: Optional[str], listed: List[str]) -> Dict[str, Any]:
    sub = (deed_subdivision or "").strip()
    if not sub or sub in ("-", "0"):
        return {"status": "DEED_HAS_NO_SUBDIVISION", "choose_from": listed}
    norm = {_ascii_key(s): s for s in listed}
    if _ascii_key(sub) in norm:
        return {"status": "SUBDIVISION_MATCHED", "value": norm[_ascii_key(sub)]}
    return {"status": "SUBDIVISION_NOT_IN_OFFICIAL_LIST", "choose_from": listed}


def resolve_rural_case(
    fetch: Fetcher,
    *,
    district: str,
    taluk: str,
    village: str,
    survey: str,
    subdivision: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {"area_type": "rural", "inputs": {"district": district, "taluk": taluk, "village": village, "survey": survey, "subdivision": subdivision}}
    d = resolve_district(district)
    out["district"] = d
    if d["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_DISTRICT"
        return out
    t = resolve_taluk(fetch, d["code"], taluk)
    out["taluk"] = t
    if t["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_TALUK"
        return out
    vresp = fetch("/v2/admin_master_village", {"request_type": "revenue_village", "district_code": d["code"], "taluk_code": t["code"]})
    clean_village, _ = normalize_village_or_town_name(village)
    v = _match(clean_village or village, _rows(vresp), "village_english_name", "village_code")
    out["village"] = v
    if v["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_VILLAGE"
        return out
    subs = official_subdivisions(fetch, d["code"], t["code"], v["code"], survey)
    out["official_subdivisions"] = subs
    out["deed_subdivision_check"] = check_deed_subdivision(subdivision, subs["subdivisions"])
    out["overall"] = "READY_FOR_VIEWCHITTA" if out["deed_subdivision_check"]["status"] == "SUBDIVISION_MATCHED" else "NEEDS_HUMAN_CHOICE"
    return out


def resolve_urban_case(
    fetch: Fetcher,
    *,
    district: str,
    taluk: str,
    town: str,
    ward_label: str,
    block: str,
    survey: str,
    subdivision: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {"area_type": "urban", "inputs": {"district": district, "taluk": taluk, "town": town, "ward": ward_label, "block": block, "survey": survey, "subdivision": subdivision}}
    d = resolve_district(district)
    out["district"] = d
    if d["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_DISTRICT"
        return out
    # Urban-only taluks (e.g. Tiruchirappalli West = 01) are missing from the rural taluk list, so the
    # taluk code may be supplied by the caller as digits; otherwise it is matched by name.
    if re.fullmatch(r"\d{1,2}", taluk.strip()):
        t = {"status": RESOLVED, "code": taluk.strip().zfill(2), "name": taluk}
    else:
        t = resolve_taluk(fetch, d["code"], taluk)
    out["taluk"] = t
    if t["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_TALUK"
        return out
    tresp = fetch("/v2/admin_master_revenue_town", {"request_type": "town", "district_code": d["code"], "taluk_code": t["code"]})
    tw = _match(town, _rows(tresp), "town_english_name", "town_code")
    out["town"] = tw
    if tw["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_TOWN"
        return out
    wresp = fetch("/v2/admin_master_revenue_ward", {"request_type": "ward", "district_code": d["code"], "taluk_code": t["code"], "town_code": tw["code"]})
    want_letters = extract_tngis_ward_letters(ward_label)
    want_place = _ascii_key(extract_tngis_ward_village(ward_label))
    wrows = _rows(wresp)
    wpool = [
        r for r in wrows
        if (not want_letters or extract_tngis_ward_letters(r.get("ward_english_name", "")) == want_letters)
        and (not want_place or _ascii_key(extract_tngis_ward_village(r.get("ward_english_name", ""))) == want_place)
    ]
    wc = [{"code": str(r.get("ward_code", "")), "name": str(r.get("ward_english_name", ""))} for r in wpool]
    out["ward"] = (
        {"status": RESOLVED, "code": wc[0]["code"], "name": wc[0]["name"], "candidates": wc} if len(wc) == 1
        else {"status": AMBIGUOUS if wc else NOT_FOUND, "candidates": wc}
    )
    if out["ward"]["status"] != RESOLVED:
        out["overall"] = "STOPPED_AT_WARD"
        return out
    bresp = fetch("/v2/admin_master_revenue_block", {"request_type": "revenue_block", "district_code": d["code"], "taluk_code": t["code"], "town_code": tw["code"], "ward_code": out["ward"]["code"]})
    blk = str(block).strip().zfill(4)
    brows = [r for r in _rows(bresp) if str(r.get("block_code", "")) == blk]
    out["block"] = {"status": RESOLVED, "code": blk} if brows else {"status": NOT_FOUND, "candidates": []}
    if not brows:
        out["overall"] = "STOPPED_AT_BLOCK"
        return out
    sresp = fetch(
        "/v2/admin_master_survey_number",
        {"request_type": "survey_number", "district_code": d["code"], "taluk_code": t["code"], "town_code": tw["code"],
         "ward_code": out["ward"]["code"], "block_code": blk, "area_type": "urban"},
    )
    listed = [str(r.get("survey_number")) for r in _rows(sresp)]
    if not listed:
        out["survey_list"] = {"status": "URBAN_SURVEY_LIST_EMPTY", "note": "Public master has no rows; needs a human GI Viewer session. This is not proof the survey is absent."}
        out["overall"] = "NEEDS_GI_VIEWER_SESSION"
    elif survey.strip() in listed:
        out["survey_list"] = {"status": "SURVEY_LISTED", "value": survey.strip()}
        out["overall"] = "READY_FOR_VIEWCHITTA"
    else:
        out["survey_list"] = {"status": "SURVEY_NOT_IN_LIST", "sample": listed[:20]}
        out["overall"] = "NEEDS_HUMAN_CHOICE"
    return out


VIEWCHITTA_FORM_TYPES = ("Chitta", "Areg", "TSLR", "TSLR_map", "fmb", "fline", "ilr", "p_copy", "Poramboke", "V_Chitta", "application_status")
USER_ONLY_FIELDS = ("mobileno", "otp", "captEntr", "getotp", "verifyotp", "fin_sub_btn")


def build_viewchitta_fill_plan(resolved: Dict[str, Any], *, form_type: str) -> Dict[str, Any]:
    """Names the ViewChitta page shows, to be selected by visible text. The filler never touches ``USER_ONLY_FIELDS``."""
    if form_type not in VIEWCHITTA_FORM_TYPES:
        raise ValueError(f"unknown ViewChitta form type: {form_type}")
    if resolved.get("overall") not in ("READY_FOR_VIEWCHITTA", "NEEDS_HUMAN_CHOICE"):
        raise ValueError(f"case not ready to fill: {resolved.get('overall')}")
    steps: List[Dict[str, str]] = [
        {"field": "district", "text": resolved["district"]["name"]},
        {"field": "taluk", "text": resolved["taluk"]["name"]},
    ]
    if resolved["area_type"] == "rural":
        steps.append({"field": "village", "text": resolved["village"]["name"]})
        steps.append({"field": "surveyno", "typed": resolved["inputs"]["survey"]})
        sub = resolved.get("deed_subdivision_check", {})
        if sub.get("status") == "SUBDIVISION_MATCHED":
            steps.append({"field": "subdvnno", "text": sub["value"]})
    else:
        steps.append({"field": "village", "text": resolved["town"]["name"]})
        steps.append({"field": "wardno", "text": resolved["ward"]["name"]})
        steps.append({"field": "blockno", "text": resolved["block"]["code"]})
        steps.append({"field": "surveyno_urb", "text": resolved["inputs"]["survey"]})
    return {
        "page": "https://eservices.tn.gov.in/eservices_demo/login/ViewChitta.html",
        "form_type": form_type,
        "steps": steps,
        "human_must_enter": list(USER_ONLY_FIELDS),
        "never_automated": ["captcha", "otp", "mobile number", "submit"],
    }
