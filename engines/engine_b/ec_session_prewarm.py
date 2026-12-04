"""Open the website EC session before the confirmation card so its security code can be typed there.

The main deed is fetched over the captcha-free REST route. The website is only needed later, to
count records per period (which fixes the date ranges). Opening that session here lets the customer
type its security code once, together with "Yes, this is the property", so the count starts at once
instead of stopping to ask for a code.

Flow: ``prepare`` opens the page and fetches the official captcha image (no search, no download);
``finish`` verifies the typed code on the same cookie jar and parks the session on
``ECPortalClient`` for the first website count to reuse. Anything that goes wrong returns None/False
and the normal route (OCR, then the typed prompt, then REST fallback) takes over unchanged.
Codes, cookies and tokens are never logged.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional


def prepare(log_callback: Optional[Callable[[str], None]] = None) -> Optional[Dict[str, Any]]:
    """Return {'session', 'ss', 'image'} or None when the website session could not be opened."""
    from ec_portal_client import ECPortalClient
    from ec_captcha import fetch_captcha_image

    def log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    session = None
    try:
        session = ECPortalClient.create_session()
        page = ECPortalClient.open_ec_page(session, log_callback=log_callback)
        if not page.get("csrf_token"):
            raise RuntimeError("no csrf token on the EC search page")
        image = fetch_captcha_image(session)
        if not image:
            raise RuntimeError("empty captcha image")
        return {"session": session, "ss": page, "image": image}
    except Exception as exc:
        log(f"[!] Could not pre-open the website session ({type(exc).__name__}); the security code will be asked later if needed.")
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        return None


def finish(prepared: Optional[Dict[str, Any]], code: str,
           log_callback: Optional[Callable[[str], None]] = None) -> bool:
    """Verify the typed code and park the session for reuse. False means: ask again later."""
    from ec_portal_client import ECPortalClient
    from ec_captcha import sanitize_captcha_text, verify_captcha

    def log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    if not prepared:
        return False
    clean = sanitize_captcha_text(code)
    if not clean:
        discard(prepared)
        return False
    try:
        ok = verify_captcha(prepared["session"], prepared["ss"]["csrf_token"], clean)
    except Exception:
        ok = False
    if not ok:
        log("[!] The security code typed on the property card was not accepted; it will be asked again when needed.")
        discard(prepared)
        return False
    ss = dict(prepared["ss"])
    ss["captcha_code"] = clean
    ECPortalClient.set_primed_session(prepared["session"], ss)
    log("[+] Security code accepted; this website session will be reused for the record count.")
    return True


def discard(prepared: Optional[Dict[str, Any]]) -> None:
    if not prepared:
        return
    try:
        prepared["session"].close()
    except Exception:
        pass
