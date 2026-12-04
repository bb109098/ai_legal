"""
ec_portal_client.py - Live TNREGINET Encumbrance Certificate Portal Client
==========================================================================
Executes live Search Encumbrance Certificate queries against TNREGINET (STAR 2.0):
1. Initializes authenticated session on openEncumbranceCertSearch.
2. Resolves Zone, District, SRO hierarchy and dynamically fetches Village dropdown options.
3. Automatically solves SimpleCaptcha with OCR verification.
4. Executes searchDocYearWise (Survey Wise / Ward-Block Wise) for 1975-Present date ranges.
5. Handles 100/200 page overflow by integrating adaptive binary date halving.
6. Downloads official Encumbrance Certificate PDF via directPrintDwnLoad (tmpltMstID=8400004).
"""

import os
import sys
import re
import json
import time
from datetime import datetime
from ec_constants import (
    overflow_threshold, print_backoffs, PRINT_MAX_ATTEMPTS as CONST_PRINT_MAX,
    PRINT_TEMPLATE_ID,
)
from ec_print_payload import build_print_payload, build_print_url, print_ajax_headers, app_trans_id_is_usable
from typing import Dict, List, Any, Optional, Tuple
from urllib.parse import urlencode, quote
import requests
import urllib3
from bs4 import BeautifulSoup

# Disable insecure HTTPS warnings
urllib3.disable_warnings()

from engine_a_core import EngineACore
from ec_date_splitter import ECDateSplitter
from sro_availability import parse_sro_availability, persist_sro_periods  # noqa: E402


class PortalDailyLimitError(RuntimeError):
    """TNREGINET returned its daily request-cap page. Never a zero-record result; stop all portal calls."""


