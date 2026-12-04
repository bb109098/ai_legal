# -*- coding: utf-8 -*-
"""One-shot TNREGINET probe: is the daily 100-request cap still in force?"""
import os, sys, re, json, datetime, urllib3

ROOT = r"D:\ai_legal_clean"
os.chdir(ROOT)
sys.path.insert(0, os.path.join(ROOT, "engines", "engine_a"))
sys.path.insert(0, os.path.join(ROOT, "engines", "engine_b"))
sys.path.insert(0, os.path.join(ROOT, "engines", "engine_c"))

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from engine_a_core import EngineACore

OUT = os.path.join(ROOT, "output", "_probe_limit_20261113")
os.makedirs(OUT, exist_ok=True)
html_path = os.path.join(OUT, "probe.html")
verdict_path = os.path.join(OUT, "verdict.json")

LIMIT_MARKERS = (
    "Maximum Limit of 100 request for 1 day has been exceeded",
    "Maximum Limit of 100 request",
    "100 request for 1 day",
)

def classify(html: str, tables_ok: bool, n_schedules: int) -> str:
    if any(m.lower() in html.lower() for m in LIMIT_MARKERS) or "100 request for 1 day" in html:
        return "DAILY_LIMIT"
    if "try after sometime" in html.lower():
        return "TRANSIENT"
    if tables_ok and n_schedules > 0:
        return "ALLOWED"
    return "NO_RECORDS_OR_UNEXPECTED"

def main():
    verdict = {
        "timestamp": datetime.datetime.now().isoformat(),
        "doc": "1579/2021",
        "sro": "Trichy Joint 1",
        "status": "UNKNOWN",
        "error": None,
        "html_path": html_path,
        "html_len": 0,
        "schedules": 0,
        "limit_text_present": False,
    }
    print("PROBES start", flush=True)
    try:
        session, csrf = EngineACore.create_session()
        if not csrf:
            verdict["status"] = "CSRF_TOKEN_MISSING"
            verdict["error"] = "CSRF_TOKEN_MISSING"
            print("VERDICT", json.dumps(verdict), flush=True)
            return 1
        print("session ok", flush=True)
        captcha = EngineACore.solve_captcha(session, csrf, log_callback=lambda m: print(m, flush=True))
        if not captcha:
            verdict["status"] = "CAPTCHA_SOLVE_FAILED"
            verdict["error"] = "CAPTCHA_SOLVE_FAILED"
            print("VERDICT", json.dumps(verdict), flush=True)
            return 1
        payload = {
            "requestType": "ApplicationRH",
            "actionVal": "searchDocPropertyDtls",
            "screenId": "8400001",
            "browserDetails": "None",
            "documentNo": "1579",
            "menuCode": "",
            "captcha_val": captcha,
            "txt_Captcha": captcha,
            "propertyNos": "",
            "surveyNos": "",
            "surveyNosList": "",
            "landPropertyDtsListData": "",
            "isECValid": "N",
            "tmpltMstID": "84",
            "previewFlagFrmCnfg": "true",
            "landDocIndexId": "",
            "docCreateAppId": "8400001",
            "appTransId": "0",
            "backUrl": "",
            "templateIds": "",
            "sroId": "20445:1",
            "strSroName": "Trichy Joint 1",
            "year": "2021",
            "docNo": "1579",
            "loggedInGuest": "false",
            "jsonString": "",
            "viewECDocWise": "true",
            "viewPrECDocWise": "false",
            "authToken": "",
            "SROName": "",
            "cmb_SroName": "20445:1",
            "txt_DocumentNo": "1579",
            "cmb_Year": "2021",
            "sub_book_no": "1",
            "cmb_doc_type": "1",
            "countNoRecords": "0",
            "isPlotFlatWise": "false",
            "_csrf": csrf,
        }
        print("posting search...", flush=True)
        resp = session.post(EngineACore.BASE_URL, data=payload, verify=False, timeout=30)
        html = resp.text or ""
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        verdict["html_len"] = len(html)
        verdict["http_status"] = resp.status_code
        verdict["limit_text_present"] = any(m.lower() in html.lower() for m in LIMIT_MARKERS)
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        tables_ok = bool(tables and len(tables[0].find_all("tr")) > 1)
        n = (len(tables[0].find_all("tr")) - 1) if tables_ok else 0
        verdict["schedules"] = n
        verdict["status"] = classify(html, tables_ok, n)
        # snippet of alert if any
        m = re.search(r"smoke\.alert\('([^']+)'", html)
        if m:
            verdict["smoke_alert"] = m.group(1)
        print("VERDICT", json.dumps(verdict, ensure_ascii=False), flush=True)
        with open(verdict_path, "w", encoding="utf-8") as f:
            json.dump(verdict, f, indent=2, ensure_ascii=False)
        return 0 if verdict["status"] == "ALLOWED" else 2
    except Exception as e:
        verdict["status"] = "EXCEPTION"
        verdict["error"] = str(e)
        print("VERDICT", json.dumps(verdict, ensure_ascii=False), flush=True)
        with open(verdict_path, "w", encoding="utf-8") as f:
            json.dump(verdict, f, indent=2, ensure_ascii=False)
        return 1

if __name__ == "__main__":
    sys.exit(main())
