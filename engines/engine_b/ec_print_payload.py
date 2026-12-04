"""
Build a directPrintDwnLoad request that mirrors the portal's printEC() JS.

printEC() (from saved search HTML) does:
  form.tmpltMstID = 8400004
  form.backUrl    = urlHome + "?requestType=ApplicationRH&actionVal=openEncumbranceCertSearch&..."
  form.requestType = ApplicationRH
  form.actionVal   = directPrintDwnLoad
  form.screenId    = 700786
  updateContainer(urlHome + "?requestType=ApplicationRH&actionVal=directPrintDwnLoad
                   &screenId=700786&_csrf=" + token,
                  $("#EncumbranceCertificateForm").serializeArray(),
                  "pageContent")

The search result is an AJAX fragment injected into the still-open form.
It populates appTransId (a new per-search id, never 0) and countNoRecords.
serializeArray() therefore sends the ORIGINAL filled search fields PLUS those
result-state hidden fields. Our previous print reused the original search
payload, so appTransId stayed 0 (or the empty init value). That is the main
offline-detected difference versus a browser click.

Visible date/survey inputs in the fragment are empty — they must not overwrite
the filled search payload.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlencode

from ec_constants import PORTAL_ORIGIN, PRINT_ACTION, PRINT_SCREEN_ID, PRINT_TEMPLATE_ID

# Hidden fields the result fragment fills in and that printEC serializes.
RESULT_STATE_FIELDS = (
    "appTransId",
    "countNoRecords",
    "isECValid",
    "docCreateAppId",
    "loggedInGuest",
    "validVillage",
    "landDocIndexId",
    "previewFlagFrmCnfg",
    "templateIds",
    "closed_office_flag",
    "propertyNos",
    "surveyNos",
)

# Never copy these from the result fragment: they are blank there and would
# wipe the values the parent form still holds (and that we sent on the search).
DO_NOT_OVERLAY_FROM_FRAGMENT = {
    "txt_PeriodStartDt",
    "txt_PeriodEndDt",
    "txt_SurveyNo",
    "txt_SubDivisionNo",
    "txt_Captcha",
    "captcha_val",
    "cmb_Zone",
    "cmb_District",
    "cmb_SroName",
    "cmb_Village",
    "sroName",
    "hdnZone",
    "hdnDistrict",
    "hdnSroName",
    "multi_cmb_Village",
    "multi_SurveyNo",
    "multi_SubDivisionNo",
    "multi_cmb_Town",
    "multi_ward",
    "multi_block",
    "isWardBlockWise",
    "cmb_reg_town_revenue",
    "cmb_ward_no_revenue",
    "cmb_block_revenue",
    "selectedTownId",
    "selectedDistrictCode",
    "selectedTalukCode",
    "tmpltMstID",  # printEC sets 8400004 after the fragment (which has it empty)
    "backUrl",     # printEC sets this too
    "actionVal",
    "requestType",
    "screenId",
    "jsonString",  # empty at search and at print time in every saved page
    "_csrf",
    "authToken",
}

BACKURL_YEARWISE = (
    "{origin}/portal/webHP?requestType=ApplicationRH"
    "&actionVal=openEncumbranceCertSearch&screenId=8400001"
    "&scenarioId=2&ECSrcJSP=SearchDocYearWise"
)
BACKURL_WARDBLOCK = (
    "{origin}/portal/webHP?requestType=ApplicationRH"
    "&actionVal=openEncumbranceCertSearch&screenId=8400001"
    "&scenarioId=2&ECSrcJSP=searchWardBlockWise"
)

_INPUT_RE = re.compile(
    r"<(?:input|select|textarea)\b([^>]*)>",
    re.I,
)
_ATTR_RE = re.compile(
    r"""\b(name|id|value|type)\s*=\s*(?:'([^']*)'|"([^"]*)"|(\S+))""",
    re.I,
)


