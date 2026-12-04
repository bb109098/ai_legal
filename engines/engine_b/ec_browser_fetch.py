"""
Headless (or headed, if a captcha must be typed) Playwright path that drives
the TNREGINET EC page the way a human does.

All dropdowns (zone, district, SRO, village) are chosen from the portal's
loaded <option> lists by value/code — never by free-typing into the select.
Survey numbers are entered in the official #txt_SurveyNo text box and added
with #btn_AddSurvey (that control is not a dropdown). Each step waits for
the related AJAX/page update before the next click.

This module does not open the live portal by itself. Callers must pass an
already-authorized page or a fixture server URL. No credentials are stored.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

# Stable selectors taken from saved official HTML (ids/names, not coordinates).
SELECTORS = {
    "form": "#EncumbranceCertificateForm",
    "zone": "#cmb_Zone",
    "district": "#cmb_District",
    "sro": "#cmb_SroName",
    "village": "#cmb_Village",
    "survey": "#txt_SurveyNo",
    "subdivision": "#txt_SubDivisionNo",
    "add_survey": "#btn_AddSurvey",
    "start_date": "#txt_PeriodStartDt",
    "end_date": "#txt_PeriodEndDt",
    "captcha": "#txt_Captcha",
    "captcha_img": "img[alt='Captcha'], img[alt='captcha'], #incCaptcha img, img[src*='captcha' i]",
    "search": "#btn_SearchDoc",
    "count": "#countNoRecords",
    "results_table": "#DocPropertyDesc",
    "generate_pdf": "#divGeneratePdf a[onclick*='generatePdf']",
    "generate_pdf_wrap": "#divGeneratePdf",
}


def option_values_from_html(html: str, select_id: str) -> List[Dict[str, str]]:
    """Parse <option value=...>...</option> for a select, for fixture tests."""
    m = re.search(
        rf'<select[^>]*\bid=["\']{re.escape(select_id)}["\'][^>]*>(.*?)</select>',
        html or "",
        re.I | re.S,
    )
    if not m:
        return []
    out = []
    for om in re.finditer(r'<option[^>]*\bvalue=["\']([^"\']*)["\'][^>]*>(.*?)</option>', m.group(1), re.I | re.S):
        out.append({"value": om.group(1).strip(), "label": re.sub(r"<[^>]+>", "", om.group(2)).strip()})
    return out


def pick_option_by_value_or_code(options: Sequence[Dict[str, str]], wanted: str) -> Optional[str]:
    """Return the option value that matches a portal value/code or its visible label.

    Never invents a value. Returns None if the option is not in the loaded list.
    """
    want = (wanted or "").strip()
    if not want:
        return None
    # Exact value/code first (e.g. "20445:1", "33045").
    for opt in options:
        if opt.get("value", "").strip() == want:
            return opt["value"]
    want_l = want.lower()
    labelled = [opt for opt in options if opt.get("label", "").strip().lower() == want_l]
    if len(labelled) == 1:
        return labelled[0]["value"]
    # Unique contains-match on the label, still selecting the option's value.
    contains = [opt for opt in options if want_l in opt.get("label", "").strip().lower()]
    if len(contains) == 1:
        return contains[0]["value"]
    return None


async def select_loaded_option(page, selector: str, wanted: str, timeout_ms: int = 20000) -> str:
    """Wait until the select has real options, then select by value/code."""
    await page.wait_for_selector(selector, timeout=timeout_ms)

    async def _options():
        return await page.eval_on_selector(
            selector,
            """(el) => Array.from(el.options).map(o => ({value: o.value, label: (o.text||'').trim()}))""",
        )

    await page.wait_for_function(
        """(sel) => {
            const el = document.querySelector(sel);
            if (!el || !el.options) return false;
            return Array.from(el.options).some(o => o.value && o.value !== '-1');
        }""",
        selector,
        timeout=timeout_ms,
    )
    options = await _options()
    value = pick_option_by_value_or_code(options, wanted)
    if value is None:
        raise RuntimeError(f"No loaded option for {selector} matched {wanted!r} (not free-typed)")
    await page.select_option(selector, value=value)
    return value


async def wait_for_ajax_idle(page, timeout_ms: int = 30000) -> None:
    """Wait until jQuery (if present) has no active AJAX and the page is idle."""
    try:
        await page.wait_for_function(
            """() => {
                if (typeof window.jQuery !== 'undefined' && window.jQuery.active)
                    return window.jQuery.active === 0;
                return true;
            }""",
            timeout=timeout_ms,
        )
    except Exception:
        pass
    try:
        await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
    except Exception:
        pass


async def add_survey_row(page, survey_no: str, subdivision: str = "") -> None:
    await page.fill(SELECTORS["survey"], survey_no or "")
    sub_el = await page.query_selector(SELECTORS["subdivision"])
    if sub_el is not None:
        await page.fill(SELECTORS["subdivision"], subdivision or "")
    await page.click(SELECTORS["add_survey"])
    await wait_for_ajax_idle(page)


async def read_count(page) -> Optional[int]:
    loc = page.locator(SELECTORS["count"])
    if await loc.count() == 0:
        return None
    raw = await loc.input_value() if await loc.evaluate("el => 'value' in el") else await loc.inner_text()
    raw = (raw or "").strip()
    return int(raw) if raw.isdigit() else None


async def click_generate_certificate(page, timeout_ms: int = 30000) -> None:
    """Click the portal's own 'Click here to generate Encumbrance Certificate' link."""
    wrap = SELECTORS["generate_pdf_wrap"]
    # Results pages un-hide this after a successful search.
    try:
        await page.evaluate(
            """(sel) => { const el = document.querySelector(sel); if (el) el.style.display = ''; }""",
            wrap,
        )
    except Exception:
        pass
    await page.wait_for_selector(SELECTORS["generate_pdf"], timeout=timeout_ms, state="attached")
    await page.click(SELECTORS["generate_pdf"])
    await wait_for_ajax_idle(page)


def playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


async def download_pdf_from_generate(
    page,
    dest_path: str,
    timeout_ms: int = 120000,
) -> str:
    """Click generate and save either a Playwright download or a dwnLoadPdf link."""
    async with page.expect_download(timeout=timeout_ms) as pending:
        await click_generate_certificate(page)
        try:
            download = await pending.value
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)) or ".", exist_ok=True)
            await download.save_as(dest_path)
            return dest_path
        except Exception:
            pass
    # Fallback: acknowledgement page with actionVal=dwnLoadPdf
    href = await page.evaluate(
        """() => {
            const a = document.querySelector("a[href*='actionVal=dwnLoadPdf']");
            return a ? a.getAttribute('href') : '';
        }"""
    )
    if not href:
        raise RuntimeError("Browser print produced neither a download nor a dwnLoadPdf link")
    if href.startswith("/"):
        # relative
        pass
    resp = await page.request.get(href)
    body = await resp.body()
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)) or ".", exist_ok=True)
    with open(dest_path, "wb") as fh:
        fh.write(body)
    return dest_path
