"""Pluggable TNREGINET captcha solvers for a device-side portal session.

The official SimpleCaptcha image is shown to the user (Tk dialog, or a CLI
prompt). The cookie jar and the typed code stay in this process. Solvers and
callers must never log, print, or write the code, cookies, or CSRF values.

An extension or mobile shell can install its own solver with set_captcha_solver().

AI_LEGAL_CAPTCHA_MODE:
  auto   (default) — OCR first (fresh image + checkCaptcha, up to 5 attempts),
          then the typed prompt (Tk / CLI) if a display or TTY is available.
  ocr    — OCR only; CAPTCHA_UNSOLVED if those attempts fail.
  manual — typed prompt only (Tk in the desktop app, CLI otherwise).

Aliases: human → manual; human_then_ocr → auto. Captcha retries never trip
the search/print circuit breaker. Never log the code, cookies, or CSRF.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from typing import Callable, Optional, Protocol

CAPTCHA_URL = "https://tnreginet.gov.in/portal/SimpleCaptcha"
CHECK_ACTION = "checkCaptcha"
# Mode: auto (default) | ocr | manual
MODE_ENV = "AI_LEGAL_CAPTCHA_MODE"
OCR_MAX_ATTEMPTS = 5
HUMAN_MAX_ATTEMPTS = 5
CAPTCHA_UNSOLVED = "CAPTCHA_UNSOLVED"
_MODE_ALIASES = {"human": "manual", "human_then_ocr": "auto"}

_installed_solver: Optional["CaptchaSolver"] = None


class CaptchaSolver(Protocol):
    """Return the user's (or OCR's) captcha text for the given official image bytes."""

    def solve(self, image_bytes: bytes) -> Optional[str]:
        ...


def set_captcha_solver(solver: Optional[CaptchaSolver]) -> None:
    """Install a process-level solver (desktop app, tests, later extension/mobile)."""
    global _installed_solver
    _installed_solver = solver


def get_captcha_solver() -> Optional[CaptchaSolver]:
    return _installed_solver


def captcha_mode() -> str:
    raw = (os.environ.get(MODE_ENV) or "").strip().lower().replace("-", "_")
    raw = _MODE_ALIASES.get(raw, raw)
    if raw in ("auto", "ocr", "manual"):
        return raw
    return "auto"


def sanitize_captcha_text(raw: Optional[str]) -> str:
    """Alphanumeric only, 4–8 chars. Empty string if unusable. Never logs."""
    clean = re.sub(r"[^a-zA-Z0-9]", "", raw or "")
    if 4 <= len(clean) <= 8:
        return clean
    return ""


def display_available() -> bool:
    """True when a Tk window or an interactive terminal can collect a typed code."""
    if sys.platform == "win32":
        return True
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return True
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        return False


class FixedSolver:
    """Test double. Production code must not use this with a real portal."""

    def __init__(self, code: str):
        self.code = code
        self.calls = 0

    def solve(self, image_bytes: bytes) -> Optional[str]:
        self.calls += 1
        if not image_bytes:
            return None
        return self.code


class CliCaptchaSolver:
    """Write the official image to a temp file, ask the user to type the code, delete the file."""

    def solve(self, image_bytes: bytes) -> Optional[str]:
        if not image_bytes:
            return None
        path = None
        try:
            fd, path = tempfile.mkstemp(prefix="tnreginet_captcha_", suffix=".png")
            os.close(fd)
            with open(path, "wb") as fh:
                fh.write(image_bytes)
            print("A TNREGINET captcha image was written to:")
            print(f"  {path}")
            print("Open that file, type the code below, then press Enter.")
            print("The file is deleted afterwards. Do not share the image or the code.")
            try:
                typed = input("Captcha code: ")
            except EOFError:
                return None
            return sanitize_captcha_text(typed) or None
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass


class TkCaptchaSolver:
    """Modal Tk dialog showing the official captcha image. No portal calls."""

    def solve(self, image_bytes: bytes) -> Optional[str]:
        if not image_bytes:
            return None
        try:
            import tkinter as tk
            from tkinter import ttk
        except Exception:
            return CliCaptchaSolver().solve(image_bytes)

        result = {"code": None}
        path = None
        try:
            fd, path = tempfile.mkstemp(prefix="tnreginet_captcha_", suffix=".png")
            os.close(fd)
            with open(path, "wb") as fh:
                fh.write(image_bytes)

            root = tk.Tk()
            root.title("TNREGINET captcha")
            root.resizable(False, False)
            frm = ttk.Frame(root, padding=12)
            frm.pack(fill="both", expand=True)
            ttk.Label(
                frm,
                text="Type the code from the official TNREGINET image.\n"
                     "The code stays on this computer and is not written to the log.",
                justify="left",
            ).pack(anchor="w", pady=(0, 8))
            try:
                img = tk.PhotoImage(file=path)
                lbl = ttk.Label(frm, image=img)
                lbl.image = img  # keep a reference
                lbl.pack(pady=4)
            except tk.TclError:
                ttk.Label(
                    frm,
                    text="Could not render the image here. It was saved at:\n" + path,
                    justify="left",
                ).pack(anchor="w")
            var = tk.StringVar()
            entry = ttk.Entry(frm, textvariable=var, width=16, font=("Segoe UI", 16))
            entry.pack(pady=8)
            entry.focus_set()

            def _submit(_event=None):
                result["code"] = sanitize_captcha_text(var.get()) or None
                root.destroy()

            def _cancel():
                result["code"] = None
                root.destroy()

            btns = ttk.Frame(frm)
            btns.pack(pady=(4, 0))
            ttk.Button(btns, text="OK", command=_submit).pack(side="left", padx=4)
            ttk.Button(btns, text="Cancel", command=_cancel).pack(side="left", padx=4)
            root.bind("<Return>", _submit)
            root.bind("<Escape>", lambda e: _cancel())
            root.protocol("WM_DELETE_WINDOW", _cancel)
            root.mainloop()
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return result["code"]


def human_solver() -> CaptchaSolver:
    if sys.platform == "win32" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return TkCaptchaSolver()
    return CliCaptchaSolver()


def ocr_solve_on_session(session, csrf: str, log_callback: Optional[Callable[[str], None]] = None) -> Optional[str]:
    """Optional RapidOCR fallback already present on EngineACore. Does not log the code."""
    try:
        from engine_a_core import EngineACore
        return EngineACore.solve_captcha(session, csrf, log_callback=log_callback)
    except Exception:
        return None


def resolve_solver() -> CaptchaSolver:
    if _installed_solver is not None:
        return _installed_solver
    mode = captcha_mode()
    if mode == "ocr":
        return CliCaptchaSolver()  # unused; auto/ocr call ocr_solve_image instead
    return human_solver()


def fetch_captcha_image(session, timeout: int = 12) -> bytes:
    """GET the official SimpleCaptcha on the existing device-side session."""
    # verify follows the existing portal client (session may already relax TLS).
    resp = session.get(CAPTCHA_URL, timeout=timeout, verify=False)
    content = getattr(resp, "content", b"") or b""
    if getattr(resp, "status_code", 0) != 200 or not content:
        return b""
    return content


def verify_captcha(session, csrf: str, code: str, timeout: int = 10, base_url: str = "") -> bool:
    """POST checkCaptcha. Returns True only when the body contains '#true'. Never logs the code."""
    clean = sanitize_captcha_text(code)
    if not clean:
        return False
    from engine_a_core import EngineACore
    url = (
        f"{base_url or EngineACore.BASE_URL}?requestType=ApplicationRH"
        f"&actionVal={CHECK_ACTION}&queryType=Select&screenId=114"
        f"&captcha_val={clean}"
    )
    resp = session.post(url, data={"_csrf": csrf or ""}, timeout=timeout, verify=False)
    text = getattr(resp, "text", "") or ""
    return "#true" in text

def ocr_solve_image(image_bytes: bytes) -> Optional[str]:
    """Single-shot RapidOCR on an already-fetched official image. Never verifies or logs the code."""
    if not image_bytes:
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR
        import cv2
        import numpy as np
    except ImportError:
        return None
    try:
        ocr = RapidOCR()
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return None
        scaled = cv2.resize(img, (img.shape[1] * 3, img.shape[0] * 3), interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(scaled, cv2.COLOR_BGR2GRAY)
        _, bin_inv = cv2.threshold(gray, 120, 255, cv2.THRESH_BINARY_INV)
        for prep in (scaled, gray, bin_inv):
            res, _ = ocr(prep, use_det=False)
            if res and res[0]:
                clean = sanitize_captcha_text(res[0][0])
                if clean:
                    return clean
    except Exception:
        return None
    return None


def _note_captcha_retry(ledger) -> None:
    if ledger is None:
        return
    try:
        if hasattr(ledger, "note_captcha_retry"):
            ledger.note_captcha_retry()
    except Exception:
        return


def _fetch_and_solve(session, csrf: str, solver_fn, log, attempt: int, total: int, label: str, ledger=None) -> Optional[str]:
    """Fresh official image, solver_fn(image_bytes)->code, checkCaptcha. Never logs the code."""
    log(f"[*] Captcha {label} attempt {attempt}/{total}...")
    try:
        image = fetch_captcha_image(session)
    except Exception:
        log(f"[!] Could not fetch the official captcha image (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return None
    if not image:
        log(f"[!] Empty captcha image (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return None
    try:
        raw = solver_fn(image)
    except Exception:
        log(f"[!] Captcha {label} solver failed (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return None
    code = sanitize_captcha_text(raw)
    if not code:
        log(f"[!] No captcha code from {label} (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return None
    try:
        if verify_captcha(session, csrf, code):
            log(f"[+] Captcha accepted ({label}, attempt {attempt}/{total}).")
            return code
    except Exception:
        log(f"[!] Captcha verification request failed (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return None
    log(f"[!] Captcha not accepted ({label}, attempt {attempt}/{total}); loading a new official image.")
    _note_captcha_retry(ledger)
    return None


def solve_and_verify_session_captcha(
    session,
    csrf: str,
    log_callback: Optional[Callable[[str], None]] = None,
    captcha_solver: Optional[CaptchaSolver] = None,
    ledger=None,
    ocr_fn: Optional[Callable[[bytes], Optional[str]]] = None,
    human: Optional[CaptchaSolver] = None,
) -> Optional[str]:
    """Device-side captcha: auto (OCR then human), ocr only, or manual prompt.

    An installed/injected solver is used as the typed-prompt solver (and, in
    manual mode, as the only solver). Returns the accepted code, or None
    (caller should treat that as CAPTCHA_UNSOLVED). Never logs the code.
    """
    def log(m):
        if log_callback:
            log_callback(m)
        else:
            print(m)

    mode = captcha_mode()
    installed = captcha_solver or get_captcha_solver()
    ocr = ocr_fn or ocr_solve_image
    typed = human or installed or human_solver()

    # Injected solver in tests / extension: honour it as the human (typed) solver.
    # auto still tries OCR first unless the caller is in manual mode.
    if mode == "manual" and installed is not None:
        typed = installed

    if mode in ("auto", "ocr"):
        log(f"[*] Captcha mode: {mode} (OCR first, up to {OCR_MAX_ATTEMPTS} attempt(s); codes are not logged).")
        for attempt in range(1, OCR_MAX_ATTEMPTS + 1):
            code = _fetch_and_solve(session, csrf, ocr, log, attempt, OCR_MAX_ATTEMPTS, "OCR", ledger)
            if code:
                return code
        if mode == "ocr":
            log(f"[!] CAPTCHA_UNSOLVED: OCR failed after {OCR_MAX_ATTEMPTS} attempt(s).")
            return None
        log(f"[*] OCR did not succeed after {OCR_MAX_ATTEMPTS} attempt(s); falling back to a typed prompt.")

    if mode == "manual":
        log("[*] Captcha mode: manual (typed official image; codes are not logged).")

    if not display_available() and human is None and installed is None:
        log("[!] CAPTCHA_UNSOLVED: no display or interactive terminal for a typed captcha.")
        return None

    for attempt in range(1, HUMAN_MAX_ATTEMPTS + 1):
        def _human_fn(image, _s=typed):
            return _s.solve(image)
        log("[*] Official TNREGINET captcha loaded. Type the code in the prompt — it is not written to the log.")
        code = _fetch_and_solve(session, csrf, _human_fn, log, attempt, HUMAN_MAX_ATTEMPTS, "typed", ledger)
        if code:
            return code
    log(f"[!] CAPTCHA_UNSOLVED: typed prompt did not succeed after {HUMAN_MAX_ATTEMPTS} attempt(s).")
    return None
