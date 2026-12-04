#!/usr/bin/env python3
"""Standalone TNREGINET EC search-page probe (do not commit).

Answers, with one session and one captcha and NO PDF download:
  1) What total count and first-page rows does the search HTML show?
  2) Are there pagination controls, and can page 2 / last page be fetched?
  3) Does a second survey search in the SAME session work without a new captcha?
  4) Multi-survey: ONE search with all surveys together (173/2H + 173/2) in the same session.
     Its count vs the two single-survey counts shows whether the portal counts the UNION
     (count <= c1 + c2, typically < when deeds overlap) or PER-SURVEY (count == c1 + c2).

Search budget: at most 3 search POSTs + 2 pagination GETs (<= 7 portal hits, hard cap).

Never retry-loop searches. Stop immediately on the 100-request daily limit.
Run on the Windows PC (the box cannot reach TNREGINET):

  $env:PYTHONIOENCODING='utf-8'; python -u D:\\ai_legal_clean\\_probe_ec_session.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "engines" / "engine_b"))

# Defaults taken from the 1579 Trichy Joint 1 run (8396 artifacts are not in this tree).
DEFAULT_SRO = "Trichy Joint 1"
DEFAULT_VILLAGE = "K-Abishekapuram"
DEFAULT_SURVEY = "173"
DEFAULT_SUBDIV = "2H"
DEFAULT_SURVEY2 = "173"
DEFAULT_SUBDIV2 = "2"
DEFAULT_START = "30-Jul-2019"
DEFAULT_END = "20-May-2020"  # known HTML count=98 on a prior live window

DAILY_LIMIT_RE = re.compile(r"Maximum Limit of 100 request", re.I)
CAPTCHA_FAIL_RE = re.compile(
    r"(please enter valid captcha|invalid captcha|enter captcha|captcha expired|captcha mismatch)",
    re.I,
)
COUNT_RE = re.compile(
    r'<input[^>]*(?:name|id)=["\']countNoRecords["\'][^>]*>',
    re.I,
)
COUNT_VALUE_RE = re.compile(
    r'(?:name|id)=["\']countNoRecords["\'][^>]*value=["\'](\d+)["\']'
    r'|value=["\'](\d+)["\'][^>]*(?:name|id)=["\']countNoRecords["\']',
    re.I,
)


def setup_utf8() -> None:
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def log(msg: str) -> None:
    print(msg, flush=True)


def daily_limit_hit(html: str) -> bool:
    return bool(DAILY_LIMIT_RE.search(html or ""))


def parse_count(html: str) -> Dict[str, Any]:
    text = html or ""
    value = None
    count_text = ""
    m = COUNT_VALUE_RE.search(text)
    if m:
        value = int(m.group(1) or m.group(2))
        tag = COUNT_RE.search(text)
        count_text = tag.group(0) if tag else m.group(0)
    banner = ""
    bm = re.search(
        r'class=["\']pagebanner["\'][^>]*>(.*?)</span>',
        text,
        re.I | re.S,
    )
    if bm:
        banner = re.sub(r"\s+", " ", bm.group(1)).strip()
    snippet = ""
    idx = text.lower().find("countnorecords")
    if idx >= 0:
        snippet = text[max(0, idx - 120) : idx + 220]
        snippet = re.sub(r"\s+", " ", snippet).strip()
    return {
        "total_count": value,
        "count_text": count_text,
        "pagebanner": banner,
        "count_snippet": snippet,
        "count_field_present": value is not None,
    }


def extract_records(html: str) -> List[Dict[str, str]]:
    """Same column layout as ECPortalClient.execute_ec_search._extract_page_records."""
    from bs4 import BeautifulSoup

    recs: List[Dict[str, str]] = []
    soup = BeautifulSoup(html or "", "html.parser")
    for t in soup.find_all("table"):
        rows = t.find_all("tr")
        if not rows:
            continue
        hdr = [c.get_text(strip=True).lower() for c in rows[0].find_all(["th", "td"])]
        if not any("document no" in h for h in hdr):
            continue
        for r in rows[1:]:
            cols = [c.get_text(strip=True) for c in r.find_all(["th", "td"])]
            if len(cols) < 6:
                continue
            doc_raw = cols[0]
            nums = re.findall(r"\d+", doc_raw)
            recs.append(
                {
                    "doc_raw": doc_raw,
                    "doc_no": nums[-2] if len(nums) >= 2 else doc_raw,
                    "year": nums[-1] if len(nums) >= 2 else "",
                    "sro_name": cols[1],
                    "district": cols[2],
                    "village": cols[3],
                    "survey_no": cols[4],
                    "property_type": cols[5],
                }
            )
    return recs


def _abs_url(href: str) -> str:
    if not href:
        return href
    href = href.replace("&amp;", "&")
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return "https://tnreginet.gov.in" + href
    return urljoin("https://tnreginet.gov.in/portal/", href)


def extract_pagination(html: str) -> Dict[str, Any]:
    """Inventory every paging clue in the search HTML. Do not invent URLs."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    page_links: List[Dict[str, Any]] = []
    other_links: List[Dict[str, str]] = []
    js_endpoints: List[str] = []
    hidden_fields: Dict[str, str] = {}
    datatables_params: List[str] = []

    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip()
        onclick = (a.get("onclick") or "").strip()
        txt = a.get_text(strip=True)
        looks_like_page = bool(
            re.search(r"d-\d+-p=", href, re.I)
            or re.search(r"[?&](?:p|page|pageNo|pageNum|d-\d+-p)=", href, re.I)
            or (txt.isdigit() and href and href not in ("#", "javascript:void(0)", "javascript:;"))
            or re.search(r"page\s*\d+|next|prev|last|first", (txt + " " + href + " " + onclick), re.I)
        )
        item = {"text": txt, "href": href, "onclick": onclick, "abs_url": _abs_url(href) if href and href not in ("#",) else ""}
        if looks_like_page and href and not href.startswith("javascript:") and href != "#":
            page_no = None
            m = re.search(r"d-\d+-p=(\d+)", href, re.I) or re.search(r"[?&](?:p|page|pageNo|pageNum)=(\d+)", href, re.I)
            if m:
                page_no = int(m.group(1))
            elif txt.isdigit():
                page_no = int(txt)
            item["page_no"] = page_no
            page_links.append(item)
        elif href or onclick:
            other_links.append({"text": txt[:80], "href": href[:240], "onclick": onclick[:240]})

    pagelinks_text = ""
    el = soup.find(class_=re.compile(r"pagelinks", re.I))
    if el:
        pagelinks_text = el.get_text(" ", strip=True)
        # Numbered children inside displaytag pagelinks, even when they are <strong> not <a>.
        for child in el.find_all(["a", "strong", "span"]):
            t = child.get_text(strip=True)
            if t.isdigit() and not any(str(p.get("page_no")) == t for p in page_links):
                href = child.get("href") or ""
                if href and href not in ("#",) and not href.startswith("javascript:"):
                    page_links.append(
                        {
                            "text": t,
                            "href": href,
                            "onclick": child.get("onclick") or "",
                            "abs_url": _abs_url(href),
                            "page_no": int(t),
                        }
                    )

    pagebanner = ""
    bel = soup.find(class_=re.compile(r"pagebanner", re.I))
    if bel:
        pagebanner = bel.get_text(" ", strip=True)

    for inp in soup.find_all("input"):
        name = inp.get("name") or inp.get("id") or ""
        if not name:
            continue
        val = inp.get("value", "") or ""
        if re.search(r"page|count|record|csrf|auth|captcha|survey|village|sro|period|trans", name, re.I):
            hidden_fields[name] = val[:200]

    for script in soup.find_all("script"):
        body = script.string or script.get_text() or ""
        src = script.get("src") or ""
        if src and re.search(r"page|displaytag|datatable|pagination", src, re.I):
            js_endpoints.append("script_src:" + src)
        for m in re.finditer(r"actionVal=([A-Za-z0-9_]+)", body):
            ev = "actionVal=" + m.group(1)
            if ev not in js_endpoints:
                js_endpoints.append(ev)
        if re.search(r"DataTable|iDisplayStart|iDisplayLength|sAjaxSource", body):
            datatables_params.append(body[:300])

    table = soup.find("table", id="DocPropertyDesc")
    rows_in_table = len(table.find_all("tr")) - 1 if table else 0
    # Existing client looks for hrefs containing both 'd-' and '-p='.
    client_style = []
    for a in soup.find_all("a"):
        href = a.get("href", "") or ""
        txt = a.get_text(strip=True)
        if "d-" in href and "-p=" in href and txt.isdigit():
            client_style.append({"href": href, "page": int(txt)})

    page_nums = sorted({p["page_no"] for p in page_links if p.get("page_no")})
    return {
        "pagination_found": bool(page_links) or bool(client_style) or bool(re.search(r"\b[2-9]\b|\b\d{2,}\b", pagelinks_text or "")),
        "page_links": page_links,
        "client_style_d_p_links": client_style,
        "pagelinks_text": pagelinks_text,
        "pagebanner": pagebanner,
        "page_numbers_seen": page_nums,
        "rows_in_DocPropertyDesc": rows_in_table,
        "hidden_fields": hidden_fields,
        "js_endpoints": js_endpoints,
        "datatables_params": datatables_params,
        "other_links_sample": other_links[:20],
        "note": (
            "Saved 1579 search HTML (count=26) had 10 table rows, pagebanner "
            "'No items found.', and pagelinks only '<strong>1</strong>' — no d-*-p= hrefs. "
            "This probe records whatever the live 98-count page actually contains."
        ),
    }


