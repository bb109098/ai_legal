"""
Strip cookies, tokens, captcha, and other secrets from a browser HAR
before anything is stored in the repo or committed.

Ground-truth HARs of a manual EC search+download should be dropped in
_capture/ (ignored by git). This tool writes a redacted copy under
_capture/sanitized/. Never commit the raw file.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[REDACTED]"

# Header names (lowercase) and cookie/query/post keys that must never be kept.
SECRET_HEADERS = {
    "cookie", "set-cookie", "authorization", "proxy-authorization",
    "x-csrf-token", "x-xsrf-token", "x-auth-token",
}
SECRET_KEYS = {
    "_csrf", "csrf", "csrftoken", "csrf_token", "authToken", "authtoken",
    "captcha", "captcha_val", "txt_Captcha", "incCaptcha",
    "jsessionid", "sessionid", "session_id", "phpsessid",
    "password", "passwd", "otp", "authorization",
}

_SECRET_KEY_RE = re.compile(
    r"(csrf|token|captcha|auth|session|cookie|password|passwd|secret|jsessionid)",
    re.I,
)


def _is_secret_key(name: str) -> bool:
    n = (name or "").strip()
    if n.lower() in {k.lower() for k in SECRET_KEYS} or n.lower() in SECRET_HEADERS:
        return True
    return bool(_SECRET_KEY_RE.search(n))


def _redact_url(url: str) -> str:
    if not url:
        return url
    parts = urlsplit(url)
    if not parts.query:
        return url
    q = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        q.append((k, REDACTED if _is_secret_key(k) else v))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q, doseq=True), parts.fragment))


def _redact_headers(headers: Any) -> Any:
    if not isinstance(headers, list):
        return headers
    out = []
    for h in headers:
        if not isinstance(h, dict):
            out.append(h)
            continue
        name = str(h.get("name") or "")
        item = dict(h)
        if name.lower() in SECRET_HEADERS or _is_secret_key(name):
            item["value"] = REDACTED
        out.append(item)
    return out


def _redact_params(params: Any) -> Any:
    if not isinstance(params, list):
        return params
    out = []
    for p in params:
        if not isinstance(p, dict):
            out.append(p)
            continue
        item = dict(p)
        if _is_secret_key(str(item.get("name") or "")):
            item["value"] = REDACTED
        out.append(item)
    return out


def _redact_post_text(text: str) -> str:
    if not text or "=" not in text:
        return text
    try:
        pairs = parse_qsl(text, keep_blank_values=True)
    except Exception:
        return text
    return urlencode(
        [(k, REDACTED if _is_secret_key(k) else v) for k, v in pairs],
        doseq=True,
    )


def sanitize_har_obj(obj: Any) -> Tuple[Any, int]:
    """Return (sanitized, redaction_count)."""
    count = 0

    def walk(node: Any) -> Any:
        nonlocal count
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                kl = str(k).lower()
                if kl in ("url", "urlstring"):
                    new = _redact_url(str(v or ""))
                    if new != v:
                        count += 1
                    out[k] = new
                elif kl in ("headers", "responseheaders", "requestheaders"):
                    before = json.dumps(v, default=str)
                    red = _redact_headers(v)
                    if json.dumps(red, default=str) != before:
                        count += 1
                    out[k] = red
                elif kl in ("querystring", "params", "cookies"):
                    if kl == "cookies" and isinstance(v, list):
                        red = []
                        for c in v:
                            if isinstance(c, dict):
                                item = dict(c)
                                item["value"] = REDACTED
                                red.append(item)
                                count += 1
                            else:
                                red.append(c)
                        out[k] = red
                    else:
                        before = json.dumps(v, default=str)
                        red = _redact_params(v)
                        if json.dumps(red, default=str) != before:
                            count += 1
                        out[k] = red
                elif kl in ("text", "postdata", "payload") and isinstance(v, str):
                    new = _redact_post_text(v)
                    if new != v:
                        count += 1
                    out[k] = new
                elif _is_secret_key(str(k)) and isinstance(v, str):
                    out[k] = REDACTED
                    count += 1
                else:
                    out[k] = walk(v)
            # request/response convenience
            if "postData" in out and isinstance(out["postData"], dict):
                pd = dict(out["postData"])
                if "params" in pd:
                    pd["params"] = _redact_params(pd.get("params"))
                if "text" in pd and isinstance(pd["text"], str):
                    new = _redact_post_text(pd["text"])
                    if new != pd["text"]:
                        count += 1
                    pd["text"] = new
                out["postData"] = pd
            return out
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(obj), count


def sanitize_har_file(src: str, dest: str = "") -> Dict[str, Any]:
    src = os.path.abspath(src)
    with open(src, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    cleaned, n = sanitize_har_obj(raw)
    if not dest:
        base_dir = os.path.dirname(src)
        parent = os.path.dirname(base_dir) if os.path.basename(base_dir).lower() in {"raw", "sanitized"} else base_dir
        dest_dir = os.path.join(parent, "sanitized")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.basename(src))
        if os.path.abspath(dest) == src:
            root, ext = os.path.splitext(src)
            dest = root + ".sanitized" + ext
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(cleaned, fh, indent=2, ensure_ascii=False)
    return {"source": src, "dest": dest, "redactions": n}


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if not args or args[0] in {"-h", "--help"}:
        print("Usage: python -m ec_har_sanitize <input.har> [output.har]")
        print("Writes a redacted HAR (cookies, CSRF, captcha, auth stripped).")
        return 0
    src = args[0]
    dest = args[1] if len(args) > 1 else ""
    info = sanitize_har_file(src, dest)
    print(f"Sanitized {info['source']} -> {info['dest']} ({info['redactions']} redactions)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
