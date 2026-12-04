"""Two-step TNREGINET print helpers: acknowledgement, sanitized saves, download URLs.

Step 1 is POST actionVal=directPrintDwnLoad (printEC / generatePdf). That
returns an Acknowledgement HTML page, not the PDF.

Step 2 is the red "Click here" link (actionVal=dwnLoadPdf) — a separate
request that should return the certificate bytes.

This module never logs or writes CSRF, captcha, cookie, or auth-token values.
"""
from __future__ import annotations

import html as html_lib
import json
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

try:
    from ec_constants import PORTAL_ORIGIN
except ImportError:  # pragma: no cover
    PORTAL_ORIGIN = "https://tnreginet.gov.in"

DEFAULT_BASE_URL = PORTAL_ORIGIN.rstrip("/") + "/portal/webHP"

ACK_PHRASE = "PDF has been generated successfully"
ACK_MISSING = "ACK_MISSING"
PORTAL_ERROR_AT_GENERATE = "PORTAL_ERROR_AT_GENERATE"
PORTAL_ERROR_AT_DOWNLOAD = "PORTAL_ERROR_AT_DOWNLOAD"
ACK_COUNT_MISMATCH = "ACK_COUNT_MISMATCH"

# Hidden / query keys whose VALUES must never be saved.
_SECRET_KEY_RE = re.compile(
    r"(?i)^(_csrf|csrf|authToken|auth_token|captcha_val|txt_Captcha|captcha|"
    r"JSESSIONID|jsessionid|cookie|sessionid)$"
)
_SECRET_KEY_ALT = (
    r"_csrf|csrf|authToken|auth_token|captcha_val|txt_Captcha|captcha|"
    r"JSESSIONID|jsessionid|cookie|sessionid"
)
# Query keys whose values are safe to keep in a href pattern.
_SAFE_QUERY_KEYS = {
    "requesttype", "actionval", "screenid", "id", "tmpltmstid",
    "doccreateappid", "querytype", "scenariod", "scenarioid", "menucode",
}

_ERROR_VISIBLE_RE = re.compile(
    r"(?i)(error page|sorry!\s*an error has occurred|"
    r"unable to process your request|retry after some time|"
    r"please try after sometime|please try after some time)"
)
_HREF_DWLD_RE = re.compile(
    r"""href\s*=\s*['"]([^'"]*actionVal=dwnLoadPdf[^'"]*)['"]""",
    re.I,
)
_ONCLICK_URL_RE = re.compile(
    r"""(?:window\.location(?:\.href)?|window\.open|location\.href|document\.location)\s*=\s*['"]([^'"]*actionVal=dwnLoadPdf[^'"]*)['"]""",
    re.I,
)
_ONCLICK_ATTR_RE = re.compile(
    r"""onclick\s*=\s*['"]([^'"]*actionVal=dwnLoadPdf[^'"]*)['"]""",
    re.I,
)
_FORM_ACTION_RE = re.compile(
    r"""<form\b([^>]*\baction\s*=\s*['"]([^'"]*actionVal=dwnLoadPdf[^'"]*)['"][^>]*)>""",
    re.I | re.S,
)
_INPUT_VALUE_RE = re.compile(
    rf"""(?is)(<input\b(?=[^>]*\bname\s*=\s*['"](?:{_SECRET_KEY_ALT})['"])[^>]*\bvalue\s*=\s*['"])([^'"]*)(['"])"""
)
_VALUE_THEN_NAME_RE = re.compile(
    rf"""(?is)(<input\b(?=[^>]*\bvalue\s*=\s*['"])[^>]*\bvalue\s*=\s*['"])([^'"]*)(['"][^>]*\bname\s*=\s*['"](?:{_SECRET_KEY_ALT})['"])"""
)
_QUERY_SECRET_RE = re.compile(
    rf"(?i)((?:[?&]|&amp;)(?:{_SECRET_KEY_ALT})=)[^&\"'\s<>]*"
)
_WARD_PAREN_RE = re.compile(r"\(([^)]+)\)\s*$")


def visible_text(html: str) -> str:
    """Script/style-stripped visible text (collapsed whitespace)."""
    text = html or ""
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", text)
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return " ".join(text.split())



