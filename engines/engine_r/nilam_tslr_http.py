"""Captcha-free urban TSLR PDF: generate it and download it (TN Nilam mobile API).

Main route only: ``getTSLRExtractPdf`` then a GET of the file it names. The two captcha routes are
not implemented; they raise a clear error that says an owner go is needed. The HTTP transport is
injected, so tests and offline runs never touch the network. ``RequestsTransport`` is the real one.

Not wired into any pipeline. Feature flag for the later wiring: ``AI_LEGAL_TSLR_ROUTE``
(``off`` by default).
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

from .nilam_tslr_query import (
    NILAM_URBAN_BASE,
    FIELD_BLOCK,
    FIELD_DISTRICT,
    FIELD_SUBDIV,
    FIELD_SURVEY,
    FIELD_TALUK,
    FIELD_TOWN,
    FIELD_WARD,
    cascade_body,
    parse_urban_xml,
    resolve_codes,
)

ENDPOINT_EXTRACT_PDF = "getTSLRExtractPdf"
ENDPOINT_EXTRACT_CAPTCHA = "getTSLRExtractWithCaptcha"
ENDPOINT_EXTRACT_T = "getTSLRExtract_t"
ENDPOINT_CAPTCHA_NEW = "getCaptchaNew"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

ROUTE_ENV = "AI_LEGAL_TSLR_ROUTE"
ROUTE_OFF = "off"
ROUTE_NILAM_PDF = "nilam_pdf"
ROUTE_NILAM_CAPTCHA = "nilam_captcha"
ROUTE_WEBSITE = "website"

_ALLOWED_PDF_HOST = "urbantamilnilam.tn.gov.in"
_PDF_PATH_RE = re.compile(r"^/Urban/pdf/[A-Za-z0-9_.\-]+\.pdf$")
_ALL_CODE_FIELDS = (FIELD_DISTRICT, FIELD_TALUK, FIELD_TOWN, FIELD_WARD, FIELD_BLOCK, FIELD_SURVEY, FIELD_SUBDIV)


class NilamCaptchaRequiredError(RuntimeError):
    """The portal asked for a captcha, or a captcha route was requested. Not done without an owner go."""


class NilamPdfError(RuntimeError):
    """No file address in the reply, a non-PDF body, or an address that is not the official PDF folder."""


def tslr_route() -> str:
    """Which TSLR route is switched on. Default ``off``; anything unknown counts as ``off``."""
    value = (os.environ.get(ROUTE_ENV) or ROUTE_OFF).strip().lower()
    return value if value in (ROUTE_NILAM_PDF, ROUTE_NILAM_CAPTCHA, ROUTE_WEBSITE) else ROUTE_OFF


def _ist_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def _page_count(pdf_bytes: bytes) -> Optional[int]:
    try:
        import io
        import pdfplumber

        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            return len(pdf.pages)
    except Exception:
        return None


class RequestsTransport:
    """The real transport. Plain requests, a browser User-Agent, no cookies kept, a timeout on every call."""

    def __init__(self, timeout: float = 45.0):
        self.timeout = timeout

    def post(self, url: str, data: Dict[str, str], headers: Dict[str, str]):
        import requests

        return requests.post(url, data=data, headers=headers, timeout=self.timeout)

    def get(self, url: str, headers: Dict[str, str]):
        import requests

        return requests.get(url, headers=headers, timeout=self.timeout)


class NilamTslrClient:
    """``transport.post(url, data, headers)`` and ``transport.get(url, headers)`` return objects with
    ``status_code``, ``text``, ``content`` and ``headers``."""

    def __init__(self, transport, *, base: str = NILAM_URBAN_BASE, pause_s: float = 0.4,
                 sleep: Callable[[float], None] = time.sleep):
        self.transport = transport
        self.base = base if base.endswith("/") else base + "/"
        self.pause_s = pause_s
        self._sleep = sleep
        self._last = 0.0
        self.calls = 0

    def _headers(self) -> Dict[str, str]:
        return {"User-Agent": BROWSER_UA, "Accept": "*/*"}

    def _pause(self) -> None:
        wait = self.pause_s - (time.monotonic() - self._last)
        if self._last and wait > 0:
            self._sleep(wait)

    def _mark(self) -> None:
        self._last = time.monotonic()
        self.calls += 1

    def get_combo(self, path: str, body: Dict[str, str]) -> str:
        self._pause()
        resp = self.transport.post(self.base + path, dict(body), self._headers())
        self._mark()
        if int(getattr(resp, "status_code", 0)) != 200:
            raise NilamPdfError("%s returned HTTP %s" % (path, getattr(resp, "status_code", "?")))
        return resp.text

    def resolve(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        """Names or codes in, resolved codes and names out (the open cascade; no captcha)."""
        return resolve_codes(inputs, load_combo=self.get_combo)

    def fetch_tslr_pdf(self, codes: Dict[str, Any], *, dest_dir: str) -> Dict[str, Any]:
        """Generate the extract for already resolved codes, download the PDF and save it under ``dest_dir``."""
        missing = [k for k in _ALL_CODE_FIELDS if str(codes.get(k, "")).strip() == ""]
        if missing:
            raise NilamPdfError("codes are incomplete, missing: %s" % ", ".join(missing))
        body = cascade_body(**{k: codes[k] for k in _ALL_CODE_FIELDS})

        self._pause()
        generated_at = _ist_now()
        resp = self.transport.post(self.base + ENDPOINT_EXTRACT_PDF, body, self._headers())
        self._mark()
        status = int(getattr(resp, "status_code", 0))
        if status != 200:
            raise NilamPdfError("%s returned HTTP %s" % (ENDPOINT_EXTRACT_PDF, status))
        file_url = self._file_url(resp.text)

        self._pause()
        got = self.transport.get(file_url, self._headers())
        self._mark()
        if int(getattr(got, "status_code", 0)) != 200:
            raise NilamPdfError("the generated file could not be downloaded (HTTP %s)" % getattr(got, "status_code", "?"))
        data = bytes(got.content or b"")
        if not data.startswith(b"%PDF"):
            raise NilamPdfError("the download is not a PDF")

        os.makedirs(dest_dir, exist_ok=True)
        pdf_path = os.path.join(dest_dir, os.path.basename(urlparse(file_url).path))
        with open(pdf_path, "wb") as fh:
            fh.write(data)
        return {
            "source": "nilam_mobile_getTSLRExtractPdf",
            "pdf_path": pdf_path,
            "file_url": file_url,
            "codes": {k: str(codes[k]) for k in _ALL_CODE_FIELDS},
            "http_status": status,
            "byte_size": len(data),
            "page_count": _page_count(data),
            "generated_at": generated_at.isoformat(timespec="seconds"),
        }

    def generate_and_download(self, inputs: Dict[str, Any], *, dest_dir: str) -> Dict[str, Any]:
        """Resolve names or codes through the open cascade, then generate and download the PDF."""
        resolved = self.resolve(inputs)
        out = self.fetch_tslr_pdf(resolved["codes"], dest_dir=dest_dir)
        out["names"] = resolved["names"]
        out["warnings"] = resolved["warnings"]
        return out

    def fetch_with_captcha(self, *_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise NilamCaptchaRequiredError(
            "the captcha route is not implemented; it needs an owner go and a person to type the code")

    @staticmethod
    def _file_url(xml_text: str) -> str:
        rows = parse_urban_xml(xml_text)
        for row in rows:
            if row["code"] == "Fileurlpath":
                url = row["name"]
                break
        else:
            if "captcha" in (xml_text or "").lower():
                raise NilamCaptchaRequiredError("the portal asked for a captcha instead of generating the PDF")
            raise NilamPdfError("the reply has no file address (Fileurlpath)")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != _ALLOWED_PDF_HOST or not _PDF_PATH_RE.match(parsed.path):
            raise NilamPdfError("the file address is not the official TSLR PDF folder; not downloaded")
        return url