def _attr_map(tag_attrs: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for m in _ATTR_RE.finditer(tag_attrs or ""):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        out[key] = val
    return out


def harvest_result_fields(search_html: str) -> Dict[str, str]:
    """All named input values in the search-result HTML (last value wins)."""
    found: Dict[str, str] = {}
    for m in _INPUT_RE.finditer(search_html or ""):
        attrs = _attr_map(m.group(1))
        name = attrs.get("name") or ""
        if not name:
            continue
        found[name] = attrs.get("value", "")
    return found


def harvest_result_state(search_html: str) -> Dict[str, str]:
    """Only the result-state hidden fields that printEC needs, if non-empty."""
    all_fields = harvest_result_fields(search_html)
    state: Dict[str, str] = {}
    for key in RESULT_STATE_FIELDS:
        if key in all_fields and str(all_fields[key]).strip() != "":
            state[key] = str(all_fields[key]).strip()
    return state


def _update_or_add(lst: List[Tuple[str, str]], key: str, val: str) -> None:
    for i, (k, _v) in enumerate(lst):
        if k == key:
            lst[i] = (key, val)
            return
    lst.append((key, val))


def _payload_value(payload: Iterable[Tuple[str, Any]], key: str) -> Optional[str]:
    found = None
    for k, v in payload:
        if k == key:
            found = "" if v is None else str(v)
    return found


def app_trans_id_is_usable(value: Optional[str]) -> bool:
    s = (value or "").strip()
    return bool(s) and s.isdigit() and s != "0"


def build_print_payload(
    search_payload: List[Tuple[str, Any]],
    search_html: str,
    *,
    is_ward_block: bool = False,
    origin: str = PORTAL_ORIGIN,
) -> Tuple[List[Tuple[str, str]], Dict[str, Any]]:
    """
    Return (print_payload, meta).

    meta includes app_trans_id, count_no_records, overlaid fields, and
    missing_app_trans_id (True if the result HTML did not yield a usable id).
    """
    payload: List[Tuple[str, str]] = [
        (str(k), "" if v is None else str(v)) for k, v in (search_payload or [])
    ]
    state = harvest_result_state(search_html)
    overlaid = []
    for key, val in state.items():
        if key in DO_NOT_OVERLAY_FROM_FRAGMENT:
            continue
        _update_or_add(payload, key, val)
        overlaid.append(key)

    back = BACKURL_WARDBLOCK if is_ward_block else BACKURL_YEARWISE
    _update_or_add(payload, "requestType", "ApplicationRH")
    _update_or_add(payload, "actionVal", PRINT_ACTION)
    _update_or_add(payload, "screenId", PRINT_SCREEN_ID)
    _update_or_add(payload, "tmpltMstID", PRINT_TEMPLATE_ID)
    _update_or_add(payload, "backUrl", back.format(origin=origin.rstrip("/")))

    app_id = state.get("appTransId") or _payload_value(payload, "appTransId")
    meta = {
        "app_trans_id": app_id,
        "count_no_records": state.get("countNoRecords") or _payload_value(payload, "countNoRecords"),
        "overlaid_fields": overlaid,
        "missing_app_trans_id": not app_trans_id_is_usable(app_id),
        "template_id": PRINT_TEMPLATE_ID,
        # Dates actually sent on the print POST (copied from the search payload;
        # empty fragment inputs are in DO_NOT_OVERLAY_FROM_FRAGMENT and must not wipe these).
        "txt_PeriodStartDt": _payload_value(payload, "txt_PeriodStartDt"),
        "txt_PeriodEndDt": _payload_value(payload, "txt_PeriodEndDt"),
    }
    return payload, meta


def build_print_url(base_url: str, csrf_token: str) -> str:
    """Query string used by printEC() as the updateContainer URL (fields stay in the body)."""
    token = csrf_token or ""
    return (
        f"{base_url}?requestType=ApplicationRH&actionVal={PRINT_ACTION}"
        f"&screenId={PRINT_SCREEN_ID}&_csrf={token}"
    )


def print_ajax_headers(referer: str, origin: str = PORTAL_ORIGIN) -> Dict[str, str]:
    """Headers updateContainer / jQuery AJAX would send. Referer is the EC search page."""
    return {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": referer,
        "Origin": origin,
        "Accept": "text/html, */*;q=0.8",
    }


def encode_form_body(payload: List[Tuple[str, str]]) -> bytes:
    """serializeArray() equivalent: application/x-www-form-urlencoded."""
    pairs = [(k, "" if v is None else str(v)) for k, v in payload]
    return urlencode(pairs, doseq=True, encoding="utf-8").encode("utf-8")
