"""Captcha-free TNREGINET REST transport and response classification (no MailEC).

Live HTTP is only performed when a caller constructs ``RequestsTransport``.
Tests inject a fake transport and must never reach the portal.

The ``deviceUUID`` header is attached here and is never included in logs or
exception messages.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Tuple
from urllib.parse import urljoin

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

EC_REST_BASE = "https://tnreginet.gov.in/portal/rest/"
ENDPOINT_SURVEY_WISE = "ECViewRest/surveyWise"
ENDPOINT_LOAD_VILLAGE = "ECViewRest/loadVillage"
ENDPOINT_LOAD_SRO = "ECViewRest/loadSro"
ENDPOINT_LOAD_DISTRICT = "ECViewRest/loadAllDistrict"
ENDPOINT_GET_DOCUMENT = "ECRestController/getDocument"
ENDPOINT_DOC_SEARCH = "ECRestController/getDocSearchPropBean"

KIND_PDF = "pdf"
KIND_DOC_LIST = "doc_list"
KIND_NIL = "nil"
KIND_OVERFLOW = "overflow"
KIND_EMPTY_200 = "empty_200"
KIND_DAILY_LIMIT = "daily_limit"
KIND_ERROR = "error"
KIND_UNREACHABLE = "unreachable"

NIL_CODES = {"1000001", "1002"}
OVERFLOW_CODES = {"1000002"}
DAILY_LIMIT_CODES = {"1015"}

_REDACT_HEADER_NAMES = frozenset({"deviceuuid", "device_uuid", "authorization"})


@dataclass
class ClassifiedRestResponse:
    kind: str
    status_code: Optional[int] = None
    content_type: str = ""
    body_len: int = 0
    pdf_bytes: Optional[bytes] = None
    doc_list: Tuple[Dict[str, Any], ...] = ()
    error_code: Optional[str] = None
    message: str = ""
    json_keys: Tuple[str, ...] = ()


@dataclass
class RestHttpError(Exception):
    kind: str
    message: str
    status_code: Optional[int] = None

    def __str__(self) -> str:
        return "%s: %s" % (self.kind, self.message)


TransportFn = Callable[[str, Dict[str, Any], Dict[str, str]], Tuple[int, Mapping[str, str], bytes]]


def redact_headers(headers: Mapping[str, str]) -> Dict[str, str]:
    """Safe copy for logs: deviceUUID and similar headers are replaced."""
    out: Dict[str, str] = {}
    for key, value in headers.items():
        if str(key).lower() in _REDACT_HEADER_NAMES:
            out[str(key)] = "[redacted]"
        else:
            out[str(key)] = value
    return out


def rest_headers(device_uuid: str, user_agent: str = BROWSER_UA) -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json, */*",
        "User-Agent": user_agent or BROWSER_UA,
        "deviceUUID": str(device_uuid),
    }


def _as_code(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if int(value) == value:
            return str(int(value))
        return str(value)
    text = str(value).strip()
    return text or None


def _codes_from_json(payload: Any) -> list[str]:
    found: list[str] = []
    if not isinstance(payload, dict):
        return found
    for key in ("errorcode", "errorCode", "serviceStatus", "status", "code", "statusCode"):
        code = _as_code(payload.get(key))
        if code:
            found.append(code)
    return found


def _decode_base64_pdf(value: Any) -> Optional[bytes]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if "base64," in text[:80]:
        text = text.split("base64,", 1)[1]
    try:
        raw = base64.b64decode(text, validate=False)
    except Exception:
        return None
    if raw.startswith(b"%PDF"):
        return raw
    return None


def classify_response(
    status_code: Optional[int],
    content_type: str,
    body: bytes,
) -> ClassifiedRestResponse:
    """Classify a REST surveyWise (or similar) response. No I/O."""
    body = body or b""
    ctype = (content_type or "").lower()
    length = len(body)

    if status_code is None:
        return ClassifiedRestResponse(
            kind=KIND_UNREACHABLE,
            status_code=None,
            content_type=ctype,
            body_len=length,
            message="no HTTP status (connection or transport failure)",
        )

    if status_code in (502, 503, 504):
        return ClassifiedRestResponse(
            kind=KIND_UNREACHABLE,
            status_code=status_code,
            content_type=ctype,
            body_len=length,
            message="gateway/upstream HTTP %s" % status_code,
        )

    if status_code == 200 and length == 0:
        return ClassifiedRestResponse(
            kind=KIND_EMPTY_200,
            status_code=status_code,
            content_type=ctype,
            body_len=0,
            message="HTTP 200 with an empty body (overflow-without-count)",
        )

    if body.startswith(b"%PDF"):
        return ClassifiedRestResponse(
            kind=KIND_PDF,
            status_code=status_code,
            content_type=ctype,
            body_len=length,
            pdf_bytes=body,
        )

    payload: Any = None
    if body:
        try:
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeError):
            payload = None

    json_keys: Tuple[str, ...] = tuple(payload.keys()) if isinstance(payload, dict) else ()

    if isinstance(payload, dict):
        for key in ("base64String", "base64string", "pdfBase64", "fileContent"):
            pdf = _decode_base64_pdf(payload.get(key))
            if pdf:
                return ClassifiedRestResponse(
                    kind=KIND_PDF,
                    status_code=status_code,
                    content_type=ctype,
                    body_len=length,
                    pdf_bytes=pdf,
                    json_keys=json_keys,
                )
        codes = _codes_from_json(payload)
        for code in codes:
            if code in DAILY_LIMIT_CODES:
                return ClassifiedRestResponse(
                    kind=KIND_DAILY_LIMIT,
                    status_code=status_code,
                    content_type=ctype,
                    body_len=length,
                    error_code=code,
                    message="daily search limit",
                    json_keys=json_keys,
                )
            if code in OVERFLOW_CODES:
                return ClassifiedRestResponse(
                    kind=KIND_OVERFLOW,
                    status_code=status_code,
                    content_type=ctype,
                    body_len=length,
                    error_code=code,
                    message="official size overflow (date-split; MailEC is not used)",
                    json_keys=json_keys,
                )
            if code in NIL_CODES:
                return ClassifiedRestResponse(
                    kind=KIND_NIL,
                    status_code=status_code,
                    content_type=ctype,
                    body_len=length,
                    error_code=code,
                    message="no documents (nil)",
                    json_keys=json_keys,
                )

    if status_code == 200 and isinstance(payload, list) and all(isinstance(item, dict) for item in payload):
        return ClassifiedRestResponse(
            kind=KIND_DOC_LIST,
            status_code=status_code,
            content_type=ctype,
            body_len=length,
            doc_list=tuple(payload),
        )

    if status_code >= 500:
        return ClassifiedRestResponse(
            kind=KIND_UNREACHABLE,
            status_code=status_code,
            content_type=ctype,
            body_len=length,
            message="HTTP %s" % status_code,
            json_keys=json_keys,
        )

    if status_code >= 400:
        return ClassifiedRestResponse(
            kind=KIND_ERROR,
            status_code=status_code,
            content_type=ctype,
            body_len=length,
            message="HTTP %s" % status_code,
            json_keys=json_keys,
        )

    return ClassifiedRestResponse(
        kind=KIND_ERROR,
        status_code=status_code,
        content_type=ctype,
        body_len=length,
        message="unclassified REST response",
        json_keys=json_keys,
    )


class RequestsTransport:
    """Live ``requests`` POST. Do not construct this from unit tests."""

    def __init__(self, timeout: float = 60.0, verify: bool = True) -> None:
        self.timeout = timeout
        self.verify = verify

    def __call__(
        self,
        url: str,
        body: Dict[str, Any],
        headers: Dict[str, str],
    ) -> Tuple[int, Mapping[str, str], bytes]:
        import requests

        try:
            resp = requests.post(
                url,
                json=body,
                headers=headers,
                timeout=self.timeout,
                verify=self.verify,
            )
        except requests.RequestException as exc:
            raise RestHttpError(KIND_UNREACHABLE, "transport failure") from exc
        return resp.status_code, resp.headers, resp.content or b""


class RestEcClient:
    """POST JSON to ``/portal/rest/`` endpoints and classify the result."""

    def __init__(
        self,
        *,
        device_uuid: str,
        transport: Optional[TransportFn] = None,
        base_url: str = EC_REST_BASE,
        user_agent: str = BROWSER_UA,
    ) -> None:
        if not device_uuid:
            raise ValueError("device_uuid is required")
        self._device_uuid = device_uuid
        self.transport = transport
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.user_agent = user_agent

    def _headers(self) -> Dict[str, str]:
        return rest_headers(self._device_uuid, self.user_agent)

    def post(self, endpoint: str, body: Dict[str, Any]) -> ClassifiedRestResponse:
        url = urljoin(self.base_url, endpoint.lstrip("/"))
        headers = self._headers()
        transport = self.transport
        if transport is None:
            transport = RequestsTransport()
        try:
            status, resp_headers, raw = transport(url, body, headers)
        except RestHttpError as exc:
            return ClassifiedRestResponse(kind=exc.kind, message=str(exc.message or exc.kind))
        except Exception:
            return ClassifiedRestResponse(
                kind=KIND_UNREACHABLE,
                message="transport failure",
            )
        content_type = ""
        try:
            content_type = resp_headers.get("Content-Type") or resp_headers.get("content-type") or ""
        except Exception:
            content_type = ""
        return classify_response(status, content_type, raw)

    def survey_wise(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_SURVEY_WISE, body)

    def load_village(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_LOAD_VILLAGE, body)

    def get_doc_search(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_DOC_SEARCH, body)

    def get_document(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_GET_DOCUMENT, body)