# Record-count hints on the generate acknowledgement, hidden fields, or an error phrase.
_COUNT_NO_RECORDS_ATTR_RE = re.compile(
    r"""(?is)<(?:input|select|textarea)\b[^>]*\bname\s*=\s*['"]countNoRecords['"][^>]*\bvalue\s*=\s*['"](\d+)['"]"""
)
_COUNT_NO_RECORDS_VAL_THEN_NAME_RE = re.compile(
    r"""(?is)<(?:input|select|textarea)\b[^>]*\bvalue\s*=\s*['"](\d+)['"][^>]*\bname\s*=\s*['"]countNoRecords['"]"""
)
_EC_NO_OF_RECORDS_RE = re.compile(r"(?i)No\.?\s*Of\s*Records\s*:+\s*(\d+)")


def parse_generated_record_count(html: str) -> Optional[int]:
    """Best-effort record count from a generate (step-1) page or similar HTML.

    Official acknowledgements often have no visible count. When a count is
    present (hidden countNoRecords, or 'EC No Of Records:: N'), return it so
    the caller can abort a download that would print the wrong window.
    """
    text = html or ""
    for rx in (_COUNT_NO_RECORDS_ATTR_RE, _COUNT_NO_RECORDS_VAL_THEN_NAME_RE, _EC_NO_OF_RECORDS_RE):
        m = rx.search(text)
        if m:
            try:
                return int(m.group(1))
            except (TypeError, ValueError):
                continue
    vis = visible_text(text)
    m = _EC_NO_OF_RECORDS_RE.search(vis)
    if m:
        try:
            return int(m.group(1))
        except (TypeError, ValueError):
            return None
    return None


def counts_disagree(got: Optional[int], expected: Optional[int]) -> bool:
    """True when both values are integers and they are not equal."""
    try:
        return got is not None and expected is not None and int(got) != int(expected)
    except (TypeError, ValueError):
        return False


def is_acknowledgement_html(html: str) -> bool:
    """True only when the official 'PDF has been generated successfully' phrase is visible."""
    vis = visible_text(html)
    return ACK_PHRASE.lower() in vis.lower()


def is_portal_error_html(html: str) -> bool:
    vis = visible_text(html)
    return bool(_ERROR_VISIBLE_RE.search(vis))


def sanitize_html(html: str) -> str:
    """Return HTML with CSRF / token / captcha / cookie values stripped."""
    s = html or ""
    s = _INPUT_VALUE_RE.sub(r"\1<redacted>\3", s)
    s = _VALUE_THEN_NAME_RE.sub(r"\1<redacted>\3", s)
    s = _QUERY_SECRET_RE.sub(r"\1<redacted>", s)
    return s


def sanitize_href_pattern(url: str) -> str:
    """Keep scheme/path and safe query names; redact secret and unknown values."""
    raw = html_lib.unescape((url or "").strip()).replace("&amp;", "&")
    if not raw:
        return ""
    parts = urlparse(raw)
    kept = []
    for key, val in parse_qsl(parts.query, keep_blank_values=True):
        if _SECRET_KEY_RE.match(key):
            kept.append((key, "<redacted>"))
        elif key.lower() in _SAFE_QUERY_KEYS:
            kept.append((key, val))
        else:
            kept.append((key, "<redacted>"))
    query = urlencode(kept, doseq=True).replace("%3Credacted%3E", "<redacted>")
    # Drop userinfo if any
    netloc = parts.hostname or ""
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    return urlunparse((parts.scheme, netloc, parts.path, parts.params, query, ""))