def classify_second_search(html: str, count_info: Dict[str, Any], rows: List[Dict[str, str]]) -> Dict[str, str]:
    if daily_limit_hit(html):
        return {"status": "error", "detail": "daily_limit_100"}
    try:
        from ec_portal_client import ECPortalClient
        captcha_msg = ECPortalClient.visible_captcha_error(html or "")
        if captcha_msg:
            return {"status": "captcha_required", "detail": captcha_msg}
        if ECPortalClient.is_unrendered_search_response(html or ""):
            return {"status": "unrendered_search", "detail": "UNRENDERED_SEARCH: blank form, not a nil result"}
    except Exception:
        # Fallback: never treat the JS source string as a captcha failure.
        pass
    if (not count_info.get("count_field_present")) and not rows:
        return {"status": "error", "detail": "no countNoRecords and no result rows"}
    return {
        "status": "accepted",
        "detail": f"count={count_info.get('total_count')} rows={len(rows)}",
    }


def build_search_payload(
    session_state: Dict[str, Any],
    sro_info: Dict[str, str],
    survey_items: List[Dict[str, str]],
    start_date: str,
    end_date: str,
) -> List[Tuple[str, str]]:
    """Mirror ECPortalClient.execute_ec_search payload construction (no PDF fields)."""

    def update_or_add(lst, key, val):
        for i, (k, _v) in enumerate(lst):
            if k == key:
                lst[i] = (key, val)
                return
        lst.append((key, val))

    base_form_fields = session_state.get("base_form_fields") or []
    if base_form_fields:
        payload = [item for item in base_form_fields if item[0] not in ("multi_cmb_Village", "multi_SurveyNo", "multi_SubDivisionNo")]
    else:
        payload = [
            ("requestType", "ApplicationRH"),
            ("actionVal", "searchDocYearWise"),
            ("screenId", "8400001"),
            ("menuCode", "8400010"),
            ("formId", "EncumbranceCertificateForm"),
            ("divId", "searchComponentSection"),
            ("isPlotFlatWise", "false"),
            ("isRevenueVillage", "false"),
            ("authToken", session_state["auth_token"]),
            ("DOC_SEARCH", "1"),
            ("countNoRecords", "0"),
            ("isECValid", "N"),
            ("multiVillageLimitEC", "3"),
        ]

    update_or_add(payload, "requestType", "ApplicationRH")
    update_or_add(payload, "actionVal", "searchDocYearWise")
    update_or_add(payload, "screenId", "8400001")
    update_or_add(payload, "divId", "searchComponentSection")
    update_or_add(payload, "isPlotFlatWise", "false")
    update_or_add(payload, "isRevenueVillage", "false")
    update_or_add(payload, "sroName", sro_info["sro_name"])
    update_or_add(payload, "cmb_Zone", sro_info["zone_id"])
    update_or_add(payload, "cmb_District", sro_info["district_id"])
    update_or_add(payload, "cmb_SroName", sro_info["sro_id"])
    update_or_add(payload, "hdnZone", sro_info["zone_id"])
    update_or_add(payload, "hdnDistrict", sro_info["district_id"])
    update_or_add(payload, "hdnSroName", sro_info["sro_id"])
    update_or_add(payload, "txt_PeriodStartDt", start_date)
    update_or_add(payload, "txt_PeriodEndDt", end_date)
    update_or_add(payload, "txt_Captcha", session_state["captcha_code"])
    update_or_add(payload, "captcha_val", session_state["captcha_code"])
    update_or_add(payload, "_csrf", session_state["csrf_token"])
    for s_item in survey_items:
        payload.append(("multi_cmb_Village", str(s_item.get("village_id", ""))))
        payload.append(("multi_SurveyNo", str(s_item.get("survey_no", ""))))
        payload.append(("multi_SubDivisionNo", str(s_item.get("subdivision_no", "") or "")))
    return payload


