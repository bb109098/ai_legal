"""
engine_a_core.py - Core Engine A: Target Document Particulars Ingestion
========================================================================
Standalone, robust extraction engine for TNREGINET Target Documents.
- Live TNREGINET searchDocPropertyDtls query with automated captcha solving.
- Exhaustive parsing of government portal response (all schedules, villages, survey numbers, property types).
- Bilingual Tamil/English deed PDF parsing (parties, boundaries, extents, PR references).
- Ground truth verification & audit logging without hallucinated placeholders.
"""

import os
import sys
import re
import json
import time
import datetime
import warnings
from typing import Dict, List, Any, Optional, Tuple
import requests
import urllib3
from bs4 import BeautifulSoup
import pypdf

warnings.filterwarnings('ignore')
urllib3.disable_warnings()

_EB = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "engine_b"))
if _EB not in sys.path:
    sys.path.insert(0, _EB)

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


class EngineACore:
    """Standalone Target Document Extractor for Engine A."""

    BASE_URL = "https://tnreginet.gov.in/portal/webHP"
    DOC_SEARCH_URL = (
        "https://tnreginet.gov.in/portal/webHP?"
        "requestType=ApplicationRH&actionVal=openDocumentSearch"
        "&screenId=8400001&scenarioId=1&menuCode=8400008&auditUSFlag=true&UserLocaleID=en"
    )
    CAPTCHA_URL = "https://tnreginet.gov.in/portal/SimpleCaptcha"
    # TNREGINET daily cap page. Process-wide: once seen, every later portal call is skipped
    # (Engine A, PR lineage and Engine B), and the run is marked PORTAL_DAILY_LIMIT.
    DAILY_LIMIT_RE = re.compile(r'Maximum\s*Limit\s*of\s*\d+\s*request', re.I)
    DAILY_LIMIT_HIT = False

    @classmethod
    def is_daily_limit_page(cls, text) -> bool:
        if isinstance(text, (bytes, bytearray)):
            text = bytes(text[:200000]).decode("utf-8", errors="ignore")
        return bool(text) and bool(cls.DAILY_LIMIT_RE.search(str(text)))

    @classmethod
    def mark_daily_limit(cls) -> None:
        cls.DAILY_LIMIT_HIT = True

    @classmethod
    def create_session(cls) -> Tuple[requests.Session, str]:
        """Initializes a new session and extracts the CSRF token from the document search page."""
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9,ta;q=0.8',
            'X-Requested-With': 'XMLHttpRequest'
        })
        resp = session.get(cls.DOC_SEARCH_URL, verify=False, timeout=20)
        csrf_m = re.search(r"var\s+csrf\s*=\s*['\"]([a-f0-9\-]+)['\"]", resp.text)
        csrf = csrf_m.group(1) if csrf_m else ""
        return session, csrf

    @classmethod
    def solve_captcha(cls, session: requests.Session, csrf: str, max_attempts: int = 10, log_callback=None) -> Optional[str]:
        """Solve the official captcha via the shared auto/ocr/manual loop.

        Tests may patch this method. The RapidOCR implementation remains the
        ImportError fallback and the single-shot OCR function inside the loop.
        """
        try:
            from ec_captcha import solve_and_verify_session_captcha
            return solve_and_verify_session_captcha(session, csrf, log_callback=log_callback)
        except ImportError:
            pass
        try:
            from rapidocr_onnxruntime import RapidOCR
            import cv2
            import numpy as np
        except ImportError as e:
            if log_callback: log_callback(f"[!] OCR dependency missing: {e}")
            return None

        ocr = RapidOCR()
        for attempt in range(1, max_attempts + 1):
            try:
                if log_callback: log_callback(f"[*] Captcha attempt {attempt}/{max_attempts}...")
                cap_resp = session.get(cls.CAPTCHA_URL, verify=False, timeout=10)
                if cap_resp.status_code != 200:
                    continue
                
                nparr = np.frombuffer(cap_resp.content, np.uint8)
                img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                if img is None:
                    continue

                scaled = cv2.resize(img, (img.shape[1] * 3, img.shape[0] * 3), interpolation=cv2.INTER_CUBIC)
                gray = cv2.cvtColor(scaled, cv2.COLOR_BGR2GRAY)
                _, bin_inv = cv2.threshold(gray, 120, 255, cv2.THRESH_BINARY_INV)

                for prep in [scaled, gray, bin_inv]:
                    res, _ = ocr(prep, use_det=False)
                    if res and res[0]:
                        raw_cand = res[0][0]
                        clean_cand = re.sub(r'[^a-zA-Z0-9]', '', raw_cand)
                        for c in [clean_cand, clean_cand.upper(), clean_cand.lower()]:
                            if len(c) < 4:
                                continue
                            check_url = (
                                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=checkCaptcha"
                                f"&queryType=Select&screenId=114&captcha_val={c}"
                            )
                            c_res = session.post(check_url, data={'_csrf': csrf}, verify=False, timeout=8)
                            if '#true' in c_res.text:
                                if log_callback: log_callback(f"[+] Captcha verified successfully (Attempt {attempt})")
                                return c
            except Exception as e:
                if log_callback: log_callback(f"[-] Captcha error: {e}")
                pass
        return None

    @classmethod
    def _build_schedules_from_extracted(
        cls,
        extracted: Dict[str, Any],
        sro_name: str,
    ) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
        """Project PDFDeterministicExtractor entry schedules into 01_portal_summary shape."""
        entries = extracted.get("entries") or []
        if not entries:
            return [], [], []
        first = entries[0] if isinstance(entries[0], dict) else {}
        meta = extracted.get("document_metadata") or {}
        sro_office = str(meta.get("sro_name") or sro_name or "").strip()
        district = str(meta.get("district") or "").strip()

        schedules: List[Dict[str, Any]] = []
        village_set = set()
        survey_set = set()

        for r_idx, sc in enumerate(first.get("schedules") or [], start=1):
            if not isinstance(sc, dict):
                continue
            vil_val = str(sc.get("village") or "").strip()
            sn = sc.get("survey_number")
            if isinstance(sn, dict):
                sur_val = str(sn.get("raw") or "").strip()
            else:
                sur_val = str(sn or "").strip()
            prop_type = str(sc.get("property_type") or "").strip()
            plot_no = str(sc.get("plot_no") or "").strip() or cls._extract_plot_number(prop_type)

            if vil_val:
                village_set.add(vil_val)
            if sur_val:
                survey_set.add(sur_val)

            schedules.append({
                "schedule_index": r_idx,
                "sr_no": str(r_idx),
                "sro_office": sro_office,
                "district": district,
                "village": vil_val,
                "survey_subdivision_raw": sur_val,
                "survey_numbers_parsed": cls._parse_survey_string(sur_val),
                "property_type_raw": prop_type,
                "plot_no": plot_no,
            })

        return schedules, sorted(survey_set), sorted(village_set)

    _LAST_REST_CALL = 0.0

    @staticmethod
    def _env_float(name: str, default: float) -> float:
        try:
            raw = os.environ.get(name, "").strip()
            return max(0.0, float(raw)) if raw else default
        except ValueError:
            return default

    @classmethod
    def _rest_cooldown(cls, log) -> None:
        """Space out consecutive official-app REST document calls so a long lineage walk is not a burst."""
        import random

        gap = cls._env_float("AI_LEGAL_DOC_REST_COOLDOWN_S", 4.0)
        jitter = cls._env_float("AI_LEGAL_DOC_REST_JITTER_S", 2.0)
        target = gap + (random.uniform(0.0, jitter) if jitter else 0.0)
        wait = target - (time.time() - cls._LAST_REST_CALL)
        if wait > 0.05:
            log(f"[*] Cooling {wait:.1f}s before the next portal REST call...")
            time.sleep(wait)

    @classmethod
    def fetch_portal_document_rest(
        cls,
        sro_id: str,
        sro_name: str,
        doc_no: str,
        year: str,
        book_no: str = "1",
        run_folder: str = "",
        log_callback=None,
        rest_client=None,
        request_ledger=None,
        pdf_extractor=None,
    ) -> Dict[str, Any]:
        """Captcha-free official-app REST document-wise EC download (Book 1 only).

        Uses ``ECRestController/getDocument`` with the form-model body. Never
        falls back to website on daily limit ``1015`` and never probes Book 4.
        """
        import tempfile
        from ec_rest_device_id import load_or_create_device_uuid
        from ec_rest_http import (
            KIND_DAILY_LIMIT,
            KIND_ERROR,
            KIND_NIL,
            KIND_PDF,
            KIND_UNREACHABLE,
            RestEcClient,
        )
        from ec_rest_query import document_wise_body
        from pdf_deterministic_extractor import PDFDeterministicExtractor

        doc_str = str(doc_no).strip()
        year_str = str(year).strip()
        book_str = str(book_no or "1").strip() or "1"

        result: Dict[str, Any] = {
            "success": False,
            "source": "TNREGINET_REST_DOCWISE",
            "doc_no": doc_str,
            "year": year_str,
            "sro_id": str(sro_id).strip(),
            "sro_name": str(sro_name).strip(),
            "book_no": book_str,
            "timestamp": datetime.datetime.now().isoformat(),
            "total_records_found": 0,
            "schedules": [],
            "survey_numbers": [],
            "villages": [],
            "raw_html_saved": "",
            "logs": [],
            "error": None,
            "fallback_allowed": False,
        }

        def _log(msg: str):
            result["logs"].append(msg)
            if log_callback:
                log_callback(msg)
            print(msg)

        if cls.DAILY_LIMIT_HIT:
            _log(f"[!] PORTAL_DAILY_LIMIT already reached in this run; not querying Doc {doc_str}/{year_str}.")
            result["error"] = "PORTAL_DAILY_LIMIT"
            result["daily_limit"] = True
            return result

        if book_str != "1":
            _log(f"[-] REST document-wise download supports Book 1 only (requested Book {book_str}).")
            result["error"] = "REST_BOOK1_ONLY"
            return result

        if request_ledger is not None:
            try:
                request_ledger.record("rest_docwise", f"{doc_str}/{year_str}")
            except Exception as exc:
                cls.mark_daily_limit()
                _log(f"[!] PORTAL_DAILY_LIMIT: device daily budget reached ({exc}).")
                result["error"] = "PORTAL_DAILY_LIMIT"
                result["daily_limit"] = True
                return result

        _log(f"[*] Querying TNREGINET REST getDocument (Book 1) for Doc {doc_str}/{year_str} at '{sro_name}' ({sro_id})...")

        try:
            body = document_wise_body(
                sro_id=sro_id,
                doc_no=doc_str,
                reg_year=year_str,
                doc_type_id="1",
                lang_id=1,
                is_pr_doc_wise=False,
            )
            client = rest_client
            if client is None:
                device_uuid = load_or_create_device_uuid()
                client = RestEcClient(device_uuid=device_uuid)

            retries = int(cls._env_float("AI_LEGAL_DOC_REST_RETRIES", 1))
            retry_wait = cls._env_float("AI_LEGAL_DOC_REST_RETRY_WAIT_S", 10.0)
            attempt = 0
            while True:
                cls._rest_cooldown(_log)
                try:
                    resp = client.get_document(body)
                finally:
                    cls._LAST_REST_CALL = time.time()
                if resp.kind != KIND_UNREACHABLE or attempt >= retries:
                    break
                attempt += 1
                _log(
                    f"[!] Portal REST was unreachable (status={resp.status_code}); cooling {retry_wait:.0f}s "
                    f"then retrying ({attempt}/{retries}) before any website fallback."
                )
                time.sleep(retry_wait)
                if request_ledger is not None:
                    try:
                        request_ledger.record("rest_docwise_retry", f"{doc_str}/{year_str}")
                    except Exception as exc:
                        cls.mark_daily_limit()
                        _log(f"[!] PORTAL_DAILY_LIMIT: device daily budget reached ({exc}).")
                        result["error"] = "PORTAL_DAILY_LIMIT"
                        result["daily_limit"] = True
                        return result
        except Exception as exc:
            _log(f"[!] REST document-wise call failed: {exc}")
            result["error"] = f"REST_EXCEPTION: {exc}"
            result["fallback_allowed"] = True
            return result

        if resp.kind == KIND_DAILY_LIMIT:
            cls.mark_daily_limit()
            _log("[!] PORTAL_DAILY_LIMIT (REST 1015): stopping portal calls for this run; no website fallback.")
            result["error"] = "PORTAL_DAILY_LIMIT"
            result["daily_limit"] = True
            result["fallback_allowed"] = False
            return result

        if resp.kind == KIND_NIL:
            _log(f"[-] TNREGINET REST reported no records for Book 1 Doc {doc_str}/{year_str} at '{sro_name}'.")
            result["error"] = "NO_RECORDS_FOUND"
            result["fallback_allowed"] = False
            return result

        if resp.kind != KIND_PDF or not resp.pdf_bytes or not resp.pdf_bytes.startswith(b"%PDF"):
            _log(f"[-] REST document-wise returned {resp.kind} (status={resp.status_code}): {resp.message}")
            result["error"] = f"REST_{str(resp.kind).upper()}"
            result["fallback_allowed"] = resp.kind in (KIND_UNREACHABLE, KIND_ERROR)
            return result

        tmp_path = ""
        extract_fn = pdf_extractor or PDFDeterministicExtractor.extract_from_pdf
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=f"rest_doc_{doc_str}_{year_str}_", suffix=".pdf")
            with os.fdopen(fd, "wb") as fh:
                fh.write(resp.pdf_bytes)
            extracted = extract_fn(tmp_path)
        except Exception as exc:
            _log(f"[!] Failed to extract REST document-wise PDF: {exc}")
            result["error"] = f"REST_PDF_EXTRACT_ERROR: {exc}"
            result["fallback_allowed"] = True
            return result
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        entries = (extracted or {}).get("entries") or []
        if not (extracted or {}).get("success") or not entries:
            _log("[-] REST document-wise PDF contained 0 parsed entries.")
            result["error"] = "REST_PDF_NO_ENTRIES"
            result["fallback_allowed"] = True
            return result

        schedules, survey_numbers, villages = cls._build_schedules_from_extracted(extracted, sro_name)
        result["success"] = True
        result["schedules"] = schedules
        result["survey_numbers"] = survey_numbers
        result["villages"] = villages
        result["total_records_found"] = max(len(schedules), len(entries))

        if run_folder:
            os.makedirs(run_folder, exist_ok=True)
            pdf_save_path = os.path.join(run_folder, f"Deed_{doc_str}_{year_str}.pdf")
            with open(pdf_save_path, "wb") as f:
                f.write(resp.pdf_bytes)
            result["official_pdf_saved"] = pdf_save_path
            _log(f"[+] REST document-wise PDF saved: {pdf_save_path} ({len(resp.pdf_bytes)} bytes)")

        _log(
            f"[+] REST extracted {len(schedules)} schedule(s), "
            f"{len(survey_numbers)} survey number(s), {len(villages)} village(s)."
        )
        return result

    @classmethod
    def fetch_portal_document(
        cls,
        sro_id: str,
        sro_name: str,
        doc_no: str,
        year: str,
        book_no: str = "1",
        run_folder: str = "",
        log_callback=None,
        doc_route: Optional[str] = None,
        rest_client=None,
        fallback_to_website: bool = True,
        request_ledger=None,
        pdf_extractor=None,
    ) -> Dict[str, Any]:
        """
        Executes live query against TNREGINET document-wise search.
        When ``doc_route`` resolves to ``rest`` (via argument, ``AI_LEGAL_DOC_ROUTE=rest``,
        or ``AI_LEGAL_REST_DOCWISE=1``), tries captcha-free REST ``getDocument`` (Book 1 only)
        first, falling back to website+captcha only when REST is unreachable/erroring and
        never on daily limit ``1015`` or genuine nil.
        """
        from ec_constants import DOC_ROUTE_REST, normalize_doc_route

        route = DOC_ROUTE_REST if rest_client is not None else normalize_doc_route(doc_route)
        if route == DOC_ROUTE_REST:
            rest_res = cls.fetch_portal_document_rest(
                sro_id=sro_id,
                sro_name=sro_name,
                doc_no=doc_no,
                year=year,
                book_no=book_no,
                run_folder=run_folder,
                log_callback=log_callback,
                rest_client=rest_client,
                request_ledger=request_ledger,
                pdf_extractor=pdf_extractor,
            )
            if (
                rest_res.get("success")
                or rest_res.get("daily_limit")
                or rest_res.get("error") in ("PORTAL_DAILY_LIMIT", "NO_RECORDS_FOUND", "REST_BOOK1_ONLY")
                or not fallback_to_website
                or not rest_res.get("fallback_allowed")
            ):
                return rest_res
            if log_callback:
                log_callback("[!] REST document-wise unavailable; falling back to website+captcha path.")

        result = {
            "success": False,
            "source": "TNREGINET_LIVE_PORTAL",
            "doc_no": str(doc_no).strip(),
            "year": str(year).strip(),
            "sro_id": str(sro_id).strip(),
            "sro_name": str(sro_name).strip(),
            "book_no": str(book_no).strip(),
            "timestamp": datetime.datetime.now().isoformat(),
            "total_records_found": 0,
            "schedules": [],
            "survey_numbers": [],
            "villages": [],
            "raw_html_saved": "",
            "logs": [],
            "error": None
        }

        def _log(msg: str):
            result["logs"].append(msg)
            if log_callback: log_callback(msg)
            print(msg)

        if cls.DAILY_LIMIT_HIT:
            _log(f"[!] PORTAL_DAILY_LIMIT already reached in this run; not querying Doc {doc_no}/{year}.")
            result["error"] = "PORTAL_DAILY_LIMIT"
            result["daily_limit"] = True
            return result

        _log(f"[*] Initializing TNREGINET session for Doc {doc_no}/{year} at SRO '{sro_name}' ({sro_id})...")

        try:
            session, csrf = cls.create_session()
            if not csrf:
                _log("[-] Failed to obtain CSRF token from portal.")
                result["error"] = "CSRF_TOKEN_MISSING"
                return result

            captcha_code = cls.solve_captcha(session, csrf, log_callback=_log)
            if not captcha_code:
                _log("[-] CAPTCHA_UNSOLVED: official image was not accepted after OCR and/or a typed prompt.")
                result["error"] = "CAPTCHA_UNSOLVED"
                return result

            payload = {
                'requestType': 'ApplicationRH',
                'actionVal': 'searchDocPropertyDtls',
                'screenId': '8400001',
                'browserDetails': 'None',
                'documentNo': str(doc_no),
                'menuCode': '',
                'captcha_val': captcha_code,
                'txt_Captcha': captcha_code,
                'propertyNos': '',
                'surveyNos': '',
                'surveyNosList': '',
                'landPropertyDtsListData': '',
                'isECValid': 'N',
                'tmpltMstID': '84',
                'previewFlagFrmCnfg': 'true',
                'landDocIndexId': '',
                'docCreateAppId': '8400001',
                'appTransId': '0',
                'backUrl': '',
                'templateIds': '',
                'sroId': str(sro_id),
                'strSroName': str(sro_name),
                'year': str(year),
                'docNo': str(doc_no),
                'loggedInGuest': 'false',
                'jsonString': '',
                'viewECDocWise': 'true',
                'viewPrECDocWise': 'false',
                'authToken': '',
                'SROName': '',
                'cmb_SroName': str(sro_id),
                'txt_DocumentNo': str(doc_no),
                'cmb_Year': str(year),
                'sub_book_no': str(book_no),
                'cmb_doc_type': str(book_no),
                'countNoRecords': '0',
                'isPlotFlatWise': 'false',
                '_csrf': csrf
            }

            _log(f"[*] Submitting searchDocPropertyDtls (Book {book_no})...")
            post_resp = session.post(cls.BASE_URL, data=payload, verify=False, timeout=30)
            raw_html = post_resp.text
            if cls.is_daily_limit_page(raw_html):
                cls.mark_daily_limit()
                if run_folder:
                    os.makedirs(run_folder, exist_ok=True)
                    raw_path = os.path.join(run_folder, "00_TNREGINET_Direct_Doc_Search_Result.html")
                    with open(raw_path, "w", encoding="utf-8") as f:
                        f.write(raw_html)
                    result["raw_html_saved"] = raw_path
                _log("[!] PORTAL_DAILY_LIMIT: TNREGINET returned 'Maximum Limit of 100 request'. "
                     "This is NOT a zero-record result; stopping portal calls for this run.")
                result["error"] = "PORTAL_DAILY_LIMIT"
                result["daily_limit"] = True
                return result

            # Check if records were found
            soup = BeautifulSoup(raw_html, 'html.parser')
            tables = soup.find_all('table')

            # If Book 1 had 0 records and book_no was 1, attempt Book 4 fallback
            is_empty = not tables or len(tables[0].find_all('tr')) <= 1
            if is_empty and book_no == "1":
                _log("[*] No records found in Book 1 (Regular Deeds). Checking Book 4 (POA / Will / Trust deeds)...")
                payload['sub_book_no'] = '4'
                payload['cmb_doc_type'] = '4'
                post_resp_b4 = session.post(cls.BASE_URL, data=payload, verify=False, timeout=25)
                if cls.is_daily_limit_page(post_resp_b4.text):
                    cls.mark_daily_limit()
                    _log("[!] PORTAL_DAILY_LIMIT on Book 4 fallback; not a zero-record result.")
                    result["error"] = "PORTAL_DAILY_LIMIT"
                    result["daily_limit"] = True
                    return result
                soup_b4 = BeautifulSoup(post_resp_b4.text, 'html.parser')
                tables_b4 = soup_b4.find_all('table')
                if tables_b4 and len(tables_b4[0].find_all('tr')) > 1:
                    _log("[+] Found document records in Book 4!")
                    raw_html = post_resp_b4.text
                    soup = soup_b4
                    tables = tables_b4
                    result["book_no"] = "4"
                    is_empty = False

            # Save raw HTML response
            if run_folder:
                os.makedirs(run_folder, exist_ok=True)
                raw_path = os.path.join(run_folder, "00_TNREGINET_Direct_Doc_Search_Result.html")
                with open(raw_path, "w", encoding="utf-8") as f:
                    f.write(raw_html)
                result["raw_html_saved"] = raw_path
                _log(f"[+] Raw server HTML response saved to: {raw_path}")

            if is_empty:
                _log(f"[-] TNREGINET reported 0 property records for Doc {doc_no}/{year} at SRO {sro_name}.")
                result["total_records_found"] = 0
                result["error"] = "NO_RECORDS_FOUND"
                return result

            # Parse Table Rows
            rows = tables[0].find_all('tr')
            _log(f"[+] Found {len(rows) - 1} table row(s) in portal response.")
            
            schedules = []
            survey_set = set()
            village_set = set()

            for r_idx, row in enumerate(rows[1:], start=1):
                cols = [c.get_text(strip=True) for c in row.find_all(['td', 'th'])]
                if len(cols) >= 6:
                    sr_no = cols[0]
                    sro_val = cols[1]
                    dist_val = cols[2]
                    vil_val = cols[3]
                    sur_val = cols[4]
                    prop_type = cols[5]

                    if vil_val:
                        village_set.add(vil_val)
                    if sur_val:
                        survey_set.add(sur_val)

                    sched_entry = {
                        "schedule_index": r_idx,
                        "sr_no": sr_no,
                        "sro_office": sro_val,
                        "district": dist_val,
                        "village": vil_val,
                        "survey_subdivision_raw": sur_val,
                        "survey_numbers_parsed": cls._parse_survey_string(sur_val),
                        "property_type_raw": prop_type,
                        "plot_no": cls._extract_plot_number(prop_type)
                    }
                    schedules.append(sched_entry)

            result["success"] = True
            result["total_records_found"] = len(schedules)
            result["schedules"] = schedules
            result["survey_numbers"] = sorted(list(survey_set))
            result["villages"] = sorted(list(village_set))
            _log(f"[+] Successfully extracted {len(schedules)} schedule(s), {len(survey_set)} survey number(s), {len(village_set)} village(s).")

            # Attempt automated official Government EC PDF download
            if run_folder:
                downloaded_pdf = cls.download_official_ec_pdf(
                    session=session,
                    search_html=raw_html,
                    csrf=csrf,
                    run_folder=run_folder,
                    log_callback=_log
                )
                if downloaded_pdf:
                    result["official_pdf_saved"] = downloaded_pdf

            return result

        except Exception as e:
            _log(f"[!] Extraction exception: {e}")
            result["error"] = str(e)
            return result

    @classmethod
    def download_official_ec_pdf(
        cls,
        session: requests.Session,
        search_html: str,
        csrf: str,
        run_folder: str,
        log_callback=None
    ) -> Optional[str]:
        """
        Automatically triggers directPrintDwnLoad and downloads the official government EC PDF.
        Requires zero manual human upload.
        """
        def _log(msg):
            if log_callback: log_callback(msg)
            print(msg)

        try:
            soup = BeautifulSoup(search_html, 'html.parser')
            f_inputs = {i.get('name'): i.get('value', '') for i in soup.find_all('input') if i.get('name')}
            f_inputs.update({
                'requestType': 'ApplicationRH',
                'actionVal': 'directPrintDwnLoad',
                'screenId': '700786',
                'tmpltMstID': '8400004',
                '_csrf': csrf
            })

            _log("[*] Triggering directPrintDwnLoad to generate official Government EC PDF...")
            dl_resp = session.post(
                f"{cls.BASE_URL}?requestType=ApplicationRH&actionVal=directPrintDwnLoad&screenId=700786",
                data=f_inputs,
                verify=False,
                timeout=30
            )

            from ec_print_download import (
                PORTAL_ERROR_AT_GENERATE, PORTAL_ERROR_AT_DOWNLOAD,
                build_download_url, classify_step1_html, is_acknowledgement_html,
                is_portal_error_html, parse_download_link,
                save_download_href_pattern, save_sanitized_html, step1_debug_paths,
            )
            step_html = dl_resp.text or ""
            debug_root = os.path.join(run_folder, "_debug", "deed") if run_folder else ""
            debug_paths = step1_debug_paths(os.path.join(debug_root, "deed.pdf") if debug_root else "", "", 1)
            if debug_paths.get("html"):
                save_sanitized_html(debug_paths["html"], step_html)

            pdf_bytes = None
            if dl_resp.content.startswith(b'%PDF'):
                pdf_bytes = dl_resp.content
            else:
                kind = classify_step1_html(step_html)
                link = parse_download_link(step_html)
                pdf_full_url = ""
                if link and link.get("href"):
                    pdf_full_url = build_download_url(link["href"], cls.BASE_URL)
                    if debug_paths.get("href"):
                        save_download_href_pattern(debug_paths["href"], link, pdf_full_url)
                if kind == PORTAL_ERROR_AT_GENERATE:
                    _log("[-] Portal error at deed/PDF generate; not following a download link.")
                elif is_acknowledgement_html(step_html):
                    _log("[+] Acknowledgement received from TNREGINET: official PDF ready.")
                    if pdf_full_url:
                        _log("[*] Downloading official government document PDF binary from portal...")
                        if (link or {}).get("method", "GET").upper() == "POST":
                            pdf_resp = session.post(pdf_full_url, verify=False, timeout=30)
                        else:
                            pdf_resp = session.get(pdf_full_url, verify=False, timeout=30)
                        if pdf_resp.content.startswith(b'%PDF'):
                            pdf_bytes = pdf_resp.content
                        else:
                            body = (pdf_resp.content or b"").decode("utf-8", errors="ignore")
                            if is_portal_error_html(body):
                                _log("[-] Portal error at deed/PDF download (PORTAL_ERROR_AT_DOWNLOAD).")
                            else:
                                _log("[-] Government portal did not return a valid PDF binary after the acknowledgement link.")
                elif pdf_full_url:
                    _log("[i] Print response has a dwnLoadPdf link but not the official acknowledgement phrase; following the link.")
                    if (link or {}).get("method", "GET").upper() == "POST":
                        pdf_resp = session.post(pdf_full_url, verify=False, timeout=30)
                    else:
                        pdf_resp = session.get(pdf_full_url, verify=False, timeout=30)
                    if pdf_resp.content.startswith(b'%PDF'):
                        pdf_bytes = pdf_resp.content
                    else:
                        body = (pdf_resp.content or b"").decode("utf-8", errors="ignore")
                        if is_portal_error_html(body):
                            _log("[-] Portal error at deed/PDF download (PORTAL_ERROR_AT_DOWNLOAD).")
                else:
                    _log("[-] Government portal did not return a valid PDF binary.")

            if pdf_bytes:
                os.makedirs(run_folder, exist_ok=True)
                # Never name a deed "official_encumbrance_certificate.pdf" — that label is reserved
                # for a certified survey EC and confused every run folder (the 1579 deed was saved
                # under that name five times).
                doc_no = str(f_inputs.get("documentNo") or f_inputs.get("docNo") or "").strip()
                year = str(f_inputs.get("year") or f_inputs.get("documentYear") or "").strip()
                folder = os.path.basename(run_folder.rstrip("\\/"))
                import re as _re
                m = _re.search(r"Doc_(\d+)_(\d{4})", folder) or _re.search(r"(\d{1,7})[_/-](\d{4})", folder)
                if not (doc_no and year) and m:
                    doc_no, year = m.group(1), m.group(2)
                name = f"Deed_{doc_no}_{year}.pdf" if doc_no and year else "deed.pdf"
                pdf_save_path = os.path.join(run_folder, name)
                with open(pdf_save_path, "wb") as f:
                    f.write(pdf_bytes)
                _log(f"[+] Deed PDF downloaded successfully: {pdf_save_path} ({len(pdf_bytes)} bytes)")
                return pdf_save_path
            else:
                _log("[-] Government portal did not return a valid PDF binary.")
                return None
        except Exception as e:
            _log(f"[!] Error downloading official PDF: {e}")
            return None

    @classmethod
    def extract_from_pdf(cls, pdf_path: str, doc_no: str, year: str, sro_name: str) -> Dict[str, Any]:
        """Deep bilingual Tamil/English extraction from physical/scanned deed PDF."""
        res = {
            "pdf_path": pdf_path,
            "parsed": False,
            "executants": [],
            "claimants": [],
            "dates": {},
            "nature": "",
            "consideration_value": None,
            "market_value": None,
            "pr_references": [],
            "boundaries": {},
            "extent": {},
            "raw_text_length": 0
        }

        if not os.path.exists(pdf_path):
            return res

        try:
            reader = pypdf.PdfReader(pdf_path)
            full_text = ""
            for idx, p in enumerate(reader.pages):
                txt = p.extract_text() or ""
                full_text += f"\n--- Page {idx+1} ---\n" + txt

            res["raw_text_length"] = len(full_text)
            res["parsed"] = True

            # 1. Dates
            dates_m = re.findall(r'([0-9]{1,2}\s*[\-\/\.]\s*[A-Za-z0-9]+\s*[\-\/\.]\s*[0-9]{4})', full_text)
            if dates_m:
                res["dates"]["execution"] = dates_m[0].replace(' ', '')
                if len(dates_m) > 1:
                    res["dates"]["registration"] = dates_m[1].replace(' ', '')

            # 2. Nature
            nat_m = re.search(r'(?:Nature|ஆவணத்தின்\s*தன்மை)[^\n\r]*[\:\-]?\s*([A-Za-z\u0B80-\u0BFF\s\/]+)', full_text)
            if nat_m:
                res["nature"] = nat_m.group(1).split('\n')[0].strip()

            # 3. Parties
            # Executants
            for m in re.finditer(r'(?:Executant|எழுதிக்\s*கொடுத்தவர்)[^\n\r]*[\:\-]?\s*([^\n\r]+)', full_text):
                val = m.group(1).strip()
                if len(val) > 2 and val not in res["executants"]:
                    res["executants"].append(val)
            # Claimants
            for m in re.finditer(r'(?:Claimant|எழுதி\s*வாங்கியவர்)[^\n\r]*[\:\-]?\s*([^\n\r]+)', full_text):
                val = m.group(1).strip()
                if len(val) > 2 and val not in res["claimants"]:
                    res["claimants"].append(val)

            # 4. Values
            con_m = re.search(r'(?:Consideration|கைமாற்றுத்\s*தொகை|கிரயத்\s*தொகை)[^\d]*([0-9\,\.]+)', full_text)
            if con_m:
                res["consideration_value"] = con_m.group(1).replace(',', '')

            mkt_m = re.search(r'(?:Market\s*Value|சந்தை\s*மதிப்பு)[^\d]*([0-9\,\.]+)', full_text)
            if mkt_m:
                res["market_value"] = mkt_m.group(1).replace(',', '')

            # 5. PR References
            pr_set = set()
            for m in re.finditer(r'(?:PR\s*No\.?|முந்தைய\s*ஆவண\s*எண்)[\s\/\:\-]*([0-9]+\s*[\/\-]\s*[12][09][0-9]{2})', full_text, re.I):
                cand = m.group(1).replace(' ', '')
                if cand != f"{doc_no}/{year}":
                    pr_set.add(cand)
            res["pr_references"] = sorted(list(pr_set))

            # 6. Directional Boundaries
            b_block_m = re.search(r'(?:எல்லை\s*விவரங்கள்|Boundary\s*Details)[\s\/\:\-]*([^\n\r]+(?:\n[^\n\r]+){1,4})', full_text)
            if b_block_m:
                b_text = b_block_m.group(1)
                res["boundaries"]["raw"] = re.sub(r'\s+', ' ', b_text).strip()
                s_m = re.search(r'தெற்கில்\s*([^,\,]+)', b_text)
                e_m = re.search(r'கிழக்கில்\s*([^,\,]+)', b_text)
                w_m = re.search(r'மேற்கில்\s*([^,\,]+)', b_text)
                n_m = re.search(r'வடக்கில்\s*([^,\,]+)', b_text)
                if s_m: res["boundaries"]["south"] = s_m.group(1).strip()
                if e_m: res["boundaries"]["east"] = e_m.group(1).strip()
                if w_m: res["boundaries"]["west"] = w_m.group(1).strip()
                if n_m: res["boundaries"]["north"] = n_m.group(1).strip()

            # 7. Extent
            ext_m = re.search(r'(?:Extent|விஸ்தீர்ணம்)[\s\/\:\-]*([0-9\.\,]+\s*[A-Za-z\u0B80-\u0BFF\s]+)', full_text)
            if ext_m:
                res["extent"]["raw"] = ext_m.group(1).split('\n')[0].strip()

            return res
        except Exception as e:
            res["error"] = str(e)
            return res

    @staticmethod
    def _parse_survey_string(sur_str: str) -> List[Dict[str, str]]:
        """Parses survey string e.g. '173/2H, 173/2J' into structured objects."""
        surveys = []
        clean = sur_str.replace(';', ',').replace(' ', '')
        for part in clean.split(','):
            part = part.strip()
            if not part:
                continue
            if '/' in part:
                s, sub = part.split('/', 1)
                surveys.append({"raw": part, "survey": s, "subdiv": sub})
            else:
                surveys.append({"raw": part, "survey": part, "subdiv": ""})
        return surveys

    @staticmethod
    def _extract_plot_number(prop_str: str) -> str:
        """Extracts plot number from property string."""
        m = re.search(r'Plot\s*(?:No\.?)?\s*([0-9]+[A-Za-z]?)', prop_str, re.I)
        if m:
            return m.group(1)
        m_tamil = re.search(r'மனை\s*எண்\s*([0-9]+[A-Za-z]?)', prop_str)
        if m_tamil:
            return m_tamil.group(1)
        return ""

    @classmethod
    def generate_html_report(cls, combined_data: Dict[str, Any], output_path: str):
        """Generates an executive, highly readable inspection HTML report for Engine A."""
        portal_data = combined_data.get("portal_data", {})
        pdf_data = combined_data.get("pdf_data", {})
        schedules = portal_data.get("schedules", [])

        sched_rows_html = ""
        for s in schedules:
            sched_rows_html += f"""
            <tr>
                <td style="padding:10px; border:1px solid #e2e8f0; text-align:center;">{s.get('schedule_index')}</td>
                <td style="padding:10px; border:1px solid #e2e8f0; font-weight:bold; color:#1e293b;">{s.get('village')}</td>
                <td style="padding:10px; border:1px solid #e2e8f0; font-family:monospace; font-size:1.1em; color:#0284c7;">{s.get('survey_subdivision_raw')}</td>
                <td style="padding:10px; border:1px solid #e2e8f0;">{s.get('property_type_raw')}</td>
                <td style="padding:10px; border:1px solid #e2e8f0;">{s.get('plot_no') or '—'}</td>
                <td style="padding:10px; border:1px solid #e2e8f0;">{s.get('sro_office')}</td>
            </tr>
            """

        if not sched_rows_html:
            sched_rows_html = "<tr><td colspan='6' style='padding:16px; text-align:center; color:#dc2626;'>No schedule entries found on government portal.</td></tr>"

        pdf_html_section = ""
        if pdf_data.get('success') and pdf_data.get('entries'):
            ent = pdf_data['entries'][0]
            exec_str = ", ".join([f"{p['name']} ({p.get('initial_verbatim','')})" if p.get('initial_verbatim') else p['name'] for p in ent['parties']['executants']]) or '—'
            claim_str = ", ".join([f"{p['name']} ({p.get('initial_verbatim','')})" if p.get('initial_verbatim') else p['name'] for p in ent['parties']['claimants']]) or '—'
            pr_str = ent['pr_lineage']['pr_raw'] or 'None explicitly cited'
            val_str = ent['financials']['consideration_value_raw'] or '—'
            mkt_str = ent['financials']['market_value_raw'] or '—'
            sched = ent['schedules'][0] if ent.get('schedules') else {}
            bnd = sched.get('boundaries', {})
            dims = sched.get('linear_dimensions', {})
            approvals = sched.get('planning_approval', {})
            patta = sched.get('patta_and_parent_land', {})

            pdf_html_section = f"""
            <div class="section">
                <div class="section-title">📄 Official Government EC PDF Deep Extraction (Pure Deterministic)</div>
                <div class="grid">
                    <div class="card">
                        <div class="card-label">Executant(s) (விற்பனையாளர்)</div>
                        <div class="card-value" style="color:#0369a1;">{exec_str}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Claimant(s) (வாங்குபவர்)</div>
                        <div class="card-value" style="color:#0f766e;">{claim_str}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Prior Title Deed (PR) Citation</div>
                        <div class="card-value" style="color:#d97706; font-family:monospace;">{pr_str}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Consideration & Market Value</div>
                        <div class="card-value">{val_str} / {mkt_str}</div>
                    </div>
                </div>

                <div class="grid" style="margin-top:16px;">
                    <div class="card">
                        <div class="card-label">Regularization / Planning Approval</div>
                        <div class="card-value">{approvals.get('regularization_order') or '—'}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Panchayat / Local Body Order</div>
                        <div class="card-value">{approvals.get('panchayat_approval') or '—'}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Patta & Parent Survey</div>
                        <div class="card-value">{'Patta No. ' + patta.get('patta_no') if patta.get('patta_no') else '—'} {' | Parent: ' + patta.get('parent_survey') if patta.get('parent_survey') else ''}</div>
                    </div>
                    <div class="card">
                        <div class="card-label">Plot Linear Dimensions</div>
                        <div class="card-value" style="font-size:13px;">EW North: {dims.get('east_west_north','—')} | EW South: {dims.get('east_west_south','—')} | NS East: {dims.get('north_south_east','—')} | NS West: {dims.get('north_south_west','—')}</div>
                    </div>
                </div>

                <div class="card" style="margin-top:16px;">
                    <div class="card-label">Four Directional Boundaries (நான்குமால் எல்லைகள்)</div>
                    <div style="display:grid; grid-template-columns: 1fr 1fr; gap:12px; margin-top:8px;">
                        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; padding:10px;">
                            <div style="font-size:11px; font-weight:700; color:#0284c7;">EAST (கிழக்கு)</div>
                            <div style="font-size:13px; margin-top:4px;">{bnd.get('east') or '—'}</div>
                        </div>
                        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; padding:10px;">
                            <div style="font-size:11px; font-weight:700; color:#0284c7;">WEST (மேற்கு)</div>
                            <div style="font-size:13px; margin-top:4px;">{bnd.get('west') or '—'}</div>
                        </div>
                        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; padding:10px;">
                            <div style="font-size:11px; font-weight:700; color:#0284c7;">NORTH (வடக்கு)</div>
                            <div style="font-size:13px; margin-top:4px;">{bnd.get('north') or '—'}</div>
                        </div>
                        <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; padding:10px;">
                            <div style="font-size:11px; font-weight:700; color:#0284c7;">SOUTH (தெற்கு)</div>
                            <div style="font-size:13px; margin-top:4px;">{bnd.get('south') or '—'}</div>
                        </div>
                    </div>
                </div>

                <div class="card" style="margin-top:16px;">
                    <div class="card-label">Full Stitched Schedule Remarks (குறிப்புரை)</div>
                    <div style="font-size:13px; line-height:1.6; color:#334155; margin-top:6px; word-break:break-word;">
                        {sched.get('schedule_remarks_full') or '—'}
                    </div>
                </div>
            </div>
            """

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Engine A Target Deed Inspection | Doc {portal_data.get('doc_no')}/{portal_data.get('year')}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background:#f8fafc; color:#1e293b; margin:0; padding:24px; }}
        .container {{ max-width: 1000px; margin: 0 auto; background:#ffffff; border-radius:12px; box-shadow:0 4px 6px -1px rgba(0,0,0,0.1); border:1px solid #e2e8f0; overflow:hidden; }}
        .header {{ background:#0f172a; color:#ffffff; padding:24px 32px; display:flex; justify-content:space-between; align-items:center; }}
        .badge {{ background:#0284c7; color:#ffffff; padding:4px 12px; border-radius:16px; font-size:12px; font-weight:bold; text-transform:uppercase; }}
        .badge.success {{ background:#16a34a; }}
        .badge.warn {{ background:#eab308; color:#000; }}
        .badge.fail {{ background:#dc2626; }}
        .section {{ padding:24px 32px; border-bottom:1px solid #f1f5f9; }}
        .section-title {{ font-size:16px; font-weight:bold; color:#334155; margin-bottom:16px; text-transform:uppercase; letter-spacing:0.5px; display:flex; align-items:center; gap:8px; }}
        .grid {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap:16px; }}
        .card {{ background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:14px; }}
        .card-label {{ font-size:12px; color:#64748b; text-transform:uppercase; margin-bottom:4px; }}
        .card-value {{ font-size:15px; font-weight:600; color:#0f172a; word-break:break-word; }}
        table {{ width:100%; border-collapse:collapse; margin-top:8px; font-size:14px; }}
        th {{ background:#f1f5f9; color:#475569; font-weight:600; text-align:left; padding:10px; border:1px solid #e2e8f0; }}
        .source-tag {{ font-size:11px; padding:2px 8px; border-radius:4px; font-weight:600; display:inline-block; }}
        .source-portal {{ background:#e0f2fe; color:#0369a1; border:1px solid #bae6fd; }}
        .source-pdf {{ background:#fef3c7; color:#92400e; border:1px solid #fde68a; }}
        .footer {{ background:#f8fafc; padding:16px 32px; font-size:12px; color:#94a3b8; text-align:right; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div>
                <h1 style="margin:0; font-size:22px;">Engine A: Target Document Particulars Ingestion</h1>
                <div style="font-size:14px; color:#94a3b8; margin-top:4px;">Official Tamil Nadu Registration Department Audit Verification</div>
            </div>
            <div>
                <span class="badge {'success' if portal_data.get('success') else 'fail'}">
                    {'VERIFIED RECORD' if portal_data.get('success') else 'NO RECORD FOUND'}
                </span>
            </div>
        </div>

        <div class="section">
            <div class="section-title">📌 Registered Particulars</div>
            <div class="grid">
                <div class="card">
                    <div class="card-label">Document Number & Year</div>
                    <div class="card-value">{portal_data.get('doc_no')} / {portal_data.get('year')}</div>
                </div>
                <div class="card">
                    <div class="card-label">Sub-Registrar Office</div>
                    <div class="card-value">{portal_data.get('sro_name')} ({portal_data.get('sro_id')})</div>
                </div>
                <div class="card">
                    <div class="card-label">Book Type</div>
                    <div class="card-value">Book {portal_data.get('book_no')} ({'Regular Conveyance' if portal_data.get('book_no')=='1' else 'POA / Miscellaneous'})</div>
                </div>
                <div class="card">
                    <div class="card-label">Total Schedules Discovered</div>
                    <div class="card-value" style="color:#0284c7;">{portal_data.get('total_records_found')} Property Entries</div>
                </div>
            </div>
        </div>

        <div class="section">
            <div class="section-title">🏛️ Government Portal Extracted Schedules (Raw Ground Truth)</div>
            <table>
                <thead>
                    <tr>
                        <th style="text-align:center;">#</th>
                        <th>Village (கிராமம்)</th>
                        <th>Survey / Sub-Div (புல எண்)</th>
                        <th>Property Classification</th>
                        <th>Plot / Flat No</th>
                        <th>Registered SRO</th>
                    </tr>
                </thead>
                <tbody>
                    {sched_rows_html}
                </tbody>
            </table>
        </div>

        {pdf_html_section}

        <div class="section">
            <div class="section-title">🔍 Verification Provenance & Audit Artifacts</div>
            <div class="card">
                <div class="card-label">Raw Portal Response File</div>
                <div class="card-value" style="font-family:monospace; font-size:12px;">{portal_data.get('raw_html_saved') or 'Not Generated'}</div>
            </div>
        </div>

        <div class="footer">
            Generated deterministically by Engine A Standalone Lab | Execution: {portal_data.get('timestamp')}
        </div>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_content)