def build_download_url(href: str, base_url: str = "") -> str:
    """Join a dwnLoadPdf href against the portal base without doubling /portal/."""
    raw = html_lib.unescape((href or "").strip()).replace("&amp;", "&")
    if not raw:
        return ""
    if raw.lower().startswith("javascript:"):
        return ""
    if re.match(r"^https?://", raw, re.I):
        return raw
    origin = PORTAL_ORIGIN.rstrip("/")
    base = (base_url or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    if raw.startswith("/"):
        return urljoin(origin + "/", raw)
    if not re.match(r"^https?://", base, re.I):
        base = origin + "/" + base.lstrip("/")
    return urljoin(base, raw)


def parse_download_link(html: str) -> Optional[Dict[str, str]]:
    """Find a dwnLoadPdf target in an href, onclick, or form action.

    Returns {href, method, source} or None. method is 'GET' or 'POST'.
    """
    text = html or ""
    m = _HREF_DWLD_RE.search(text)
    if m:
        return {"href": html_lib.unescape(m.group(1)).replace("&amp;", "&"),
                "method": "GET", "source": "href"}
    m = _ONCLICK_URL_RE.search(text)
    if m:
        return {"href": html_lib.unescape(m.group(1)).replace("&amp;", "&"),
                "method": "GET", "source": "onclick"}
    m = _ONCLICK_ATTR_RE.search(text)
    if m:
        inner = m.group(1)
        um = re.search(r"""['"]([^'"]*actionVal=dwnLoadPdf[^'"]*)['"]""", inner, re.I)
        href = um.group(1) if um else inner
        return {"href": html_lib.unescape(href).replace("&amp;", "&"),
                "method": "GET", "source": "onclick"}
    m = _FORM_ACTION_RE.search(text)
    if m:
        attrs, action = m.group(1), m.group(2)
        method = "GET"
        mm = re.search(r"""\bmethod\s*=\s*['"]([^'"]+)['"]""", attrs or "", re.I)
        if mm and mm.group(1).strip().lower() == "post":
            method = "POST"
        return {"href": html_lib.unescape(action).replace("&amp;", "&"),
                "method": method, "source": "form"}
    return None


def classify_step1_html(html: str) -> str:
    """Classify a directPrintDwnLoad HTML body (not the download bytes)."""
    if is_acknowledgement_html(html):
        return "ACKNOWLEDGEMENT"
    if is_portal_error_html(html):
        return PORTAL_ERROR_AT_GENERATE
    if parse_download_link(html):
        return "LINK_WITHOUT_ACK_PHRASE"
    return ACK_MISSING


def step1_debug_paths(output_pdf_path: str = "", rejected_dir: str = "", attempt: int = 1) -> Dict[str, str]:
    """Where to write sanitized step-1 HTML and the href pattern."""
    n = max(1, int(attempt or 1))
    folder = ""
    stem = "print"
    if output_pdf_path:
        folder = os.path.dirname(os.path.abspath(output_pdf_path))
        stem = os.path.basename(output_pdf_path)
        if stem.lower().endswith(".pdf"):
            stem = stem[:-4]
    elif rejected_dir:
        folder = os.path.abspath(rejected_dir)
    if not folder:
        return {}
    return {
        "html": os.path.join(folder, f"{stem}.print_step1_{n}.html"),
        "href": os.path.join(folder, f"{stem}.download_href_{n}.txt"),
    }


def save_sanitized_html(path: str, html: str) -> str:
    if not path:
        return ""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(sanitize_html(html or ""))
    return path


def save_download_href_pattern(path: str, link: Optional[Dict[str, str]], resolved_url: str = "") -> str:
    if not path:
        return ""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    payload = {
        "source": (link or {}).get("source") or "",
        "method": (link or {}).get("method") or "",
        "href_pattern": sanitize_href_pattern((link or {}).get("href") or ""),
        "resolved_pattern": sanitize_href_pattern(resolved_url),
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    return path


def punctuation_variants(name: str) -> List[str]:
    s = (name or "").strip()
    if not s:
        return []
    out = [s]
    swapped_dot = s.replace(".", "-")
    swapped_hyphen = s.replace("-", ".")
    for alt in (swapped_dot, swapped_hyphen):
        if alt not in out:
            out.append(alt)
    return out


def expand_village_name_variants(names: Any) -> List[str]:
    """Add parenthetical / hyphen-dot variants already present in the names.

    'Ward -AG (K.Abishekapuram)' also yields 'K.Abishekapuram' and
    'K-Abishekapuram'. A bare revenue name does not invent a Ward form.
    """
    result: List[str] = []
    seen = set()

    def add(raw: str) -> None:
        n = (raw or "").strip()
        if not n:
            return
        key = n.lower()
        if key in seen:
            return
        seen.add(key)
        result.append(n)

    for raw in names or []:
        text = str(raw or "").strip()
        if not text:
            continue
        add(text)
        if re.search(r"(?i)\bward\b", text):
            # Extract the revenue name inside a Ward form only.
            # Do not rewrite the Ward label itself (e.g. "Ward -AG" must stay).
            m = _WARD_PAREN_RE.search(text)
            if m:
                inner = m.group(1).strip()
                add(inner)
                for v in punctuation_variants(inner):
                    add(v)
        else:
            for v in punctuation_variants(text):
                add(v)
    return result