def post_search(session, csrf_token: str, payload, timeout: int = 45):
    """POST the way the official page does: form fields on the query string, empty body."""
    from ec_portal_client import ECPortalClient
    # One attempt only — no retry loop. Do not log the URL (csrf/captcha).
    return ECPortalClient.post_ec_search(session, csrf_token, payload, is_ward_block=False, timeout=timeout)


# Filled after ECPortalClient is imported (avoids importing at module load in --help).
EC_BASE = ""
EC_SEARCH_URL = ""


def pick_village(matched: List[Tuple[str, str]], target: str) -> Optional[Tuple[str, str]]:
    if not matched:
        return None
    t = re.sub(r"[^a-z0-9]", "", target.lower())
    exact = [(i, n) for i, n in matched if re.sub(r"[^a-z0-9]", "", n.lower()) == t]
    if exact:
        return exact[0]
    starts = [(i, n) for i, n in matched if t and t in re.sub(r"[^a-z0-9]", "", n.lower())]
    if starts:
        # Prefer the plain village name over a Ward-prefixed variant.
        starts.sort(key=lambda x: (x[1].lower().startswith("ward"), len(x[1])))
        return starts[0]
    return matched[0]


def write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def save_html(path: Path, html: str) -> None:
    path.write_text(html or "", encoding="utf-8")