class ECPortalClient:
    """Client for querying TNREGINET Encumbrance Certificate Portal & downloading full EC PDFs."""

    BASE_URL = "https://tnreginet.gov.in/portal/webHP"
    EC_SEARCH_URL = (
        "https://tnreginet.gov.in/portal/webHP?"
        "requestType=ApplicationRH&actionVal=openEncumbranceCertSearch"
        "&screenId=8400001&scenarioId=2&menuCode=8400010&auditUSFlag=true&UserLocaleID=en"
    )

    HIERARCHY_FILE = os.path.join(os.path.dirname(__file__), "sro_hierarchy.json")


    # Per-cookie-jar search counter. A Phase 2 window may be the first (and only)
    # search posted on a session; getVillageDetails is a prelude, not a search.
    SESSION_SEARCH_ATTR = "_ai_legal_ec_search_count"

    @classmethod
    def session_search_count(cls, session) -> int:
        try:
            return int(getattr(session, cls.SESSION_SEARCH_ATTR, 0) or 0)
        except (TypeError, ValueError):
            return 0

    @classmethod
    def mark_session_search(cls, session) -> int:
        n = cls.session_search_count(session) + 1
        try:
            setattr(session, cls.SESSION_SEARCH_ATTR, n)
        except Exception:
            pass
        return n

    @classmethod
    def session_already_searched_result(cls) -> dict:
        return {
            "success": False,
            "overflow": False,
            "split_needed": False,
            "nil": False,
            "transient": False,
            "error": "SESSION_ALREADY_SEARCHED: a window search was refused because this session already had a search",
            "pdf_saved": None,
            "records": [],
            "pdf_status": "SESSION_ALREADY_SEARCHED",
            "portal_record_count": None,
            "count_field_present": False,
        }

    @classmethod
    def create_session(cls) -> requests.Session:
        """Creates a requests session configured with standard browser headers."""
        s = requests.Session()
        s.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9,ta;q=0.8',
            'X-Requested-With': 'XMLHttpRequest'
        })
        return s

    @staticmethod
    def session_fingerprint(session) -> Dict[str, Any]:
        """Cookie-NAME-only freshness trace (never values). `jsid_hash` is a short one-way hash of
        JSESSIONID so two sessions can be compared without recording the cookie itself."""
        import hashlib
        names, jsid = [], None
        try:
            for c in session.cookies:
                names.append(str(c.name))
                if str(c.name).upper() == "JSESSIONID":
                    jsid = hashlib.sha256(("fp:" + str(c.value)).encode("utf-8")).hexdigest()[:8]
        except Exception:
            pass
        return {"n_cookies": len(names), "cookie_names": sorted(names), "jsid_hash": jsid,
                "session_obj_id": id(session) & 0xFFFFFF}

    @classmethod
    def open_ward_block_search_form(
        cls,
        session: requests.Session,
        csrf_token: str,
        log_callback=None,
    ) -> List[Tuple[str, str]]:
        """Switch the EC search session to TNREGINET's Ward Block Wise form (openBlockWardWiseSearch)
        and harvest its form fields, matching loadBlockWardWiseSearch() in the browser."""
        def log(m):
            if log_callback:
                log_callback(m)
            else:
                print(m)

        url = (
            f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=openBlockWardWiseSearch"
            f"&screenId=8400001&divId=searchComponentSection&_csrf={csrf_token}"
        )
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": cls.EC_SEARCH_URL,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        }
        data = {
            "_csrf": csrf_token,
            "requestType": "ApplicationRH",
            "actionVal": "openBlockWardWiseSearch",
            "screenId": "8400001",
            "divId": "searchComponentSection",
        }
        resp = session.post(url, data=data, headers=headers, verify=False, timeout=30)
        if cls.is_daily_limit_page(getattr(resp, "text", "")):
            raise PortalDailyLimitError("PORTAL_DAILY_LIMIT: 'Maximum Limit of 100 request' on Ward/Block form")
        soup = BeautifulSoup(resp.text or "", "html.parser")
        skip_names = {
            "btn_SearchDoc", "btn_ResetForm", "btn_AddSurvey", "btn_UpdateSurvey",
            "submitPersonalDetail", "btn_selectDoc", "btn_AddPlotDtl", "btn_AddFlatDtl",
        }
        fields: List[Tuple[str, str]] = []
        seen_radios = set()
        for inp in soup.find_all(["input", "select"]):
            name = inp.get("name")
            if not name or name in skip_names:
                continue
            if inp.name == "input" and (inp.get("type") or "").lower() == "radio":
                if not inp.has_attr("checked") or name in seen_radios:
                    continue
                seen_radios.add(name)
            val = inp.get("value", "")
            if inp.name == "select":
                opt = inp.find("option", selected=True)
                val = opt.get("value", "-1") if opt else "-1"
            fields.append((name, val))
        if fields:
            log("[+] Loaded TNREGINET Ward/Block EC search form (openBlockWardWiseSearch).")
        return fields

    @staticmethod
    def _extract_ward_code_from_label(label: str) -> str:
        """Extract the alphabetic/numeric ward identifier from a TNREGINET Ward dropdown label.

        Handles all observed portal formats:
          - 'AG K. ABISHEKAPURAM (P)' -> 'AG'
          - 'A.L.Ward PIRATIYUR EAST (P)' -> 'AL'
          - 'A.M WARD PIRATIYUR WEST' -> 'AM'
          - 'A.A WARD KO. ABISHEKAPURAM (P)' -> 'AA'
          - 'L.WARD PUTHUR (P)' -> 'L'
          - 'Y Ward PUTHUR (P)' -> 'Y'
          - 'Ward - AG' -> 'AG'
        """
        text = " ".join((label or "").strip().split())
        if not text:
            return ""
        # Dotted letters before 'Ward' or space: 'A.L.Ward ...', 'A.A WARD ...', 'A.M WARD ...'
        m = re.match(r"^((?:[A-Za-z]\.)+[A-Za-z])(?:\.?\s*ward\b|\b)", text, re.I)
        if m:
            return re.sub(r"[^A-Za-z0-9]", "", m.group(1)).upper()
        # Single letter followed by '.Ward': 'L.WARD ...'
        m = re.match(r"^([A-Za-z0-9]{1,4})\.?\s*ward\b", text, re.I)
        if m:
            return m.group(1).upper()
        # 'Ward - AG' / 'WARD AG'
        m = re.match(r"^ward\s*[-:.]?\s*([A-Za-z0-9]{1,4})\b", text, re.I)
        if m:
            return m.group(1).upper()
        # Leading ward code token: 'AG K. ABISHEKAPURAM (P)', 'X K. ABISHEKAPURAM (P)'
        m = re.match(r"^([A-Za-z]{1,3}|[0-9]{1,3})\b", text)
        if m:
            return m.group(1).upper()
        return ""

    @staticmethod
    def _normalize_ward_target(ward_no: str) -> str:
        s = re.sub(r"\bward\b", "", str(ward_no or ""), flags=re.I)
        return re.sub(r"[^A-Za-z0-9]", "", s).upper()

    @staticmethod
    def _match_block_option(options: List[Tuple[str, str]], block_no: str) -> Optional[str]:
        target = str(block_no or "").strip()
        if not target:
            return None
        target_up = target.upper()
        for val, txt in options:
            if val.strip().upper() == target_up or txt.strip().upper() == target_up:
                return val.strip()
        if target.isdigit():
            t_int = int(target)
            for val, txt in options:
                v = val.strip()
                if v.isdigit() and int(v) == t_int:
                    return v
                t = txt.strip()
                if t.isdigit() and int(t) == t_int:
                    return v
        return None

    @classmethod
    def resolve_ward_block_codes(
        cls,
        session: requests.Session,
        csrf_token: str,
        village_id: str,
        ward_no: str,
        block_no: str,
        log_callback=None,
    ) -> Dict[str, Any]:
        """Execute TNREGINET's official Ward/Block cascading dropdown lookup (zero captchas):
          1. loadMappedRevenueVillageThorughGuidelineVillage(regVillage)
          2. getTownDetails(regVillage, isRevVilMappedToRegVillage) -> townCode + townId
          3. checkTalukAndRevDistBasedTown(registrationVillage, townId, wardBlockFlag=true)
          4. getRevWardDetails(revDist, taluk, townCode, talukMappingLoadedCase, regVillageId, townId) -> wardCode
          5. getRevBlockDetails(..., wardCode, talukMappingLoadedCase=3) -> blockCode
        """
        def log(m):
            if log_callback:
                log_callback(m)
            else:
                print(m)

        if not village_id:
            return {"resolved": False, "reason": "MISSING_VILLAGE_ID"}

        def _soup(raw: str) -> BeautifulSoup:
            cleaned = re.sub(r"^\s*<\?xml[^>]*\?>", "", raw or "", flags=re.I)
            return BeautifulSoup(cleaned, "html.parser")

        hdrs = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": cls.EC_SEARCH_URL,
        }
        ward_target = cls._normalize_ward_target(ward_no)
        ward_target_int = int(ward_target) if ward_target.isdigit() else None

        try:
            # Step 1: check whether registration village is mapped to a revenue village
            r_map = session.post(
                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=loadMappedRevenueVillageThorughGuidelineVillage"
                f"&screenId=8400001&regVillage={village_id}&_csrf={csrf_token}",
                headers=hdrs, verify=False, timeout=20,
            )
            map_txt = getattr(r_map, "text", "") or ""
            is_mapped = map_txt.split("<#>")[1].strip() if "<#>" in map_txt else "false"

            # Step 2: load towns under this registration village
            r_town = session.post(
                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=getTownDetails"
                f"&screenId=8400001&regVillage={village_id}&townCode=-1&townName=-1&selectedTownId=-1"
                f"&isRevVilMappedToRegVillage={is_mapped}&_csrf={csrf_token}",
                headers=hdrs, verify=False, timeout=20,
            )
            town_html = getattr(r_town, "text", "") or ""
            if cls.is_daily_limit_page(town_html):
                return {"resolved": False, "reason": "PORTAL_DAILY_LIMIT", "daily_limit": True}
            soup_t = _soup(town_html)
            town_opts = [
                (
                    (o.get("value") or "").strip(),
                    (o.get("townid") or o.get("townId") or "").strip(),
                    o.get_text(" ", strip=True),
                )
                for o in soup_t.find_all("option")
                if (o.get("value") or "").strip() not in ("", "-1")
            ]
            if not town_opts:
                return {"resolved": False, "reason": "NO_TOWNS_FOR_VILLAGE", "village_id": village_id}

            # Step 3 & 4: find the town whose ward list contains the requested ward_no
            urban_service_failed = False
            checked_wards: List[str] = []
            for town_code, town_id, town_name in town_opts:
                eff_town_id = town_id or town_code
                r_chk = session.post(
                    f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=checkTalukAndRevDistBasedTown"
                    f"&screenId=8400001&guidelineVillage=-1&registrationVillage={village_id}"
                    f"&townId={eff_town_id}&wardBlockFlag=true&_csrf={csrf_token}",
                    headers=hdrs, verify=False, timeout=20,
                )
                chk_parts = (getattr(r_chk, "text", "") or "").split("<#>")
                rev_dist = "-1"
                taluk = "-1"
                taluk_case = ""
                if len(chk_parts) >= 2:
                    sd = _soup(chk_parts[0])
                    st = _soup(chk_parts[1])
                    rev_dist = next(
                        ((o.get("value") or "").strip() for o in sd.find_all("option") if (o.get("value") or "").strip() not in ("", "-1")),
                        "-1",
                    )
                    sel_t = st.find("select")
                    if sel_t:
                        taluk_case = (sel_t.get("mappingloadedcase") or "").strip()
                    taluk = next(
                        ((o.get("value") or "").strip() for o in st.find_all("option") if (o.get("value") or "").strip() not in ("", "-1")),
                        "-1",
                    )

                r_ward = session.post(
                    f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=getRevWardDetails"
                    f"&screenId=8400001&revDist={rev_dist}&taluk={taluk}&townCode={town_code}"
                    f"&talukMappingLoadedCase={taluk_case}&regVillageId={village_id}&townId={eff_town_id}&_csrf={csrf_token}",
                    headers=hdrs, verify=False, timeout=20,
                )
                ward_raw = getattr(r_ward, "text", "") or ""
                if "<URBAN RESPONSE NULL>" in ward_raw:
                    urban_service_failed = True
                    ward_raw = ward_raw.replace("<URBAN RESPONSE NULL>", "")
                meta_json: Dict[str, Any] = {}
                if "##" in ward_raw:
                    p1 = ward_raw.find("##")
                    p2 = ward_raw.rfind("##")
                    if p2 > p1:
                        try:
                            meta_json = json.loads(ward_raw[p1 + 2:p2])
                        except Exception:
                            meta_json = {}
                        ward_raw = ward_raw[:p1] + ward_raw[p2 + 2:]

                sw = _soup(ward_raw)
                sel_w = sw.find("select")
                ward_inactive = bool(sel_w and str(sel_w.get("towninactiveactivecase") or "").lower() == "true")
                ward_opts = [
                    ((o.get("value") or "").strip(), o.get_text(" ", strip=True))
                    for o in sw.find_all("option")
                    if (o.get("value") or "").strip() not in ("", "-1")
                ]

                matched_ward: Optional[Tuple[str, str]] = None
                for w_val, w_lbl in ward_opts:
                    checked_wards.append(f"{w_val}:{w_lbl}")
                    lbl_code = cls._extract_ward_code_from_label(w_lbl)
                    if ward_target and (
                        w_val.upper() == ward_target
                        or lbl_code == ward_target
                        or (ward_target_int is not None and w_val.isdigit() and int(w_val) == ward_target_int)
                    ):
                        matched_ward = (w_val, w_lbl)
                        break

                if not matched_ward:
                    continue

                w_code, w_lbl = matched_ward
                # Step 5: resolve block code under matched (town, ward)
                r_blk = session.post(
                    f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=getRevBlockDetails"
                    f"&screenId=8400001&revDist={rev_dist}&taluk={taluk}&townCode={town_code}"
                    f"&wardCode={w_code}&talukMappingLoadedCase=3&regVillageId={village_id}&townId={eff_town_id}&_csrf={csrf_token}",
                    headers=hdrs, verify=False, timeout=20,
                )
                blk_raw = getattr(r_blk, "text", "") or ""
                if "<URBAN RESPONSE NULL>" in blk_raw:
                    urban_service_failed = True
                    blk_raw = blk_raw.replace("<URBAN RESPONSE NULL>", "")
                sb = _soup(blk_raw)
                sel_b = sb.find("select")
                block_inactive = bool(sel_b and str(sel_b.get("towninactiveactivecase") or "").lower() == "true")
                blk_opts = [
                    ((o.get("value") or "").strip(), o.get_text(" ", strip=True))
                    for o in sb.find_all("option")
                    if (o.get("value") or "").strip() not in ("", "-1")
                ]
                resolved_block = cls._match_block_option(blk_opts, block_no) if block_no else ""
                if block_no and not resolved_block and not block_inactive and blk_opts:
                    return {
                        "resolved": False,
                        "reason": "BLOCK_NOT_FOUND",
                        "town_id": eff_town_id,
                        "ward_code": w_code,
                        "ward_label": w_lbl,
                        "requested_block": block_no,
                    }

                return {
                    "resolved": True,
                    "town_code": town_code,
                    "town_id": str(meta_json.get("townId") or eff_town_id),
                    "town_name": town_name,
                    "rev_dist": rev_dist,
                    "taluk": taluk,
                    "district_code": str(meta_json.get("districtCode") or rev_dist),
                    "taluk_code": str(meta_json.get("talukCode") or ""),
                    "ward_code": w_code,
                    "ward_label": w_lbl,
                    "block_code": resolved_block or str(block_no or ""),
                    "ward_inactive": ward_inactive,
                    "block_inactive": block_inactive,
                }

            return {
                "resolved": False,
                "reason": "URBAN_SERVICE_UNAVAILABLE" if urban_service_failed else "WARD_NOT_FOUND",
                "transient": urban_service_failed,
                "requested_ward": ward_no,
                "checked_towns": [t[2] for t in town_opts],
                "checked_wards_count": len(checked_wards),
            }
        except Exception as e:
            log(f"      [!] Ward/Block dropdown lookup error: {e}")
            return {"resolved": False, "reason": f"LOOKUP_ERROR: {e}", "transient": True}

    @classmethod
    def ward_block_unresolved_result(cls, reason: str, transient: bool = False) -> Dict[str, Any]:
        """Structured non-nil result when Ward/Block portal dropdown codes cannot be resolved."""
        return {
            "success": False,
            "is_nil": False,
            "nil": False,
            "transient": bool(transient),
            "ward_block_unresolved": True,
            "pdf_status": "WARD_BLOCK_UNRESOLVED",
            "error": f"WARD_BLOCK_UNRESOLVED: {reason}",
            "record_count": None,
        }

    @classmethod
    def open_ec_page(cls, session: requests.Session, log_callback=None, is_ward_block: bool = False) -> Dict[str, Any]:
        """GET the EC search page and read its tokens and base form fields. No captcha is solved here."""
        def log(m):
            if log_callback: log_callback(m)
            else: print(m)

        resp = session.get(cls.EC_SEARCH_URL, verify=False, timeout=30)
        if cls.is_daily_limit_page(getattr(resp, "text", "")):
            raise PortalDailyLimitError("PORTAL_DAILY_LIMIT: 'Maximum Limit of 100 request' on EC search page")

        soup = BeautifulSoup(resp.text, 'html.parser')
        auth_token_el = soup.find('input', {'name': 'authToken'}) or soup.find('input', {'id': 'authToken'})
        auth_token = auth_token_el.get('value', '') if auth_token_el else ''

        csrf_m = re.search(r"var\s+csrf\s*=\s*['\"]([a-f0-9\-]+)['\"]", resp.text)
        csrf_token = csrf_m.group(1) if csrf_m else ''

        log("[+] Session established (tokens held in this process only).")

        # Harvest full base form fields from EncumbranceCertificateForm (or openBlockWardWiseSearch)
        base_form_fields = []
        if is_ward_block and csrf_token:
            try:
                base_form_fields = cls.open_ward_block_search_form(
                    session, csrf_token, log_callback=log_callback
                )
            except PortalDailyLimitError:
                raise
            except Exception as e_wb:
                log(f"      [!] Ward/Block form open notice: {e_wb}")
        if not base_form_fields:
            ec_form = soup.find('form', {'id': 'EncumbranceCertificateForm'})
            if ec_form:
                for inp in ec_form.find_all(['input', 'select']):
                    name = inp.get('name')
                    if not name or name in ['btn_SearchDoc', 'btn_ResetForm', 'btn_AddSurvey', 'btn_UpdateSurvey', 'submitPersonalDetail', 'btn_selectDoc']:
                        continue
                    val = inp.get('value', '')
                    if inp.name == 'select':
                        opt = inp.find('option', selected=True)
                        val = opt.get('value', '') if opt else ''
                    base_form_fields.append((name, val))
        return {"auth_token": auth_token, "csrf_token": csrf_token, "base_form_fields": base_form_fields}

    _primed_session: Optional[Dict[str, Any]] = None

    @classmethod
    def set_primed_session(cls, session, ss: Dict[str, Any]) -> None:
        """Keep one captcha-verified website session (opened before the property card) for the first record count."""
        cls.clear_primed_session()
        cls._primed_session = {"session": session, "ss": ss}

    @classmethod
    def take_primed_session(cls) -> Optional[Dict[str, Any]]:
        """Hand the primed session out once. Returns {'session', 'ss'} or None."""
        primed, cls._primed_session = cls._primed_session, None
        return primed

    @classmethod
    def clear_primed_session(cls) -> None:
        primed, cls._primed_session = cls._primed_session, None
        if primed:
            try:
                primed["session"].close()
            except Exception:
                pass

    @classmethod
    def init_ec_session(
        cls,
        session: requests.Session,
        log_callback=None,
        max_attempts: int = 3,
        captcha_solver=None,
        ledger=None,
        is_ward_block: bool = False,
    ) -> Dict[str, Any]:
        """Initializes the EC Search page, extracts tokens, and solves the captcha with network retry."""
        def log(m):
            if log_callback: log_callback(m)
            else: print(m)

        last_err = None
        for attempt in range(1, max_attempts + 1):
            try:
                log(f"[*] Initializing live TNREGINET EC Search session (attempt {attempt}/{max_attempts})...")
                page = cls.open_ec_page(session, log_callback=log_callback, is_ward_block=is_ward_block)
                auth_token = page["auth_token"]
                csrf_token = page["csrf_token"]
                base_form_fields = page["base_form_fields"]

                # Device-side captcha: official image, user types the code (cookie jar stays here).
                captcha_code = cls._solve_session_captcha(
                    session, csrf_token, log_callback=log_callback,
                    captcha_solver=captcha_solver, ledger=ledger,
                )
                if not captcha_code:
                    raise RuntimeError("CAPTCHA_UNSOLVED: Failed to resolve live TNREGINET captcha after multiple attempts.")

                return {
                    "csrf_token": csrf_token,
                    "auth_token": auth_token,
                    "captcha_code": captcha_code,
                    "base_form_fields": base_form_fields
                }
            except PortalDailyLimitError:
                raise
            except (ConnectionResetError, requests.exceptions.RequestException, Exception) as e:
                last_err = e
                log(f"      [!] Session init error (attempt {attempt}/{max_attempts}): {e}")
                if attempt < max_attempts:
                    backoff = 2 * attempt  # 2s, 4s
                    log(f"      [⇄] Retrying session initialization in {backoff}s (network backoff)...")
                    time.sleep(backoff)
                else:
                    raise RuntimeError(f"Failed to initialize live TNREGINET EC session after {max_attempts} attempts: {last_err}")


    @classmethod
    def _solve_session_captcha(cls, session, csrf_token: str, log_callback=None, captcha_solver=None, ledger=None):
        """OCR then typed prompt (mode auto), or ocr/manual only. Never log the code."""
        def log(m):
            if log_callback:
                log_callback(m)
            else:
                print(m)

        from ec_captcha import solve_and_verify_session_captcha
        led = ledger if ledger is not None else getattr(cls, "_active_ledger", None)
        return solve_and_verify_session_captcha(
            session, csrf_token, log_callback=log,
            captcha_solver=captcha_solver, ledger=led,
        )

    # SRO City Aliases and Tamil Transliteration Mapping (Tier 1)
    SRO_ALIASES = {
        'trichy': 'trichy', 'tiruchirappalli': 'trichy', 'tiruchi': 'trichy', 'திருச்சிராப்பள்ளி': 'trichy', 'திருச்சி': 'trichy',
        'madras': 'chennai', 'சென்னை': 'chennai',
        'kovai': 'coimbatore', 'கோயம்புத்தூர்': 'coimbatore', 'கோவை': 'coimbatore',
        'tanjore': 'thanjavur', 'தஞ்சாவூர்': 'thanjavur', 'தஞ்சை': 'thanjavur',
        'tuticorin': 'thoothukudi', 'தூத்துக்குடி': 'thoothukudi',
        'nellai': 'tirunelveli', 'திருநெல்வேலி': 'tirunelveli',
        'pondy': 'puducherry', 'pondicherry': 'puducherry', 'புதுச்சேரி': 'puducherry',
        'chengalpattu': 'chengleput', 'செங்கல்பட்டு': 'chengleput',
        'kancheepuram': 'kanchipuram', 'காஞ்சிபுரம்': 'kanchipuram',
        'madurai': 'madurai', 'மதுரை': 'madurai',
        'salem': 'salem', 'சேலம்': 'salem',
        'ooty': 'udhagamandalam', 'உதகமண்டலம்': 'udhagamandalam',
        'cuddalore': 'cuddalore', 'கடலூர்': 'cuddalore',
        'vellore': 'vellore', 'வேலூர்': 'vellore'
    }

    # SRO Roman & Tamil Numeral Normalization
    SRO_NUMERAL_MAP = {
        'இணை 1': 'joint 1', 'இணை 2': 'joint 2', 'இணை 3': 'joint 3', 'இணை 4': 'joint 4',
        'இணை1': 'joint 1', 'இணை2': 'joint 2', 'இணை3': 'joint 3',
        'joint i': 'joint 1', 'joint ii': 'joint 2', 'joint iii': 'joint 3', 'joint iv': 'joint 4',
        'joint-1': 'joint 1', 'joint-2': 'joint 2', 'joint-i': 'joint 1', 'joint-ii': 'joint 2',
        'joint1': 'joint 1', 'joint2': 'joint 2',
    }

    @staticmethod
    def transliterate_tamil(text: str) -> str:
        """Deterministically transliterates Tamil script to phonetic Latin characters."""
        if not text:
            return ""
        tamil_vowels = {
            'அ': 'a', 'ஆ': 'aa', 'இ': 'i', 'ஈ': 'ee', 'உ': 'u', 'ஊ': 'oo',
            'எ': 'e', 'ஏ': 'ae', 'ஐ': 'ai', 'ஒ': 'o', 'ஓ': 'oo', 'ஔ': 'au'
        }
        tamil_consonants = {
            'க': 'k', 'ங': 'ng', 'ச': 's', 'ஞ': 'ny', 'ட': 't', 'ண': 'n',
            'த': 'th', 'ந': 'n', 'ப': 'p', 'ம': 'm', 'ய': 'y', 'ர': 'r',
            'ல': 'l', 'வ': 'v', 'ழ': 'zh', 'ள': 'l', 'ற': 'r', 'ன': 'n',
            'ஜ': 'j', 'ஷ': 'sh', 'ஸ': 's', 'ஹ': 'h', 'க்ஷ': 'ksh'
        }
        tamil_signs = {
            'ா': 'aa', 'ி': 'i', 'ீ': 'ee', 'ு': 'u', 'ூ': 'oo',
            'ெ': 'e', 'ே': 'ae', 'ை': 'ai', 'ொ': 'o', 'ோ': 'oo', 'ௌ': 'au',
            '்': ''
        }
        res = []
        i = 0
        n = len(text)
        while i < n:
            c = text[i]
            if c in tamil_vowels:
                res.append(tamil_vowels[c])
            elif c in tamil_consonants:
                base = tamil_consonants[c]
                if i + 1 < n and text[i+1] in tamil_signs:
                    sign = tamil_signs[text[i+1]]
                    res.append(base + sign)
                    i += 1
                else:
                    res.append(base + 'a')
            else:
                res.append(c)
            i += 1
        return ''.join(res)

    @classmethod
    def normalize_phonetic_name(cls, name: str) -> str:
        """
        Tier 1 Phonetic Normalizer:
        - Transliterates Tamil script to phonetic Latin.
        - Strips administrative noise (Ward, Block, Village, Taluk, Kiramam, Gramam, etc.).
        - Normalizes Tamil-English phonetic sound pairs (b/p, g/k/c, s/sh, th/t/dh/d, zh/l, rr/r, ee/ea/i, oo/u).
        - Collapses repeated consonants and vowels to prevent transliteration spelling mismatches.
        """
        if not name:
            return ""
        s = cls.transliterate_tamil(str(name)).lower()
        s = re.sub(r'\b(ward|block|village|taluk|district|dist|tk|rev|revenue|kiramam|gramam|kiram|வட்டம்|கிராமம்)\b', ' ', s, flags=re.I)
        s = re.sub(r'[^a-z0-9]', ' ', s)
        sub_pairs = [
            (r'bh|p', 'b'),
            (r'g|c|q|ch', 'k'),
            (r'sh|z', 's'),
            (r'th|dh|d', 't'),
            (r'zh|ll', 'l'),
            (r'rr', 'r'),
            (r'ee|ea|y', 'i'),
            (r'oo|ou', 'u'),
        ]
        for pat, rep in sub_pairs:
            s = re.sub(pat, rep, s)
        s = re.sub(r'([b-df-hj-np-tv-z])\1+', r'\1', s)
        s = re.sub(r'([aeiou])\1+', r'\1', s)
        return re.sub(r'\s+', '', s)

    @classmethod
    def clean_sro_name_for_matching(cls, s: str) -> str:
        """Cleans and normalizes SRO query strings across numeral and city alias variants."""
        if not s:
            return ""
        txt = str(s).lower().strip()
        for k, v in cls.SRO_NUMERAL_MAP.items():
            txt = txt.replace(k, v)
        for k, v in cls.SRO_ALIASES.items():
            txt = re.sub(r'\b' + re.escape(k) + r'\b', v, txt)
            txt = txt.replace(k, v)
        txt = re.sub(r'[^a-z0-9]', '', txt)
        return txt

    @classmethod
    def resolve_sro_hierarchy(
        cls,
        sro_name_or_id: str,
        return_details: bool = False
    ) -> Any:
        """
        Finds zone_id, district_id, sro_id, sro_name from sro_hierarchy.json.
        Applies Tier 1 alias resolution, Arabic/Roman numeral mapping, and fuzzy scoring (threshold >= 0.80).
        Returns:
          - If return_details=False: Dict with SRO info (including 'confidence_score' and 'top_3_candidates') or None.
          - If return_details=True: Tuple (sro_info or None, confidence_score, top_3_candidates).
        """
        import difflib

        if not sro_name_or_id or not str(sro_name_or_id).strip():
            return (None, 0.0, []) if return_details else None

        if not os.path.exists(cls.HIERARCHY_FILE):
            return (None, 0.0, []) if return_details else None

        with open(cls.HIERARCHY_FILE, "r", encoding="utf-8") as f:
            hierarchy = json.load(f)

        raw_query = str(sro_name_or_id).strip()
        q_clean = cls.clean_sro_name_for_matching(raw_query)

        all_candidates = []
        for zone in hierarchy:
            z_id = str(zone.get("zone_id", ""))
            z_name = zone.get("zone_name", "")
            for dist in zone.get("districts", []):
                d_id = str(dist.get("district_id", ""))
                d_name = dist.get("district_name", "")
                for sro in dist.get("sros", []):
                    s_id = str(sro.get("sro_id", ""))
                    s_name = sro.get("sro_name", "")
                    s_clean = cls.clean_sro_name_for_matching(s_name)

                    candidate_info = {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "district_id": d_id,
                        "district_name": d_name,
                        "sro_id": s_id,
                        "sro_name": s_name
                    }

                    # Exact SRO ID match
                    if raw_query == s_id:
                        candidate_info["confidence_score"] = 1.0
                        candidate_info["top_3_candidates"] = [s_name]
                        return (candidate_info, 1.0, [s_name]) if return_details else candidate_info

                    # Exact normalized name match
                    if q_clean and q_clean == s_clean:
                        candidate_info["confidence_score"] = 1.0
                        candidate_info["top_3_candidates"] = [s_name]
                        return (candidate_info, 1.0, [s_name]) if return_details else candidate_info

                    score = difflib.SequenceMatcher(None, q_clean, s_clean).ratio()
                    all_candidates.append((score, candidate_info))

        if not all_candidates:
            return (None, 0.0, []) if return_details else None

        all_candidates.sort(key=lambda x: x[0], reverse=True)
        best_score, best_candidate = all_candidates[0]
        top_3 = [x[1]["sro_name"] for x in all_candidates[:3]]

        if best_score >= 0.80:
            best_candidate["confidence_score"] = best_score
            best_candidate["top_3_candidates"] = top_3
            return (best_candidate, best_score, top_3) if return_details else best_candidate

        # Failed threshold (< 0.80)
        return (None, best_score, top_3) if return_details else None

    @classmethod
    def fetch_villages_for_sro(
        cls,
        session: requests.Session,
        csrf_token: str,
        sro_id: str,
        is_revenue: bool = False,
        max_attempts: int = 3
    ) -> List[Tuple[str, str]]:
        """Dynamically loads village options for the selected SRO with network retry."""
        action = "loadRevenueVillageCombo" if is_revenue else "loadVillageCombo"
        url = f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal={action}&queryType=Select&screenId=8400001&comboValue={sro_id}&_csrf={csrf_token}"
        
        for attempt in range(1, max_attempts + 1):
            try:
                r = session.post(url, verify=False, timeout=20)
                soup = BeautifulSoup(r.text, 'html.parser')
                options = []
                for opt in soup.find_all('option'):
                    val = opt.get('value', '').strip()
                    txt = opt.get_text(strip=True)
                    if val and val != "0" and val != "-1":
                        options.append((val, txt))
                if options:
                    return options
            except (ConnectionResetError, requests.exceptions.RequestException) as e:
                if attempt < max_attempts:
                    time.sleep(2 * attempt)
            except Exception:
                pass
        return []

    @classmethod
    def match_village_id(cls, village_options: List[Tuple[str, str]], target_village: str) -> Optional[Tuple[str, str]]:
        """Matches target village name against dropdown options with priority on exact and ward matches."""
        matched = cls.expand_and_match_villages(village_options, [target_village])
        return matched[0] if matched else None

    @classmethod
    def expand_and_match_villages(
        cls,
        village_options: List[Tuple[str, str]],
        deed_villages: List[str]
    ) -> List[Tuple[str, str]]:
        """
        Enforces Ward-Aware & Direction-Aware Strict Village Matching with Tier 1 Phonetic Normalization:
        1. If a deed village specifies a specific Ward (e.g. 'Ward -AG' or 'Ward AG'):
           - Matches ONLY portal options for that exact Ward: 'Ward -AG (K.Abishekapuram)'.
           - Strictly excludes all other wards ('Ward -AA', 'Ward -AK', 'Ward -AB', etc.).
        2. If a deed village specifies a Direction (e.g. 'North', 'East', 'West', 'South'):
           - Matches ONLY portal options with that exact direction (e.g. 'Piratiyur East').
           - Strictly excludes conflicting directions.
        3. If a deed village has NO Ward and NO Direction (e.g. historical revenue village 'K-Abishekapuram' or 'Piratiyur'):
           - Matches the parent base village option without ward or direction if available.
           - Falls back to bifurcated directional options only if no base option exists.
        4. Zero Spurious Fallback:
           - Returns ONLY verified matches. Never blindly returns village_options[0] if deed villages fail to match.
        """
        import difflib

        def extract_ward(name: str) -> Optional[str]:
            tamil_ward_map = {"ஏஜி": "AG", "ஏ": "A", "பி": "B", "சி": "C", "டி": "D", "இ": "E", "எச்": "H", "கே": "K"}
            name_norm = str(name)
            for tm, en in tamil_ward_map.items():
                name_norm = name_norm.replace(tm, en)
            m = re.search(r'(?:\bward\b|வார்டு)\s*[-_]?\s*([a-zA-Z0-9]+)\b', name_norm, re.I)
            return m.group(1).upper() if m else None

        def extract_direction(name: str) -> Optional[str]:
            dir_map = {
                'north': 'NORTH', 'vadakku': 'NORTH', 'வடக்கு': 'NORTH',
                'south': 'SOUTH', 'therku': 'SOUTH', 'தெற்கு': 'SOUTH',
                'east': 'EAST', 'kizhakku': 'EAST', 'கிழக்கு': 'EAST',
                'west': 'WEST', 'merku': 'WEST', 'மேற்கு': 'WEST'
            }
            m = re.search(r'\b(north|south|east|west|vadakku|therku|kizhakku|merku|வடக்கு|தெற்கு|கிழக்கு|மேற்கு)\b', str(name), re.I)
            return dir_map.get(m.group(1).lower()) if m else None

        matched_dict = {}

        for d_name in deed_villages:
            if not d_name or not str(d_name).strip():
                continue

            d_ward = extract_ward(d_name)
            d_dir = extract_direction(d_name)
            d_phonetic = cls.normalize_phonetic_name(d_name)

            if d_ward:
                # 1. Ward-specific match: must match exact ward and base village phonetic
                for v_id, v_name in village_options:
                    v_ward = extract_ward(v_name)
                    if v_ward and v_ward == d_ward:
                        v_phonetic = cls.normalize_phonetic_name(v_name)
                        score = difflib.SequenceMatcher(None, d_phonetic, v_phonetic).ratio()
                        if score >= 0.70:
                            matched_dict[v_id] = v_name
            else:
                # 2. Non-ward match: exclude portal options that possess a ward
                non_ward_opts = [(vid, vn) for vid, vn in village_options if not extract_ward(vn)]
                if d_dir:
                    # Deed specifies direction: match only portal option with same direction
                    for v_id, v_name in non_ward_opts:
                        v_dir = extract_direction(v_name)
                        if v_dir and v_dir == d_dir:
                            v_phonetic = cls.normalize_phonetic_name(v_name)
                            score = difflib.SequenceMatcher(None, d_phonetic, v_phonetic).ratio()
                            if score >= 0.80:
                                matched_dict[v_id] = v_name
                else:
                    # Deed has NO direction: prefer portal options with NO direction
                    base_opts = [(vid, vn) for vid, vn in non_ward_opts if not extract_direction(vn)]
                    target_opts = base_opts if base_opts else non_ward_opts
                    for v_id, v_name in target_opts:
                        v_phonetic = cls.normalize_phonetic_name(v_name)
                        score = difflib.SequenceMatcher(None, d_phonetic, v_phonetic).ratio()
                        if score >= 0.80:
                            matched_dict[v_id] = v_name

        return list(matched_dict.items())

    @classmethod
    def match_villages_with_dual_registry(
        cls,
        session: requests.Session,
        csrf_token: str,
        sro_id: str,
        deed_villages: List[str],
        log_callback=None
    ) -> Dict[str, Any]:
        """
        Tier 1 & Tier 3 Dual-Registry Resolver & Strict Audit Shield:
        1. Queries loadVillageCombo (Registration Registry).
        2. If any deed village has 0 matches, automatically queries loadRevenueVillageCombo (Revenue Registry).
        3. If any deed village remains unresolved (confidence < 0.80 across both registries):
           - DO NOT SILENTLY BYPASS.
           - Emits prominent CRITICAL AUDIT BLOCKER with top 3 candidate suggestions.
           - Flags audit blocker to halt false clean title opinions.
        """
        import difflib

        def log(msg):
            if log_callback: log_callback(msg)
            else: print(msg)

        def extract_ward(name: str) -> Optional[str]:
            tamil_ward_map = {"ஏஜி": "AG", "ஏ": "A", "பி": "B", "சி": "C", "டி": "D", "இ": "E", "எச்": "H", "கே": "K"}
            name_norm = str(name)
            for tm, en in tamil_ward_map.items():
                name_norm = name_norm.replace(tm, en)
            m = re.search(r'(?:\bward\b|வார்டு)\s*[-_]?\s*([a-zA-Z0-9]+)\b', name_norm, re.I)
            return m.group(1).upper() if m else None

        def extract_direction(name: str) -> Optional[str]:
            dir_map = {
                'north': 'NORTH', 'vadakku': 'NORTH', 'வடக்கு': 'NORTH',
                'south': 'SOUTH', 'therku': 'SOUTH', 'தெற்கு': 'SOUTH',
                'east': 'EAST', 'kizhakku': 'EAST', 'கிழக்கு': 'EAST',
                'west': 'WEST', 'merku': 'WEST', 'மேற்கு': 'WEST'
            }
            m = re.search(r'\b(north|south|east|west|vadakku|therku|kizhakku|merku|வடக்கு|தெற்கு|கிழக்கு|மேற்கு)\b', str(name), re.I)
            return dir_map.get(m.group(1).lower()) if m else None

        # 1. Query Registration Registry
        reg_options = cls.fetch_villages_for_sro(session, csrf_token, sro_id, is_revenue=False)
        matched_reg = cls.expand_and_match_villages(reg_options, deed_villages)
        
        matched_dict = {v_id: (v_name, "REGISTRATION") for v_id, v_name in matched_reg}

        # Check which deed villages were satisfied by registration options
        def is_deed_village_satisfied(dv: str, matched_list: List[Tuple[str, str]]) -> bool:
            d_ward = extract_ward(dv)
            d_dir = extract_direction(dv)
            dv_norm = cls.normalize_phonetic_name(dv)
            for _, mv_name in matched_list:
                m_ward = extract_ward(mv_name)
                m_dir = extract_direction(mv_name)
                if d_ward != m_ward:
                    continue
                if d_dir != m_dir:
                    continue
                mv_norm = cls.normalize_phonetic_name(mv_name)
                if difflib.SequenceMatcher(None, dv_norm, mv_norm).ratio() >= 0.70:
                    return True
            return False

        unmatched_deed_villages = [
            dv for dv in deed_villages 
            if dv and str(dv).strip() and not is_deed_village_satisfied(dv, matched_reg)
        ]

        rev_options = []
        if unmatched_deed_villages:
            log(f"      [⇄] Dual-Registry Fallback: Deed village(s) {unmatched_deed_villages} not in Registration dropdown. Querying Revenue registry (loadRevenueVillageCombo)...")
            rev_options = cls.fetch_villages_for_sro(session, csrf_token, sro_id, is_revenue=True)
            matched_rev = cls.expand_and_match_villages(rev_options, unmatched_deed_villages)
            for v_id, v_name in matched_rev:
                matched_dict[v_id] = (v_name, "REVENUE")

            # Re-evaluate unsatisfied after revenue lookup
            all_current_matched = [(vid, vinfo[0]) for vid, vinfo in matched_dict.items()]
            unmatched_deed_villages = [
                dv for dv in deed_villages 
                if dv and str(dv).strip() and not is_deed_village_satisfied(dv, all_current_matched)
            ]

        # TIER 3: The Strict Audit Shield (Zero Silent Bypassing)
        unresolved_details = []
        all_portal_options = reg_options + rev_options

        if unmatched_deed_villages:
            for bad_v in unmatched_deed_villages:
                bad_norm = cls.normalize_phonetic_name(bad_v)
                candidate_scores = []
                for v_id, v_name in all_portal_options:
                    v_norm = cls.normalize_phonetic_name(v_name)
                    score = difflib.SequenceMatcher(None, bad_norm, v_norm).ratio()
                    candidate_scores.append((score, v_name))
                candidate_scores.sort(key=lambda x: x[0], reverse=True)
                top_3 = candidate_scores[:3]

                log("\n" + "=" * 76)
                log("CRITICAL AUDIT BLOCKER: UNRESOLVED DEED VILLAGE")
                log("=" * 76)
                log(f"  Deed Village String: '{bad_v}'")
                log(f"  SRO ID: {sro_id}")
                log("  Dual-Registry Status: 0 matches in Registration (loadVillageCombo) & Revenue (loadRevenueVillageCombo)")
                log("  Top 3 Closest Candidate Suggestions:")
                for c_idx, (c_score, c_name) in enumerate(top_3, 1):
                    log(f"    {c_idx}. '{c_name}' (Phonetic Confidence: {c_score:.2f})")
                log("  ACTION REQUIRED: Pausing search track to prevent false clean title opinion.")
                log("=" * 76 + "\n")

                unresolved_details.append({
                    "deed_village": bad_v,
                    "sro_id": sro_id,
                    "confidence_score": top_3[0][0] if top_3 else 0.0,
                    "top_3_candidates": [c[1] for c in top_3]
                })

        return {
            "matched_villages": [(v_id, v_info[0]) for v_id, v_info in matched_dict.items()],
            "matched_details": [{"village_id": v_id, "village_name": v_info[0], "registry": v_info[1]} for v_id, v_info in matched_dict.items()],
            "unresolved_villages": unresolved_details,
            "has_blockers": len(unresolved_details) > 0,
            "total_options_available": len(all_portal_options)
        }

    # Portal "busy" pages that are delivered as a (valid-looking) PDF instead of a certificate.
    # Certificate print/download retries for transient portal errors ("Please try after sometime").
    PRINT_MAX_ATTEMPTS = CONST_PRINT_MAX
    TRANSIENT_BACKOFF_S = print_backoffs() or (0,)
    EC_TRANSIENT_HTML_RE = re.compile(r'(?:Please\s*try\s*after\s*some\s*time|try\s*again\s*later)', re.I)
    EC_ERROR_PAGE_RE = re.compile(r'(?:Please\s*try\s*after\s*some\s*time|HTML_CONTENT|try\s*again\s*later)', re.I)
    EC_ERROR_COUNT_RE = re.compile(r'No\.?\s*Of\s*Records\s*:+\s*([0-9]+)', re.I)
    EC_CERT_MARKER_RE = re.compile(r'(?:Encumbrance|வில்லங்க|Number\s*of\s*Entries|Document\s*No)', re.I)
    # TNREGINET daily cap page ("Maximum Limit of 100 request for 1 day has been exceeded").
    # It is NOT a zero-record answer: every portal call must stop and the run is PORTAL_DAILY_LIMIT.
    DAILY_LIMIT_RE = re.compile(r'Maximum\s*Limit\s*of\s*\d+\s*request', re.I)
    # Visible #incCaptcha text only. Do NOT run this against raw HTML: the page JS always
    # contains the string "Please Enter Valid Captcha" as client-side validation source.
    CAPTCHA_FAIL_RE = re.compile(r'(?:please\s*enter\s*valid\s*captcha|invalid\s*captcha|captcha\s*expired|captcha\s*mismatch|wrong\s*captcha)', re.I)
    COUNT_VALUE_RE = re.compile(
        r'name=["\']countNoRecords["\'][^>]*value=["\'](\d+)["\']'
        r'|value=["\'](\d+)["\'][^>]*name=["\']countNoRecords["\']', re.I)
    DEFAULT_MAX_RECORDS = overflow_threshold()  # 190

    @staticmethod
    def visible_captcha_error(html: str) -> Optional[str]:
        """Return the visible #incCaptcha text if the server filled it; ignore the JS source string."""
        soup = BeautifulSoup(html or "", "html.parser")
        el = soup.find(id="incCaptcha")
        if not el:
            return None
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        return text or None

    @classmethod
    def echoed_search_surveys(cls, html: str):
        """Survey rows the portal echoed in #multiAddSurveyReadOnly after a search ran.

        Official result pages and genuine nil pages both populate this table with the
        surveys that were submitted. The pre-search / bounced blank form does not
        (it may have an empty #multiAddSurvey editor table, which is ignored here).
        """
        soup = BeautifulSoup(html or "", "html.parser")
        table = soup.find("table", id="multiAddSurveyReadOnly")
        if not table:
            return []
        rows = []
        for tr in table.find_all("tr"):
            cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if not cols:
                continue
            if any(re.search(r"survey\s*no", c, re.I) for c in cols):
                continue
            if cols[0]:
                rows.append([cols[0], cols[1] if len(cols) > 1 else ""])
        return rows

    @classmethod
    def nil_search_evidence(cls, html: str) -> dict:
        """Structured evidence used to tell a verified nil from a failed search."""
        soup = BeautifulSoup(html or "", "html.parser")
        m = cls.COUNT_VALUE_RE.search(html or "")
        rec_count = int(m.group(1) or m.group(2)) if m else None
        doc = soup.find("table", id="DocPropertyDesc")
        data_rows = 0
        if doc:
            data_rows = max(0, len(doc.find_all("tr")) - 1)
        surveys = cls.echoed_search_surveys(html)
        captcha = cls.visible_captcha_error(html or "")
        daily = cls.is_daily_limit_page(html or "")
        return {
            "count_field_present": rec_count is not None,
            "portal_record_count": rec_count,
            "has_results_table": bool(doc) and data_rows > 0,
            "doc_property_desc_present": bool(doc),
            "doc_data_rows": data_rows,
            "surveys_echoed": surveys,
            "visible_captcha": bool(captcha),
            "daily_limit": bool(daily),
        }

    @classmethod
    def is_verified_nil_search_response(cls, html: str) -> bool:
        """True when the portal executed the search and reported zero records.

        Required evidence (all of):
        - countNoRecords is present and equals 0 (a missing count is never a nil)
        - no DocPropertyDesc data rows (a header-only table is still a nil)
        - no visible #incCaptcha error
        - not a daily-limit page
        - and either the submitted surveys were echoed in #multiAddSurveyReadOnly,
          or a DocPropertyDesc table is present (header-only empty table).

        Confirmed 30 Nov 2026: a live search of 173/2H in K-Abishekapuram for
        30-Jul-2019 to 20-May-2020 returned count 0, no DocPropertyDesc, and
        multiAddSurveyReadOnly listing 173/2H. The user checked the same query
        manually and found no registered documents. The 13 Nov HTML count of 98
        was a different query (8396 MASTER, surveys 71/2+94/1+95/1, village
        WARD -AJ / Piratiyur East, same dates).
        """
        ev = cls.nil_search_evidence(html)
        if not ev["count_field_present"] or ev["portal_record_count"] != 0:
            return False
        if ev["has_results_table"]:
            return False
        if ev["visible_captcha"] or ev["daily_limit"]:
            return False
        return bool(ev["surveys_echoed"]) or ev["doc_property_desc_present"]

    @classmethod
    def is_unrendered_search_response(cls, html: str) -> bool:
        """True when searchDocYearWise bounced back the blank EC form.

        Official result pages and genuine nil pages both leave sroName/dates/survey
        inputs empty, so blank form fields are not a failure signal. They differ
        as follows:

        - A real result page has a DocPropertyDesc table and a non-zero
          countNoRecords (pagebanner may still say "No items found.").
        - A genuine nil has countNoRecords present and equal to 0, no result
          rows, and the portal echoes the submitted surveys in
          #multiAddSurveyReadOnly (or returns a header-only DocPropertyDesc).
        - A bounced / unrendered form has the default count 0 or a missing
          count, no results table, and no echoed surveys. That is never a nil.
        """
        if cls.is_verified_nil_search_response(html):
            return False
        soup = BeautifulSoup(html or "", "html.parser")
        if soup.find("table", id="DocPropertyDesc"):
            return False
        m = cls.COUNT_VALUE_RE.search(html or "")
        rec_count = int(m.group(1) or m.group(2)) if m else None
        if rec_count not in (None, 0):
            return False
        # No results table, count missing or 0, and no echoed surveys: the POST did not execute.
        return True

    @classmethod
    def unrendered_search_result(cls) -> Dict[str, Any]:
        return {
            "success": False,
            "overflow": False,
            "split_needed": False,
            "nil": False,
            "transient": False,
            "unrendered": True,
            "session_rejected": False,
            "session_suspect": True,
            "error": "UNRENDERED_SEARCH: search POST returned a blank form, not a result page",
            "pdf_saved": None,
            "records": [],
            "pdf_status": "UNRENDERED_SEARCH",
            "portal_record_count": None,
            "count_field_present": False,
        }

    @classmethod
    def build_ec_search_url(cls, csrf_token: str, payload: List[Tuple[str, str]], is_ward_block: bool = False) -> str:
        """Build the search URL the way the portal JS does.

        searchDocDtlsYearWise() appends the serialized form to the query string and
        calls updateContainer(url, "", 'searchComponentSection') — an empty body.
        A 30 Nov 2026 validation search using this method on a known-positive
        window (8396 MASTER, 71/2+94/1+95/1, WARD -AJ, 30-Jul-2019 to 20-May-2020)
        returned countNoRecords=98 and a DocPropertyDesc table.
        """
        if is_ward_block:
            url = (
                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=searchWardBlockDetails"
                f"&screenId=8400001&divId=searchComponentSection&isWardBlockWise=true"
                f"&_csrf={csrf_token}"
            )
        else:
            url = (
                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=searchDocYearWise"
                f"&screenId=8400001&divId=searchComponentSection&isPlotFlatWise=false"
                f"&_csrf={csrf_token}"
            )
        pairs = [(k, "" if v is None else str(v)) for k, v in (payload or [])]
        qs = urlencode(pairs, doseq=True, encoding="utf-8")
        return url + (("&" + qs) if qs else "")

    EC_SEARCH_HEADERS = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
    }

    @classmethod
    def post_ec_search(cls, session, csrf_token: str, payload: List[Tuple[str, str]],
                       is_ward_block: bool = False, timeout: int = 45):
        """POST a search the way the official page does: fields on the query string, empty body."""
        headers = dict(cls.EC_SEARCH_HEADERS)
        headers["Referer"] = cls.EC_SEARCH_URL
        url = cls.build_ec_search_url(csrf_token, payload, is_ward_block=is_ward_block)
        return session.post(url, data=b"", headers=headers, verify=False, timeout=timeout)

    @classmethod
    def build_get_village_details_url(
        cls,
        csrf_token: str,
        sro_id: str,
        village_ids: List[str],
        start_date: str,
        end_date: str,
        is_revenue_village: bool = False,
    ) -> str:
        """URL for the official getVillageDetails prelude (params on the query string).

        searchDocDtlsYearWise() does `await getVillageDetails()` before the search POST.
        For registration (non-revenue) villages the JS leaves surveyNumber and
        subDivisionNumber at 0 and sends unique village ids as villageList (Array.toString).
        """
        unique: List[str] = []
        for v in village_ids or []:
            s = str(v or "").strip()
            if s and s not in unique:
                unique.append(s)
        # Keep comma/colon/hyphen unescaped to match the official JS string concat.
        def q(val: str) -> str:
            return quote(str(val), safe=",:-")

        return (
            f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=getVillageDetails"
            f"&screenId=8400001&villageList={q(','.join(unique))}"
            f"&sroId={q(sro_id or '0')}"
            f"&usrStartDt={q(start_date or '')}&usrEndDt={q(end_date or '')}"
            f"&isRevenueVillage={str(bool(is_revenue_village)).lower()}"
            f"&surveyNumber=0&subDivisionNumber=0"
            f"&_csrf={csrf_token}"
        )

    @classmethod
    def parse_village_details_response(cls, text: str) -> Dict[str, Any]:
        """Mirror getReadyStateHandlerVillageDetails. Never treat a rejection as nil.

        No `<#>` payload (or an empty second segment) => allowed, validVillage=1.
        A non-empty payload allows the search only when it contains
        'Data Availability Period for Village' (validVillage=2).
        """
        if cls.is_daily_limit_page(text or ""):
            return {"allowed": False, "daily_limit": True, "valid_village": None, "message": ""}
        parts = (text or "").split("<#>")
        mid = parts[1] if len(parts) > 1 else ""
        data = "".join(parts)
        if mid is not None and str(mid).strip():
            allowed = "Data Availability Period for Village" in data
            periods = parse_sro_availability(data)
            out = {
                "allowed": allowed,
                "daily_limit": False,
                "valid_village": "2",
                "message": re.sub(r"\s+", " ", data)[:300],
            }
            if periods.get("periods") or periods.get("search_period"):
                out["sro_periods"] = periods
            return out
        return {"allowed": True, "daily_limit": False, "valid_village": "1", "message": "", "sro_periods": {}}

    @classmethod
    def village_details_rejected_result(cls, message: str = "") -> Dict[str, Any]:
        return {
            "success": False,
            "overflow": False,
            "split_needed": False,
            "nil": False,
            "transient": False,
            "unrendered": False,
            "error": "VILLAGE_DETAILS_REJECTED: getVillageDetails did not allow the search",
            "pdf_saved": None,
            "records": [],
            "pdf_status": "VILLAGE_DETAILS_REJECTED",
            "portal_record_count": None,
            "count_field_present": False,
            "village_details_message": message or "",
        }

    @classmethod
    def post_get_village_details(
        cls,
        session,
        csrf_token: str,
        sro_id: str,
        village_ids: List[str],
        start_date: str,
        end_date: str,
        is_revenue_village: bool = False,
        timeout: int = 20,
    ):
        """POST getVillageDetails the way the official XHR does: query string, empty body."""
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": cls.EC_SEARCH_URL,
        }
        url = cls.build_get_village_details_url(
            csrf_token, sro_id, village_ids, start_date, end_date, is_revenue_village
        )
        return session.post(url, data=b"", headers=headers, verify=False, timeout=timeout)

    @classmethod
    def is_daily_limit_page(cls, text: Any) -> bool:
        if isinstance(text, (bytes, bytearray)):
            text = bytes(text[:200000]).decode("utf-8", errors="ignore")
        return bool(text) and bool(cls.DAILY_LIMIT_RE.search(str(text)))

    @classmethod
    def daily_limit_result(cls, where: str) -> Dict[str, Any]:
        return {"success": False, "overflow": False, "split_needed": False, "nil": False,
                "daily_limit": True, "transient": False, "pdf_saved": None, "records": [],
                "pdf_status": "PORTAL_DAILY_LIMIT", "portal_record_count": None, "count_field_present": False,
                "error": f"PORTAL_DAILY_LIMIT: 'Maximum Limit of 100 request' page at {where}"}

    @classmethod
    def health_get(cls, session=None, timeout: int = 15, log_callback=None) -> Dict[str, Any]:
        """Cheap GET of the portal origin before opening a search session."""
        import os
        if (os.environ.get("AI_LEGAL_EC_SKIP_HEALTH") or "").strip() in ("1", "true", "yes"):
            return {"ok": True, "status_code": 0, "skipped": True}
        from ec_constants import PORTAL_ORIGIN
        log = log_callback or (lambda m: None)
        sess = session
        if sess is None:
            sess = requests.Session()
        try:
            r = sess.get(PORTAL_ORIGIN + "/", timeout=timeout, verify=False)
            text = getattr(r, "text", "") or ""
            transient = "try after sometime" in text.lower()
            ok = 200 <= int(r.status_code) < 400 and not transient
            if transient:
                log("      [!] Portal health GET: 'try after sometime' (portal busy)")
            elif not ok:
                log(f"      [!] Portal health GET returned HTTP {r.status_code}")
            return {"ok": ok, "status_code": int(r.status_code), "transient": transient}
        except Exception as e:
            log(f"      [!] Portal health GET failed: {e}")
            return {"ok": False, "status_code": None, "error": str(e)}

    @classmethod
    def inspect_ec_pdf(cls, content: bytes) -> Dict[str, Any]:
        """
        Deterministically classifies downloaded bytes as an authentic EC certificate or not.
        Byte-level checks alone miss error pages because PDF text streams are compressed,
        so the text layer of the first pages is inspected.
        Returns {"authentic", "reason", "pages", "error_record_count"}.
        """
        info = {"authentic": False, "reason": "", "pages": 0, "error_record_count": None}
        if not content or not content.startswith(b'%PDF'):
            info["reason"] = "NOT_A_PDF"
            return info
        if b'HTML_CONTENT' in content or b'Please try after sometime' in content:
            info["reason"] = "PORTAL_ERROR_PAGE"
            return info
        try:
            import io
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(content))
            info["pages"] = len(reader.pages)
            text = " ".join((reader.pages[i].extract_text() or "") for i in range(min(2, len(reader.pages))))
        except Exception as e:
            info["reason"] = f"UNREADABLE_PDF: {e}"
            return info
        cnt = cls.EC_ERROR_COUNT_RE.search(text)
        if cls.EC_ERROR_PAGE_RE.search(text):
            info["reason"] = "PORTAL_ERROR_PAGE"
            if cnt:
                info["error_record_count"] = int(cnt.group(1))
            return info
        if info["pages"] == 0 or not text.strip():
            info["reason"] = "EMPTY_PDF"
            return info
        if not cls.EC_CERT_MARKER_RE.search(text):
            info["reason"] = "NOT_AN_EC_CERTIFICATE"
            return info
        info["authentic"] = True
        info["reason"] = "OK"
        return info

    @classmethod
    def execute_ec_search(
        cls,
        session: requests.Session,
        auth_token: str,
        csrf_token: str,
        captcha_code: str,
        sro_info: Dict[str, str],
        village_id: str = "",
        survey_no: str = "",
        subdivision_no: str = "",
        start_date: str = "",
        end_date: str = "",
        survey_items: Optional[List[Dict[str, str]]] = None,
        is_ward_block: bool = False,
        ward_no: str = "",
        block_no: str = "",
        output_pdf_path: str = "",
        base_form_fields: Optional[List[Tuple[str, str]]] = None,
        log_callback=None,
        max_records: Optional[int] = None,
        count_only: bool = False,
        print_attempts: Optional[int] = None,
        rejected_pdf_dir: str = "",
        request_hook=None,
        identify: bool = True,
        expected_count: Optional[int] = None,
        require_fresh_session: bool = False,
    ) -> Dict[str, Any]:
        """
        max_records: overflow threshold (count > max_records => split_needed, no PDF). Default 190. count_only=True returns right after the count is read.
        print_attempts: certificate print/download attempts (default PRINT_MAX_ATTEMPTS).
        Submits searchDocYearWise to TNREGINET for the given SRO, villages, and survey numbers.
        Detects if email submission prompt appears (triggering binary date halving),
        downloads real official PDF if Acknowledgement / dwnLoadPdf link is returned,
        or extracts table rows if rendered synchronously.
        """
        def log(m):
            if log_callback: log_callback(m)
            else: print(m)

        desc = f"SF={survey_no}/{subdivision_no}" if not survey_items else f"{len(survey_items)} survey items"
        if require_fresh_session and cls.session_search_count(session) > 0:
            log("      [!] Refusing window search: this session already had a search (SESSION_ALREADY_SEARCHED).")
            return cls.session_already_searched_result()
        log(f"[*] Querying EC: SRO={sro_info['sro_name']}, {desc}, Period={start_date} to {end_date}...")

        def update_or_add(lst, key, val):
            for i, (k, v) in enumerate(lst):
                if k == key:
                    lst[i] = (key, val)
                    return
            lst.append((key, val))

        # Dynamically harvest base_form_fields if not supplied (or switch to Ward/Block form if needed)
        has_wb_form = bool(
            base_form_fields
            and any(k == "isWardBlockWise" and str(v).lower() == "true" for k, v in base_form_fields)
        )
        if is_ward_block and not has_wb_form and csrf_token:
            try:
                wb_fields = cls.open_ward_block_search_form(session, csrf_token, log_callback=log)
                if wb_fields:
                    base_form_fields = wb_fields
            except PortalDailyLimitError:
                return cls.daily_limit_result("openBlockWardWiseSearch")
            except Exception as e_wb:
                log(f"      [!] Ward/Block form load notice: {e_wb}")

        if not base_form_fields:
            try:
                r_base = session.get(cls.EC_SEARCH_URL, verify=False, timeout=25)
                soup_b = BeautifulSoup(r_base.text, 'html.parser')
                ec_form = soup_b.find('form', {'id': 'EncumbranceCertificateForm'})
                if ec_form:
                    base_form_fields = []
                    for inp in ec_form.find_all(['input', 'select']):
                        nm = inp.get('name')
                        if not nm or nm in ['btn_SearchDoc', 'btn_ResetForm', 'btn_AddSurvey', 'btn_UpdateSurvey', 'submitPersonalDetail', 'btn_selectDoc']:
                            continue
                        vl = inp.get('value', '')
                        if inp.name == 'select':
                            opt = inp.find('option', selected=True)
                            vl = opt.get('value', '') if opt else ''
                        base_form_fields.append((nm, vl))
            except Exception:
                pass

        if base_form_fields:
            payload = [
                item for item in base_form_fields
                if item[0] not in [
                    'multi_cmb_Village', 'multi_SurveyNo', 'multi_SubDivisionNo',
                    'multi_cmb_Town', 'multi_cmb_Town_Id', 'multi_ward', 'multi_ward_id', 'multi_block',
                ]
            ]
        else:
            payload = [
                ('requestType', 'ApplicationRH'),
                ('actionVal', 'searchDocYearWise'),
                ('screenId', '8400001'),
                ('menuCode', '8400010'),
                ('documentNo', ''),
                ('browserDetails', 'None'),
                ('isRevenueVillage', 'false'),
                ('formId', 'EncumbranceCertificateForm'),
                ('showBookFlag', 'false'),
                ('showDateFlag', 'true'),
                ('divId', 'searchComponentSection'),
                ('applyOnline', 'false'),
                ('loggedInGuest', 'false'),
                ('authToken', auth_token),
                ('DOC_SEARCH', '1'),
                ('VILLAGE_SELECTION', 'false'),
                ('validVillage', '2'),
                ('countNoRecords', '0'),
                ('isECValid', 'N'),
                ('tmpltMstID', ''),
                ('previewFlagFrmCnfg', 'true'),
                ('landDocIndexId', ''),
                ('jsonString', ''),
                ('docCreateAppId', '8400001'),
                ('appTransId', '0'),
                ('backUrl', ''),
                ('templateIds', ''),
                ('multiVillageLimitEC', '3'),
            ]

        update_or_add(payload, 'requestType', 'ApplicationRH')
        update_or_add(payload, 'actionVal', 'searchDocYearWise')
        update_or_add(payload, 'screenId', '8400001')
        update_or_add(payload, 'divId', 'searchComponentSection')
        update_or_add(payload, 'isPlotFlatWise', 'false')
        update_or_add(payload, 'isRevenueVillage', 'false')
        update_or_add(payload, 'sroName', sro_info['sro_name'])
        update_or_add(payload, 'cmb_Zone', sro_info['zone_id'])
        update_or_add(payload, 'cmb_District', sro_info['district_id'])
        update_or_add(payload, 'cmb_SroName', sro_info['sro_id'])
        update_or_add(payload, 'hdnZone', sro_info['zone_id'])
        update_or_add(payload, 'hdnDistrict', sro_info['district_id'])
        update_or_add(payload, 'hdnSroName', sro_info['sro_id'])
        update_or_add(payload, 'txt_PeriodStartDt', start_date)
        update_or_add(payload, 'txt_PeriodEndDt', end_date)
        update_or_add(payload, 'txt_Captcha', captcha_code)
        update_or_add(payload, 'captcha_val', captcha_code)
        update_or_add(payload, '_csrf', csrf_token)

        # Multi survey items (up to 3 unique villages allowed by portal)
        effective_items: List[Dict[str, str]] = []
        if survey_items:
            for s_item in survey_items:
                effective_items.append({
                    "village_id": str(s_item.get('village_id', '') or ''),
                    "survey_no": str(s_item.get('survey_no', '') or ''),
                    "subdivision_no": str(s_item.get('subdivision_no', '') or ''),
                })
        else:
            effective_items.append({
                "village_id": str(village_id or ''),
                "survey_no": str(survey_no or ''),
                "subdivision_no": str(subdivision_no or ''),
            })

        for s_item in effective_items:
            payload.append(('multi_cmb_Village', s_item["village_id"]))
            payload.append(('multi_SurveyNo', s_item["survey_no"]))
            payload.append(('multi_SubDivisionNo', s_item["subdivision_no"]))

        if is_ward_block:
            eff_village_id = next((it["village_id"] for it in effective_items if it["village_id"]), str(village_id or ""))
            wb_res = cls.resolve_ward_block_codes(
                session=session,
                csrf_token=csrf_token,
                village_id=eff_village_id,
                ward_no=ward_no,
                block_no=block_no,
                log_callback=log,
            )
            if wb_res.get("daily_limit"):
                log("      [!] PORTAL DAILY LIMIT page during Ward/Block dropdown lookup. Stopping portal calls.")
                return cls.daily_limit_result("getTownDetails")
            if not wb_res.get("resolved"):
                reason = str(wb_res.get("reason") or "UNRESOLVED")
                log(f"      [!] Ward/Block dropdown resolution failed ({reason}) for village={eff_village_id}, ward='{ward_no}', block='{block_no}' (not treated as nil).")
                return cls.ward_block_unresolved_result(reason, transient=bool(wb_res.get("transient")))

            log(
                f"      [+] Resolved TNREGINET Ward/Block: Town='{wb_res.get('town_name')}' "
                f"(townId={wb_res.get('town_id')}, code={wb_res.get('town_code')}) | "
                f"Ward='{wb_res.get('ward_label')}' (code={wb_res.get('ward_code')}) | "
                f"Block={wb_res.get('block_code')}"
            )
            update_or_add(payload, 'actionVal', 'searchWardBlockDetails')
            update_or_add(payload, 'DOC_SEARCH', '4')
            update_or_add(payload, 'isWardBlockWise', 'true')
            update_or_add(payload, 'isPlotFlatWise', 'false')
            update_or_add(payload, 'selectedTownId', str(wb_res.get('town_id') or ''))
            if wb_res.get('district_code'):
                update_or_add(payload, 'selectedDistrictCode', str(wb_res['district_code']))
            if wb_res.get('taluk_code'):
                update_or_add(payload, 'selectedTalukCode', str(wb_res['taluk_code']))
            if wb_res.get('rev_dist') and wb_res.get('rev_dist') != '-1':
                update_or_add(payload, 'cmb_revenue_dist', str(wb_res['rev_dist']))
            if wb_res.get('taluk') and wb_res.get('taluk') != '-1':
                update_or_add(payload, 'cmb_taluk', str(wb_res['taluk']))
            # Match addMultipleSurvey(): grid hidden rows carry the resolved portal IDs/codes,
            # while the visible combos reset to -1 after adding to the grid.
            update_or_add(payload, 'cmb_reg_town_revenue', '-1')
            update_or_add(payload, 'cmb_ward_no_revenue', '-1')
            update_or_add(payload, 'cmb_block_revenue', '-1')
            for _ in effective_items:
                payload.append(('multi_cmb_Town', str(wb_res.get('town_id') or '')))
                payload.append(('multi_ward', str(wb_res.get('ward_code') or '')))
                payload.append(('multi_block', str(wb_res.get('block_code') or '')))

        # Official sequence: await getVillageDetails() before searchDocYearWise.
        village_ids: List[str] = []
        if survey_items:
            village_ids = [str(s.get("village_id") or "") for s in survey_items]
        elif village_id:
            village_ids = [str(village_id)]
        try:
            vd_resp = cls.post_get_village_details(
                session, csrf_token, sro_info.get("sro_id") or "", village_ids, start_date, end_date,
                is_revenue_village=False, timeout=20,
            )
            if request_hook:
                try:
                    request_hook("getVillageDetails")
                except Exception:
                    pass
        except (ConnectionResetError, requests.exceptions.RequestException, Exception) as e_vd:
            log(f"      [!] getVillageDetails network error (not treated as nil): {e_vd}")
            return cls.village_details_rejected_result(str(e_vd))
        if cls.is_daily_limit_page(getattr(vd_resp, "text", "") or ""):
            log("      [!] PORTAL DAILY LIMIT page on getVillageDetails. Stopping portal calls.")
            return cls.daily_limit_result("getVillageDetails")
        vd = cls.parse_village_details_response(getattr(vd_resp, "text", "") or "")
        sro_periods = vd.get("sro_periods") or {}
        if sro_periods.get("periods"):
            try:
                persist_sro_periods(
                    sro_periods,
                    district=(sro_info or {}).get("district") or (sro_info or {}).get("district_name") or "",
                    village=(sro_info or {}).get("village") or sro_periods.get("village") or "",
                    source_run=os.path.basename(os.path.dirname(output_pdf_path)) if output_pdf_path else "",
                    source="getVillageDetails",
                )
            except Exception:
                pass
        if not vd.get("allowed"):
            log("      [!] getVillageDetails did not allow the search (not a nil result).")
            return cls.village_details_rejected_result(vd.get("message") or "")
        if vd.get("valid_village"):
            update_or_add(payload, "validVillage", vd["valid_village"])

        resp = None
        for attempt in range(1, 4):
            try:
                # Fields go on the query string (official JS); do not log the URL (csrf/captcha).
                resp = cls.post_ec_search(session, csrf_token, payload, is_ward_block=is_ward_block, timeout=45)
                break
            except (ConnectionResetError, requests.exceptions.RequestException, Exception) as e_post:
                log(f"      [!] searchDocYearWise network error (attempt {attempt}/3): {e_post}")
                if attempt < 3:
                    backoff = 2 * attempt
                    log(f"      [⇄] Retrying search query in {backoff}s...")
                    time.sleep(backoff)
                else:
                    raise

        if request_hook:
            try:
                request_hook("search")
            except Exception:
                pass
        cls.mark_session_search(session)
        if output_pdf_path:
            with open(output_pdf_path + ".search_resp.html", "w", encoding="utf-8") as f:
                f.write(resp.text)

        if cls.is_daily_limit_page(resp.text):
            log("      [!] PORTAL DAILY LIMIT page ('Maximum Limit of 100 request') on search step. Stopping portal calls.")
            return cls.daily_limit_result("searchDocYearWise")

        # 1. Parse authoritative record count from TNREGINET form field
        count_match = cls.COUNT_VALUE_RE.search(resp.text or "")
        rec_count = int(count_match.group(1) or count_match.group(2)) if count_match else 0
        count_field_present = bool(count_match)
        # 2. Check if table rows are actually rendered
        soup_resp = BeautifulSoup(resp.text, 'html.parser')
        doc_table = soup_resp.find('table', id='DocPropertyDesc')
        has_table_rows = bool(doc_table and len(doc_table.find_all('tr')) > 1)
        has_items_banner = "items found" in resp.text and "0 items found" not in resp.text and "No items found" not in resp.text
        has_results = has_table_rows or has_items_banner
        # 2b. Transient portal error on the search step itself (no authoritative count rendered)
        if not count_field_present and not has_results and cls.EC_TRANSIENT_HTML_RE.search(resp.text or ""):
            log(f"      [!] Portal transient error on search step ('try after sometime'); no countNoRecords rendered.")
            return {
                "success": False,
                "overflow": False,
                "split_needed": False,
                "nil": False,
                "transient": True,
                "error": "Portal transient error on search step",
                "pdf_saved": None,
                "records": [],
                "pdf_status": "PORTAL_TRANSIENT_ERROR",
                "portal_record_count": None,
                "count_field_present": False
            }
        # 2c. Captcha / session rejected — only a visible #incCaptcha message, never the JS source string.
        captcha_msg = cls.visible_captcha_error(resp.text or "")
        if captcha_msg and not has_results:
            log(f"      [!] Portal rejected the captcha / session on the search step (SESSION_REJECTED): {captcha_msg}")
            return {"success": False, "overflow": False, "split_needed": False, "nil": False, "transient": False,
                    "session_rejected": True, "error": "SESSION_REJECTED: captcha/session not accepted",
                    "pdf_saved": None, "records": [], "pdf_status": "SESSION_REJECTED",
                    "portal_record_count": None, "count_field_present": False}
        # 2d. Bounced / unrendered form (no results table, no echoed surveys). Never a nil.
        if cls.is_unrendered_search_response(resp.text or ""):
            log("      [!] Search POST returned a blank EC form (UNRENDERED_SEARCH); not a zero-record result.")
            return cls.unrendered_search_result()
        # 3. Universal Overflow Evaluation (HTML countNoRecords / explicit overflow prompt only)
        is_overflow = False
        if max_records is None:
            if rec_count > cls.DEFAULT_MAX_RECORDS:
                is_overflow = True
        elif rec_count > int(max_records):
            is_overflow = True
        if not is_overflow and ECDateSplitter.is_overflow_message(resp.text):
            is_overflow = True
        if is_overflow:
            _thr = cls.DEFAULT_MAX_RECORDS if max_records is None else int(max_records)
            log(f"      [!] Alert: Query returned {rec_count or '>' + str(_thr)} records, exceeding the {_thr}-record threshold.")
            log(f"      [⇄] Triggering Adaptive Binary Date Halving...")
            return {
                "success": False,
                "overflow": True,
                "split_needed": True,
                "error": f"Portal overflow ({rec_count} records) - date halving required",
                "pdf_status": "OVERFLOW",
                "portal_record_count": rec_count,
                "count_field_present": count_field_present,
                "sro_periods": sro_periods,
            }
        nil_evidence = cls.nil_search_evidence(resp.text or "")
        if count_only:
            is_nil = cls.is_verified_nil_search_response(resp.text or "") or (
                count_field_present and rec_count == 0 and not has_results
                and (nil_evidence["surveys_echoed"] or nil_evidence["doc_property_desc_present"])
            )
            return {"success": count_field_present, "count_only": True, "overflow": False, "split_needed": False,
                    "nil": is_nil, "pdf_saved": None, "records": [],
                    "pdf_status": "COUNT_ONLY" if count_field_present else "COUNT_NOT_RENDERED",
                    "session_suspect": not count_field_present and not has_results,
                    "portal_record_count": rec_count if count_field_present else None,
                    "count_field_present": count_field_present,
                    "nil_evidence": nil_evidence,
                    # For experiment print-only (A then B then print) — not logged raw.
                    "search_html": resp.text or "",
                    "search_payload": list(payload),
                    "sro_periods": sro_periods,
                    }
        if not has_results and count_field_present and rec_count == 0 and (
            cls.is_verified_nil_search_response(resp.text or "")
            or nil_evidence["surveys_echoed"]
            or nil_evidence["doc_property_desc_present"]
        ):
            log(f"      [i] Nil encumbrance: No documents registered during search period ({start_date} to {end_date}).")
            return {
                "success": True,
                "overflow": False,
                "split_needed": False,
                "nil": True,
                "entries_found": 0,
                "pdf_saved": None,
                "records": [],
                "pdf_status": "NIL",
                "session_suspect": False,
                "portal_record_count": rec_count,
                "count_field_present": True,
                "nil_evidence": nil_evidence,
                "sro_periods": sro_periods,
            }

        identify_count = rec_count if expected_count is None else expected_count
        if expected_count is not None and rec_count is not None and expected_count != rec_count:
            log(f"      [!] Phase-2 HTML count {rec_count} != Phase-1 count {expected_count}; "
                f"identity will use the Phase-1 count.")

        # 3. Trigger official PDF generation (mirror printEC(): serialize search
        #    payload + result-state fields, POST body, AJAX headers, template 8400004).
        pdf_downloaded_path = None
        pdf_status = "NOT_GENERATED"
        pdf_inspection: Dict[str, Any] = {}
        identity_info: Dict[str, Any] = {}
        n_print = int(print_attempts) if print_attempts else cls.PRINT_MAX_ATTEMPTS
        backoffs = print_backoffs()
        print_payload, print_meta = build_print_payload(payload, resp.text or "", is_ward_block=is_ward_block)
        log(
            f"      [i] Print payload dates={print_meta.get('txt_PeriodStartDt') or ''}.."
            f"{print_meta.get('txt_PeriodEndDt') or ''} countNoRecords={print_meta.get('count_no_records')!s} "
            f"appTransId_usable={not print_meta.get('missing_app_trans_id')}"
        )
        if print_meta.get("missing_app_trans_id"):
            log("      [!] Search result had no usable appTransId; a browser print would have sent the id assigned on the result page.")
        for p_attempt in range(1, n_print + 1):
            try:
                headers = print_ajax_headers(cls.EC_SEARCH_URL)
                print_url = build_print_url(cls.BASE_URL, csrf_token)
                if request_hook:
                    try:
                        request_hook("print")
                    except Exception:
                        pass
                p_resp = session.post(print_url, data=print_payload, headers=headers, verify=False, timeout=120)
                if cls.is_daily_limit_page(getattr(p_resp, "text", "")):
                    log("      [!] PORTAL DAILY LIMIT page on certificate print step. Stopping portal calls.")
                    out = cls.daily_limit_result("directPrintDwnLoad")
                    out["portal_record_count"] = rec_count
                    out["count_field_present"] = count_field_present
                    out["print_meta"] = print_meta
                    return out

                # Two-step print: save sanitized step-1 HTML, classify, then follow
                # dwnLoadPdf only when step-1 is not a clear portal error page.
                # Do not fall back to template 8400003: printEC() never does.
                from ec_print_download import (
                    ACK_COUNT_MISMATCH,
                    ACK_MISSING,
                    PORTAL_ERROR_AT_DOWNLOAD,
                    PORTAL_ERROR_AT_GENERATE,
                    build_download_url,
                    classify_step1_html,
                    counts_disagree,
                    is_acknowledgement_html,
                    is_portal_error_html,
                    parse_download_link,
                    parse_generated_record_count,
                    save_download_href_pattern,
                    save_sanitized_html,
                    step1_debug_paths,
                    sanitize_html,
                )
                step_html = p_resp.text or ""
                step_bytes = bytes(getattr(p_resp, "content", b"") or b"")
                debug_paths = step1_debug_paths(output_pdf_path or "", rejected_pdf_dir or "", p_attempt)
                if debug_paths.get("html"):
                    save_sanitized_html(debug_paths["html"], step_html)

                kind = classify_step1_html(step_html)
                link = parse_download_link(step_html)
                pdf_url = ""
                if link and link.get("href"):
                    pdf_url = build_download_url(link["href"], cls.BASE_URL)
                    if debug_paths.get("href"):
                        save_download_href_pattern(debug_paths["href"], link, pdf_url)

                if kind == PORTAL_ERROR_AT_GENERATE:
                    pdf_status = PORTAL_ERROR_AT_GENERATE
                    log(f"      [!] Portal error at certificate generate (attempt {p_attempt}/{n_print}). Not following a download link.")
                    if p_attempt < n_print:
                        if backoffs:
                            time.sleep(backoffs[min(p_attempt - 1, len(backoffs) - 1)])
                        continue
                    break

                if is_acknowledgement_html(step_html):
                    log("      [✓] Acknowledgement received from TNREGINET: Official Government EC PDF ready.")
                elif kind == "LINK_WITHOUT_ACK_PHRASE":
                    log("      [i] Print response has a dwnLoadPdf link but not the official acknowledgement phrase; following the link.")

                # Abort before download if the generate page (or available info) shows a
                # record count that is not this window's count — saves a wasted hit.
                ack_count = parse_generated_record_count(step_html)
                window_count = expected_count if expected_count is not None else rec_count
                print_meta = dict(print_meta or {})
                print_meta["ack_record_count"] = ack_count
                if counts_disagree(ack_count, window_count):
                    pdf_status = ACK_COUNT_MISMATCH
                    log(
                        f"      [!] Generate page count {ack_count} does not match window count "
                        f"{window_count}. Aborting this window without downloading "
                        f"(ACK_COUNT_MISMATCH)."
                    )
                    break

                if step_bytes.startswith(b"%PDF"):
                    content = step_bytes
                    pdf_inspection = cls.inspect_ec_pdf(content)
                    if pdf_inspection.get("authentic") and output_pdf_path:
                        with open(output_pdf_path, "wb") as pf:
                            pf.write(content)
                        pdf_downloaded_path = output_pdf_path
                        pdf_status = "CERTIFIED"
                        log(f"      [✓] directPrintDwnLoad returned the certificate body ({len(content)} bytes) -> {output_pdf_path}")
                        break
                    pdf_status = "PORTAL_TRANSIENT_ERROR" if pdf_inspection.get("reason") == "PORTAL_ERROR_PAGE" else "ERROR_PAGE"
                    log(f"      [!] directPrintDwnLoad returned a non-certificate PDF body ({pdf_inspection.get('reason')}).")
                    if p_attempt < n_print:
                        if backoffs:
                            time.sleep(backoffs[min(p_attempt - 1, len(backoffs) - 1)])
                        continue
                    break

                if not pdf_url:
                    pdf_status = ACK_MISSING
                    log(f"      [!] directPrintDwnLoad returned no acknowledgement and no dwnLoadPdf link (attempt {p_attempt}/{n_print}).")
                    if p_attempt < n_print:
                        if backoffs:
                            time.sleep(backoffs[min(p_attempt - 1, len(backoffs) - 1)])
                        continue
                    break

                if request_hook:
                    try:
                        request_hook("download")
                    except Exception:
                        pass
                dl_headers = {"Referer": cls.EC_SEARCH_URL}
                if (link or {}).get("method", "GET").upper() == "POST":
                    dl_resp = session.post(pdf_url, headers=dl_headers, verify=False, timeout=120)
                else:
                    dl_resp = session.get(pdf_url, headers=dl_headers, verify=False, timeout=120)
                content = bytes(getattr(dl_resp, "content", b"") or b"")
                if not content.startswith(b"%PDF") and cls.is_daily_limit_page(content):
                    log("      [!] PORTAL DAILY LIMIT page on PDF download step. Stopping portal calls.")
                    out = cls.daily_limit_result("dwnLoadPdf")
                    out["portal_record_count"] = rec_count
                    out["count_field_present"] = count_field_present
                    return out

                download_html = ""
                if not content.startswith(b"%PDF"):
                    download_html = content.decode("utf-8", errors="ignore")

                pdf_inspection = cls.inspect_ec_pdf(content)
                if pdf_inspection.get("authentic") and output_pdf_path:
                    with open(output_pdf_path, 'wb') as pf:
                        pf.write(content)
                    if identify:
                        try:
                            from ec_pdf_identity import identify_ec_pdf
                            villages = []
                            surveys = []
                            if survey_items:
                                villages = [str(s.get("village_name") or s.get("village_id") or "") for s in survey_items]
                                surveys = [
                                    f"{s.get('survey_no','')}/{s.get('subdivision_no','')}".rstrip("/")
                                    for s in survey_items
                                ]
                            identity_info = identify_ec_pdf(
                                output_pdf_path,
                                sro_name=sro_info.get("sro_name") or "",
                                villages=villages,
                                surveys=surveys,
                                date_start=start_date,
                                date_end=end_date,
                                portal_count=identify_count,
                            )
                        except Exception as e_id:
                            identity_info = {"ok": False, "reason": f"IDENTITY_CHECK_FAILED: {e_id}", "mismatches": ["CHECK_FAILED"]}
                        if not identity_info.get("ok"):
                            log(f"      [!] Downloaded PDF failed identity check ({identity_info.get('reason')}). Not kept as certified.")
                            rej_dir = rejected_pdf_dir or (os.path.dirname(output_pdf_path) if output_pdf_path else "")
                            if rej_dir:
                                os.makedirs(rej_dir, exist_ok=True)
                                rej = os.path.join(rej_dir, os.path.basename(output_pdf_path) + ".identity_fail.pdf")
                                try:
                                    os.replace(output_pdf_path, rej)
                                except OSError:
                                    with open(rej, "wb") as rf:
                                        rf.write(content)
                            pdf_status = "IDENTITY_MISMATCH"
                            pdf_downloaded_path = None
                            if p_attempt < n_print:
                                if backoffs:
                                    time.sleep(backoffs[min(p_attempt - 1, len(backoffs) - 1)])
                                continue
                            break
                    pdf_downloaded_path = output_pdf_path
                    pdf_status = "CERTIFIED"
                    log(f"      [✓] Successfully downloaded raw government EC PDF ({len(content)} bytes, {pdf_inspection.get('pages')} pages) -> {output_pdf_path}")
                    break

                if (not content.startswith(b"%PDF") and is_portal_error_html(download_html)) or pdf_inspection.get("reason") == "PORTAL_ERROR_PAGE":
                    pdf_status = PORTAL_ERROR_AT_DOWNLOAD
                else:
                    pdf_status = "PORTAL_TRANSIENT_ERROR" if pdf_inspection.get("reason") == "PORTAL_ERROR_PAGE" else "ERROR_PAGE"
                err_cnt = pdf_inspection.get("error_record_count")
                rej_dir = rejected_pdf_dir or (os.path.dirname(output_pdf_path) if output_pdf_path else "")
                if rej_dir and content:
                    os.makedirs(rej_dir, exist_ok=True)
                    if content.startswith(b"%PDF"):
                        rej = os.path.join(rej_dir, os.path.basename(output_pdf_path or "print") + f".reject_{p_attempt}.pdf")
                        with open(rej, "wb") as rf:
                            rf.write(content)
                    else:
                        rej = os.path.join(rej_dir, os.path.basename(output_pdf_path or "print") + f".reject_{p_attempt}.html")
                        with open(rej, "w", encoding="utf-8") as rf:
                            rf.write(sanitize_html(download_html))
                    log(f"      [i] Rejected print bytes saved under _debug ({len(content)} bytes).")
                window_count = expected_count if expected_count is not None else rec_count
                if counts_disagree(err_cnt, window_count):
                    pdf_status = ACK_COUNT_MISMATCH
                    log(
                        f"      [!] Portal returned a non-certificate at download ({pdf_status}, "
                        f"{pdf_inspection.get('reason')}, {len(content)} bytes, error-page text says "
                        f"{err_cnt} records, window/HTML count={window_count}). Not saved as an EC. "
                        f"Aborting this window without another download (ACK_COUNT_MISMATCH)."
                    )
                    break
                log(f"      [!] Portal returned a non-certificate at download ({pdf_status}, {pdf_inspection.get('reason')}, {len(content)} bytes"
                    f"{', error-page text says ' + str(err_cnt) + ' records (HTML count=' + str(rec_count) + ')' if err_cnt is not None else ''}). "
                    f"Not saved as an EC. Retrying same window (attempt {p_attempt}/{n_print}).")
                if p_attempt < n_print:
                    if backoffs:
                        time.sleep(backoffs[min(p_attempt - 1, len(backoffs) - 1)])
                    continue
                break

            except (ConnectionResetError, requests.exceptions.RequestException, Exception) as e_print:
                log(f"      [!] directPrintDwnLoad network notice (attempt {p_attempt}/{n_print}): {e_print}")
                if p_attempt < n_print:
                    time.sleep(2 * p_attempt)
                else:
                    log(f"      [!] directPrintDwnLoad ended: {e_print}")

        # 4. Helper to parse records from HTML soup
        def _extract_page_records(soup_obj):
            recs = []
            for t in soup_obj.find_all('table'):
                rows = t.find_all('tr')
                if not rows: continue
                hdr = [c.get_text(strip=True).lower() for c in rows[0].find_all(['th', 'td'])]
                if any('document no' in h for h in hdr):
                    for r in rows[1:]:
                        cols = [c.get_text(strip=True) for c in r.find_all(['th', 'td'])]
                        if len(cols) >= 6:
                            doc_raw = cols[0]
                            nums = re.findall(r'\d+', doc_raw)
                            doc_no = nums[-2] if len(nums) >= 2 else doc_raw
                            year = nums[-1] if len(nums) >= 2 else ""
                            recs.append({
                                "doc_raw": doc_raw,
                                "doc_no": doc_no,
                                "year": year,
                                "sro_name": cols[1],
                                "district": cols[2],
                                "village": cols[3],
                                "survey_no": cols[4],
                                "property_type": cols[5]
                            })
            return recs

        all_records = []
        soup1 = BeautifulSoup(resp.text, 'html.parser')
        all_records.extend(_extract_page_records(soup1))

        # Check for pagination links
        pag_links = []
        for a in soup1.find_all('a'):
            href = a.get('href', '')
            if 'd-' in href and '-p=' in href and href not in [l[0] for l in pag_links]:
                txt = a.get_text(strip=True)
                if txt.isdigit():
                    pag_links.append((href, int(txt)))

        pag_links.sort(key=lambda x: x[1])
        if pag_links:
            log(f"      [+] Fetching {len(pag_links)} additional pagination pages from portal...")
            for href, p_num in pag_links:
                full_p_url = "https://tnreginet.gov.in" + href if href.startswith('/') else href
                try:
                    r_p = session.get(full_p_url, verify=False, timeout=20)
                    soup_p = BeautifulSoup(r_p.text, 'html.parser')
                    p_recs = _extract_page_records(soup_p)
                    all_records.extend(p_recs)
                except Exception as e_p:
                    log(f"      [!] Page {p_num} retrieval notice: {e_p}")

        log(f"      [✓] Retrieved {len(all_records)} official encumbrance records from TNREGINET for {start_date} to {end_date}!")

        # Save discovery records to JSON
        records_json_path = output_pdf_path.replace('.pdf', '_records.json') if output_pdf_path else None
        if records_json_path:
            with open(records_json_path, 'w', encoding='utf-8') as f:
                json.dump(all_records, f, indent=2, ensure_ascii=False)

        _PRINT_FAIL = (
            "PORTAL_TRANSIENT_ERROR", "ERROR_PAGE", "PRINT_FAILED", "IDENTITY_MISMATCH",
            "ACK_MISSING", "PORTAL_ERROR_AT_GENERATE", "PORTAL_ERROR_AT_DOWNLOAD",
            "NOT_A_PDF", "NOT_GENERATED",
            "ACK_COUNT_MISMATCH", "SESSION_ALREADY_SEARCHED",
        )
        if pdf_status in _PRINT_FAIL:
            return {
                "success": False,
                "overflow": False,
                "split_needed": False,
                "nil": False,
                "transient": pdf_status not in ("ACK_COUNT_MISMATCH", "SESSION_ALREADY_SEARCHED", "IDENTITY_MISMATCH"),
                "error": f"Certificate print failed after {n_print} attempt(s) ({pdf_status})",
                "entries_found": len(all_records),
                "records": all_records,
                "records_json": records_json_path,
                "pdf_saved": None,
                "pdf_status": pdf_status,
                "pdf_inspection": pdf_inspection,
                "identity": identity_info,
                "print_meta": print_meta,
                "portal_record_count": rec_count,
                "count_field_present": count_field_present
            }
        return {
            "success": True,
            "overflow": False,
            "split_needed": False,
            "nil": False,
            "entries_found": len(all_records),
            "records": all_records,
            "records_json": records_json_path,
            "pdf_saved": pdf_downloaded_path,
            "pdf_status": pdf_status,
            "pdf_inspection": pdf_inspection,
            "identity": identity_info,
            "print_meta": print_meta,
            "portal_record_count": rec_count,
            "count_field_present": count_field_present,
            "sro_periods": sro_periods,
        }

    @classmethod
    def execute_ec_search_with_halving(
        cls,
        session: requests.Session,
        auth_token: str,
        csrf_token: str,
        captcha_code: str,
        sro_info: Dict[str, str],
        village_id: str = "",
        survey_no: str = "",
        subdivision_no: str = "",
        start_date: str = "",
        end_date: str = "",
        survey_items: Optional[List[Dict[str, str]]] = None,
        is_ward_block: bool = False,
        ward_no: str = "",
        block_no: str = "",
        output_pdf_path: str = "",
        base_form_fields: Optional[List[Tuple[str, str]]] = None,
        log_callback=None
    ) -> Dict[str, Any]:
        """
        Executes EC search with recursive adaptive binary date halving.
        If the date window exceeds the synchronous portal capacity (prompting for email submission),
        the interval is recursively split in half, each half is downloaded, and the raw PDFs
        are merged chronologically using pypdf.PdfWriter into output_pdf_path.
        """
        def log(m):
            if log_callback: log_callback(m)
            else: print(m)

        # Attempt search on current window
        res = cls.execute_ec_search(
            session=session,
            auth_token=auth_token,
            csrf_token=csrf_token,
            captcha_code=captcha_code,
            sro_info=sro_info,
            village_id=village_id,
            survey_no=survey_no,
            subdivision_no=subdivision_no,
            start_date=start_date,
            end_date=end_date,
            survey_items=survey_items,
            is_ward_block=is_ward_block,
            ward_no=ward_no,
            block_no=block_no,
            output_pdf_path=output_pdf_path,
            base_form_fields=base_form_fields,
            log_callback=log_callback
        )

        if not res.get("split_needed") and not res.get("overflow"):
            return res

        log(f"[*] Overflow / Email prompt encountered for {start_date} to {end_date}. Halving date interval...")
        (left_start, left_end), (right_start, right_end) = ECDateSplitter.split_interval(start_date, end_date)
        log(f"[*] Left half: {left_start} to {left_end}; Right half: {right_start} to {right_end}")

        import pypdf

        left_pdf = output_pdf_path.replace(".pdf", f"_{left_start}_{left_end}.pdf") if output_pdf_path else ""
        right_pdf = output_pdf_path.replace(".pdf", f"_{right_start}_{right_end}.pdf") if output_pdf_path else ""

        left_res = cls.execute_ec_search_with_halving(
            session=session,
            auth_token=auth_token,
            csrf_token=csrf_token,
            captcha_code=captcha_code,
            sro_info=sro_info,
            village_id=village_id,
            survey_no=survey_no,
            subdivision_no=subdivision_no,
            start_date=left_start,
            end_date=left_end,
            survey_items=survey_items,
            is_ward_block=is_ward_block,
            ward_no=ward_no,
            block_no=block_no,
            output_pdf_path=left_pdf,
            base_form_fields=base_form_fields,
            log_callback=log_callback
        )

        right_res = cls.execute_ec_search_with_halving(
            session=session,
            auth_token=auth_token,
            csrf_token=csrf_token,
            captcha_code=captcha_code,
            sro_info=sro_info,
            village_id=village_id,
            survey_no=survey_no,
            subdivision_no=subdivision_no,
            start_date=right_start,
            end_date=right_end,
            survey_items=survey_items,
            is_ward_block=is_ward_block,
            ward_no=ward_no,
            block_no=block_no,
            output_pdf_path=right_pdf,
            base_form_fields=base_form_fields,
            log_callback=log_callback
        )

        combined_records = (left_res.get("records") or []) + (right_res.get("records") or [])
        pdf_files_to_merge = []
        for p in [left_res.get("pdf_saved"), right_res.get("pdf_saved")]:
            if p and os.path.exists(p) and os.path.getsize(p) > 1000:
                pdf_files_to_merge.append(p)

        merged_pdf = None
        if output_pdf_path:
            if len(pdf_files_to_merge) == 1:
                import shutil
                shutil.copyfile(pdf_files_to_merge[0], output_pdf_path)
                merged_pdf = output_pdf_path
            elif len(pdf_files_to_merge) > 1:
                writer = pypdf.PdfWriter()
                for pf in pdf_files_to_merge:
                    writer.append(pf)
                with open(output_pdf_path, "wb") as f_out:
                    writer.write(f_out)
                writer.close()
                merged_pdf = output_pdf_path
                log(f"[✓] Merged {len(pdf_files_to_merge)} chunk PDFs period-wise into: {output_pdf_path}")

            # Clean up intermediate chunk files if they differ from output_pdf_path
            for pf in pdf_files_to_merge:
                if pf != output_pdf_path and os.path.exists(pf):
                    try: os.remove(pf)
                    except OSError: pass

        return {
            "success": True,
            "overflow": False,
            "split_needed": False,
            "nil": len(combined_records) == 0 and not merged_pdf,
            "entries_found": len(combined_records),
            "records": combined_records,
            "pdf_saved": merged_pdf
        }