def analyze_html(html: str) -> Dict[str, Any]:
    count_info = parse_count(html)
    rows = extract_records(html)
    pagination = extract_pagination(html)
    return {
        "count": count_info,
        "rows": rows,
        "pagination": pagination,
        "daily_limit": daily_limit_hit(html),
    }


def resolve_sro_local(sro_name_or_id: str) -> Optional[Dict[str, str]]:
    """Read sro_hierarchy.json without importing ECPortalClient (avoids pypdf/OCR on --dry-run)."""
    hier_path = ROOT / "engines" / "engine_b" / "sro_hierarchy.json"
    hierarchy = json.loads(hier_path.read_text(encoding="utf-8"))
    q = (sro_name_or_id or "").strip().lower()
    q_clean = re.sub(r"[^a-z0-9]+", " ", q).strip()
    for zone in hierarchy:
        for dist in zone.get("districts", []):
            for sro in dist.get("sros", []):
                name = str(sro.get("sro_name", ""))
                sid = str(sro.get("sro_id", ""))
                n_clean = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
                if q == sid.lower() or q_clean == n_clean:
                    return {
                        "zone_id": str(zone.get("zone_id", "")),
                        "zone_name": zone.get("zone_name", ""),
                        "district_id": str(dist.get("district_id", "")),
                        "district_name": dist.get("district_name", ""),
                        "sro_id": sid,
                        "sro_name": name,
                    }
    return None


def run_dry(args, out_dir: Path) -> Dict[str, Any]:
    sro = resolve_sro_local(args.sro)
    log(f"[dry-run] SRO resolve: {sro}")
    analysis = None
    fixture = Path(args.fixture) if args.fixture else None
    if fixture and fixture.exists():
        html = fixture.read_text(encoding="utf-8", errors="replace")
        save_html(out_dir / "fixture_copy.html", html)
        analysis = analyze_html(html)
        write_json(out_dir / "fixture_analysis.json", {k: analysis[k] if k != "rows" else analysis["rows"] for k in analysis})
        log(f"[dry-run] parsed fixture {fixture}")
        log(f"  total_count={analysis['count']['total_count']} rows={len(analysis['rows'])} "
            f"pagination_found={analysis['pagination']['pagination_found']} "
            f"pagelinks={analysis['pagination']['pagelinks_text']!r}")
    verdict = {
        "dry_run": True,
        "sro_info": sro,
        "planned": {
            "sro": args.sro,
            "village": args.village,
            "search1": f"{args.survey}/{args.sub} {args.start} to {args.end}",
            "search2": f"{args.survey2}/{args.sub2} same window, same session, no new captcha",
            "search3": f"{args.survey}/{args.sub} + {args.survey2}/{args.sub2} together, same session (union vs per-survey count)",
            "max_portal_hits": 7,
            "pdf_download": False,
            "retry_loops": False,
        },
        "count_text": (analysis or {}).get("count", {}).get("count_text"),
        "total_count": (analysis or {}).get("count", {}).get("total_count"),
        "rows_page1": len((analysis or {}).get("rows") or []),
        "pagination_found": (analysis or {}).get("pagination", {}).get("pagination_found"),
        "pages_fetched": [],
        "all_doc_numbers": [r["doc_raw"] for r in ((analysis or {}).get("rows") or [])],
        "second_search_same_session": {"status": "skipped", "detail": "dry-run"},
        "captchas_solved": 0,
        "searches_used": 0,
        "daily_limit_hit": False,
        "fixture": str(fixture) if fixture else None,
    }
    write_json(out_dir / "verdict.json", verdict)
    log(f"[dry-run] wrote {out_dir / 'verdict.json'}")
    return verdict


def run_live(args, out_dir: Path) -> Dict[str, Any]:
    import requests  # noqa: F401
    from ec_portal_client import ECPortalClient

    global EC_BASE, EC_SEARCH_URL
    EC_BASE = ECPortalClient.BASE_URL
    EC_SEARCH_URL = ECPortalClient.EC_SEARCH_URL

    verdict: Dict[str, Any] = {
        "dry_run": False,
        "count_text": None,
        "total_count": None,
        "rows_page1": 0,
        "pagination_found": False,
        "pages_fetched": [],
        "all_doc_numbers": [],
        "second_search_same_session": {"status": "not_run", "detail": ""},
        "captchas_solved": 0,
        "searches_used": 0,
        "daily_limit_hit": False,
        "stopped_reason": None,
        "sro_info": None,
        "village": None,
    }

    def stop(reason: str) -> Dict[str, Any]:
        verdict["stopped_reason"] = reason
        write_json(out_dir / "verdict.json", verdict)
        log(f"[!] STOP: {reason}")
        return verdict

    sro_info = ECPortalClient.resolve_sro_hierarchy(args.sro)
    if not sro_info:
        return stop(f"could not resolve SRO '{args.sro}'")
    verdict["sro_info"] = {k: sro_info[k] for k in ("zone_id", "zone_name", "district_id", "district_name", "sro_id", "sro_name")}
    log(f"[+] SRO {sro_info['sro_name']}  sro_id={sro_info['sro_id']}  district_id={sro_info['district_id']}  zone_id={sro_info['zone_id']}")

    session = ECPortalClient.create_session()
    # One init only (max_attempts=1). Captcha OCR retries inside solve_captcha are allowed;
    # they are not EC searches.
    try:
        session_state = ECPortalClient.init_ec_session(session, log_callback=log, max_attempts=1)
    except Exception as e:
        return stop(f"session init failed: {e}")
    verdict["captchas_solved"] = 1 if session_state.get("captcha_code") else 0
    log("[+] Session + captcha ready. Will reuse this captcha for every search in this run.")

    try:
        v_res = ECPortalClient.match_villages_with_dual_registry(
            session=session,
            csrf_token=session_state["csrf_token"],
            sro_id=sro_info["sro_id"],
            deed_villages=[args.village],
            log_callback=log,
        )
    except Exception as e:
        return stop(f"village resolve failed: {e}")
    picked = pick_village(v_res.get("matched_villages") or [], args.village)
    if not picked:
        return stop(f"no portal village matched for '{args.village}': {v_res}")
    village_id, village_name = picked
    verdict["village"] = {"village_id": village_id, "village_name": village_name, "requested": args.village}
    log(f"[+] Village {village_name} (id={village_id})")

    MAX_PORTAL_HITS = 7
    hits = {"n": 0}

    def one_search(label: str, survey_no: str, subdiv: str, extra: Optional[List[Tuple[str, str]]] = None) -> Optional[Dict[str, Any]]:
        if hits["n"] >= MAX_PORTAL_HITS:
            log(f"[!] Search budget ({MAX_PORTAL_HITS}) reached; skipping {label}.")
            return None
        pairs = [(survey_no, subdiv)] + list(extra or [])
        items = [{"village_id": village_id, "survey_no": s, "subdivision_no": sub or ""} for s, sub in pairs]
        payload = build_search_payload(session_state, sro_info, items, args.start, args.end)
        log(f"[*] Search {label}: {', '.join(f'{a}/{b}' for a, b in pairs)}  {args.start} .. {args.end}  (NO PDF, official sequence: getVillageDetails then search)")
        # Official JS: await getVillageDetails() before searchDocYearWise. One prelude POST, no search retry.
        from ec_portal_client import ECPortalClient
        try:
            vd_resp = ECPortalClient.post_get_village_details(
                session, session_state["csrf_token"], sro_info["sro_id"],
                [village_id], args.start, args.end, is_revenue_village=False, timeout=20,
            )
        except Exception as e:
            log(f"[!] getVillageDetails network error (not retried): {e}")
            return None
        vd_html = getattr(vd_resp, "text", "") or ""
        if daily_limit_hit(vd_html):
            verdict["daily_limit_hit"] = True
            log("[!] Daily limit page on getVillageDetails.")
            return {"html": vd_html, "daily_limit": True, "analysis": analyze_html(vd_html), "status_code": getattr(vd_resp, "status_code", None)}
        vd = ECPortalClient.parse_village_details_response(vd_html)
        if not vd.get("allowed"):
            log("[!] getVillageDetails did not allow the search; not a nil result. Stopping.")
            return None
        if vd.get("valid_village"):
            # Keep the search payload in sync with what the official JS would set.
            for i, (k, _v) in enumerate(payload):
                if k == "validVillage":
                    payload[i] = ("validVillage", vd["valid_village"])
                    break
            else:
                payload.append(("validVillage", vd["valid_village"]))
        hits["n"] += 1
        try:
            resp = post_search(session, session_state["csrf_token"], payload)
        except Exception as e:
            log(f"[!] Search {label} network error (not retried): {e}")
            return None
        verdict["searches_used"] += 1
        html = resp.text or ""
        save_html(out_dir / f"{label}.html", html)
        if daily_limit_hit(html):
            verdict["daily_limit_hit"] = True
            log("[!] Daily limit page detected.")
            return {"html": html, "daily_limit": True, "analysis": analyze_html(html), "status_code": resp.status_code}
        analysis = analyze_html(html)
        write_json(
            out_dir / f"{label}_parse.json",
            {
                "status_code": resp.status_code,
                "count": analysis["count"],
                "rows_page": analysis["rows"],
                "pagination": analysis["pagination"],
            },
        )
        log(
            f"    countNoRecords={analysis['count']['total_count']}  "
            f"rows={len(analysis['rows'])}  "
            f"pagebanner={analysis['count']['pagebanner']!r}  "
            f"pagelinks={analysis['pagination']['pagelinks_text']!r}  "
            f"pagination_found={analysis['pagination']['pagination_found']}"
        )
        if analysis["count"]["count_snippet"]:
            log(f"    count snippet: {analysis['count']['count_snippet']}")
        return {"html": html, "daily_limit": False, "analysis": analysis, "status_code": resp.status_code}

    s1 = one_search("search1", args.survey, args.sub)
    if s1 is None:
        return stop("search1 failed")
    if s1["daily_limit"]:
        return stop("Maximum Limit of 100 request — stopped before paging or second search")

    a1 = s1["analysis"]
    verdict["count_text"] = a1["count"]["count_text"] or a1["count"]["count_snippet"]
    verdict["total_count"] = a1["count"]["total_count"]
    verdict["rows_page1"] = len(a1["rows"])
    verdict["pagination_found"] = bool(a1["pagination"]["pagination_found"])
    all_docs = list(a1["rows"])
    pages_fetched = [{"page": 1, "rows": len(a1["rows"]), "source": "search1.html"}]
    from ec_portal_client import ECPortalClient
    if ECPortalClient.is_unrendered_search_response(s1["html"]):
        verdict["unrendered_search"] = True
        verdict["pages_fetched"] = pages_fetched
        verdict["all_doc_numbers"] = []
        verdict["portal_hits_used"] = hits["n"]
        return stop("UNRENDERED_SEARCH — search POST returned a blank form; not a nil result. Stopping to save the daily budget.")

    # Fetch page 2 and the last page only, and only if real hrefs were present.
    links = [p for p in a1["pagination"]["page_links"] if p.get("abs_url") and p.get("page_no") and p["page_no"] != 1]
    # Prefer client-style d-*-p= links when present.
    if a1["pagination"]["client_style_d_p_links"]:
        links = []
        for item in a1["pagination"]["client_style_d_p_links"]:
            if item["page"] == 1:
                continue
            links.append({"page_no": item["page"], "abs_url": _abs_url(item["href"]), "href": item["href"]})
    by_no = {p["page_no"]: p for p in links}
    targets: List[Tuple[str, Dict[str, Any]]] = []
    if 2 in by_no:
        targets.append(("search1_page2", by_no[2]))
    last_no = max(by_no) if by_no else None
    if last_no and last_no not in (1, 2):
        targets.append((f"search1_page{last_no}", by_no[last_no]))
    elif last_no == 2 and not any(t[0] == "search1_page2" for t in targets):
        targets.append(("search1_page2", by_no[2]))

    if not targets:
        log("[i] No fetchable page-2 / last-page hrefs in the search HTML. Not inventing displaytag URLs.")
    for label, link in targets:
        if hits["n"] >= MAX_PORTAL_HITS - 2:  # keep room for search2 + search3
            log(f"[i] Skipping {label}: keeping budget for the same-session and multi-survey searches.")
            continue
        hits["n"] += 1
        log(f"[*] GET pagination {label} page={link['page_no']}  {link['abs_url'][:180]}")
        try:
            r_p = session.get(link["abs_url"], verify=False, timeout=20)
        except Exception as e:
            log(f"[!] {label} fetch failed (not retried): {e}")
            pages_fetched.append({"page": link["page_no"], "error": str(e)})
            continue
        html_p = r_p.text or ""
        save_html(out_dir / f"{label}.html", html_p)
        if daily_limit_hit(html_p):
            verdict["daily_limit_hit"] = True
            pages_fetched.append({"page": link["page_no"], "daily_limit": True})
            verdict["pages_fetched"] = pages_fetched
            return stop("Maximum Limit of 100 request — stopped during pagination")
        recs_p = extract_records(html_p)
        pages_fetched.append({"page": link["page_no"], "rows": len(recs_p), "source": f"{label}.html", "url": link["abs_url"]})
        all_docs.extend(recs_p)
        log(f"    page {link['page_no']}: {len(recs_p)} rows")

    # Unique doc numbers in encounter order.
    seen = set()
    unique_docs = []
    for r in all_docs:
        key = r.get("doc_raw") or f"{r.get('doc_no')}/{r.get('year')}"
        if key not in seen:
            seen.add(key)
            unique_docs.append(r)
    verdict["pages_fetched"] = pages_fetched
    verdict["all_doc_numbers"] = [r.get("doc_raw") or f"{r.get('doc_no')}/{r.get('year')}" for r in unique_docs]
    total = verdict["total_count"]
    retrievable = (
        total is not None
        and total > 0
        and len(unique_docs) >= total
        and (verdict["pagination_found"] or total <= verdict["rows_page1"])
    )
    verdict["all_doc_numbers_retrievable"] = retrievable
    verdict["unique_doc_count"] = len(unique_docs)
    if total is None:
        log("[i] Could not read countNoRecords; cannot confirm completeness.")
    elif not retrievable:
        log(f"[i] Retrieved {len(unique_docs)} unique doc numbers vs HTML count {total}. Not all numbers are retrievable from the search pages as they stand.")
    else:
        log(f"[+] Retrieved all {len(unique_docs)} document numbers listed by the portal count.")

    # Second search, SAME session, SAME captcha, different survey, no new solve.
    log("[*] Second search in the same session, no new captcha.")
    s2 = one_search("search2", args.survey2, args.sub2)
    if s2 is None:
        verdict["second_search_same_session"] = {"status": "error", "detail": "network error, not retried"}
    elif s2["daily_limit"]:
        verdict["daily_limit_hit"] = True
        verdict["second_search_same_session"] = {"status": "error", "detail": "daily_limit_100"}
        return stop("Maximum Limit of 100 request — stopped on second search")
    else:
        cls = classify_second_search(s2["html"], s2["analysis"]["count"], s2["analysis"]["rows"])
        verdict["second_search_same_session"] = cls
        log(f"[+] Second search verdict: {cls['status']} ({cls['detail']})")

    # Third search: ALL surveys together in ONE query, same session, same captcha.
    log("[*] Multi-survey search (all surveys in one query), same session, no new captcha.")
    c1 = verdict.get("total_count")
    c2 = None
    if s2 is not None and not s2.get("daily_limit"):
        c2 = s2["analysis"]["count"]["total_count"]
    s3 = one_search("search3_multi", args.survey, args.sub, extra=[(args.survey2, args.sub2)])
    multi: Dict[str, Any] = {"surveys": [f"{args.survey}/{args.sub}", f"{args.survey2}/{args.sub2}"],
                             "count_single_1": c1, "count_single_2": c2, "count_multi": None,
                             "interpretation": "not_run"}
    if s3 is None:
        multi["interpretation"] = "error_or_budget"
    elif s3["daily_limit"]:
        verdict["daily_limit_hit"] = True
        multi["interpretation"] = "daily_limit_100"
    else:
        cm = s3["analysis"]["count"]["total_count"]
        multi["count_multi"] = cm
        multi["same_session_status"] = classify_second_search(s3["html"], s3["analysis"]["count"], s3["analysis"]["rows"])
        s3_unrendered = ECPortalClient.is_unrendered_search_response(s3["html"]) if s3.get("html") else False
        s2_unrendered = False
        if s2 is not None and not s2.get("daily_limit") and s2.get("html"):
            s2_unrendered = ECPortalClient.is_unrendered_search_response(s2["html"])
        if s3_unrendered or s2_unrendered:
            multi["interpretation"] = "unrendered_search (counts are not authoritative; not a union/per-survey result)"
        elif cm is None or c1 is None or c2 is None:
            multi["interpretation"] = "unknown (a count was not readable)"
        elif cm == c1 + c2:
            multi["interpretation"] = "PER_SURVEY_SUM (count == c1 + c2; overlapping deeds counted once per survey, or no overlap)"
        elif max(c1, c2) <= cm < c1 + c2:
            multi["interpretation"] = "UNION (deduplicated: max(c1,c2) <= count < c1 + c2)"
        else:
            multi["interpretation"] = f"UNEXPECTED (count={cm}, c1={c1}, c2={c2})"
        log(f"[+] Multi-survey count={cm} vs single {c1} + {c2}: {multi['interpretation']}")
    verdict["multi_survey_same_session"] = multi
    verdict["portal_hits_used"] = hits["n"]

    write_json(out_dir / "verdict.json", verdict)
    log(f"[+] Wrote {out_dir / 'verdict.json'}")
    return verdict


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Probe TNREGINET EC search paging and same-session captcha reuse. No PDF download.")
    p.add_argument("--dry-run", action="store_true", help="No portal calls. Resolve SRO locally; optionally parse --fixture.")
    p.add_argument("--fixture", default="", help="Optional saved search HTML to parse in --dry-run.")
    p.add_argument("--sro", default=DEFAULT_SRO)
    p.add_argument("--village", default=DEFAULT_VILLAGE)
    p.add_argument("--survey", default=DEFAULT_SURVEY)
    p.add_argument("--sub", default=DEFAULT_SUBDIV)
    p.add_argument("--survey2", default=DEFAULT_SURVEY2)
    p.add_argument("--sub2", default=DEFAULT_SUBDIV2)
    p.add_argument("--start", default=DEFAULT_START)
    p.add_argument("--end", default=DEFAULT_END)
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    setup_utf8()
    args = parse_args(argv)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = ROOT / "output" / f"_probe_ec_session_{ts}"
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"[*] Output: {out_dir}")
    try:
        if args.dry_run:
            run_dry(args, out_dir)
        else:
            run_live(args, out_dir)
    except Exception as e:
        log(f"[!] Unhandled error: {e}")
        err = out_dir / "verdict.json"
        write_json(err, {"error": str(e), "dry_run": bool(args.dry_run)})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
