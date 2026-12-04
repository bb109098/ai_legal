"""Pluggable TNREGINET captcha solvers for a device-side portal session.

The official SimpleCaptcha image is shown to the user (Tk dialog, or a CLI
prompt) only when OCR cannot solve it. The cookie jar and the typed code stay in
this process. Solvers and callers must never log, print, or write the code, cookies,
or CSRF values.

The portal captcha is always UPPERCASE: every code is forced to uppercase.

REFRESH FIRST: the image already shown on first load is never solved. Before the first
solve attempt one extra SimpleCaptcha GET is made and discarded (the same thing the page's
refresh button does), then the next fresh image is captured and solved. A refresh is a
plain image GET; it is not a search, print or download, so it is not a ledger hit.

An extension or mobile shell can install its own solver with set_captcha_solver().

AI_LEGAL_CAPTCHA_MODE:
  auto   (default) — OCR first, then the typed prompt (Tk / CLI) if a display or TTY exists.
          OCR submits at most 5 codes to checkCaptcha. A read that fails the accuracy gates
          (wrong length / low confidence / weak agreement) is NOT submitted: a fresh image is
          loaded instead (up to OCR_MAX_REJECTS times, then the best length-valid read is
          submitted without the confidence gates so the flow always ends).
  ocr    — OCR only; CAPTCHA_UNSOLVED if those attempts fail.
  manual — typed prompt only (Tk in the desktop app, CLI otherwise).

AI_LEGAL_CAPTCHA_RELAY_DIR (set by the local web app): the typed prompt becomes a file hand-off to the
browser UI (RelayCaptchaSolver) instead of a Tk dialog. Use with AI_LEGAL_CAPTCHA_MODE=manual.

Aliases: human → manual; human_then_ocr → auto. Captcha retries never trip
the search/print circuit breaker. Never log the code, cookies, or CSRF.
Per-attempt timing/outcome (no code) is appended to the gitignored data/captcha_stats.jsonl.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import uuid
from typing import Callable, Optional, Protocol

CAPTCHA_URL = "https://tnreginet.gov.in/portal/SimpleCaptcha"
CHECK_ACTION = "checkCaptcha"
# Mode: auto (default) | ocr | manual
MODE_ENV = "AI_LEGAL_CAPTCHA_MODE"
OCR_MAX_ATTEMPTS = 5          # codes actually submitted to checkCaptcha by OCR
OCR_MAX_REJECTS = 8           # extra fresh images discarded unsubmitted by the accuracy gates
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
    """UPPERCASE alphanumeric only (the portal captcha is always capitals), 4–8 chars.
    Empty string if unusable. Never logs."""
    clean = re.sub(r"[^a-zA-Z0-9]", "", raw or "").upper()
    if 4 <= len(clean) <= 8:
        return clean
    return ""


def display_available() -> bool:
    """True when a Tk window or an interactive terminal can collect a typed code."""
    if sys.platform == "win32" or relay_dir():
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


RELAY_DIR_ENV = "AI_LEGAL_CAPTCHA_RELAY_DIR"
RELAY_TIMEOUT_SECONDS = 300


class RelayCaptchaSolver:
    """Hand the official image to a local web UI through files, then wait for the typed code.

    The local web app sets AI_LEGAL_CAPTCHA_RELAY_DIR for the pipeline process. This solver writes
    ``captcha_request.png`` + ``captcha_request.json`` there, polls for ``captcha_answer.json``,
    then deletes all three. The code is typed by a person; it is never logged here.
    """

    def __init__(self, relay_dir: str, timeout: float = RELAY_TIMEOUT_SECONDS, poll: float = 0.4):
        self.dir = relay_dir
        self.timeout = timeout
        self.poll = poll

    def _paths(self):
        return (
            os.path.join(self.dir, "captcha_request.png"),
            os.path.join(self.dir, "captcha_request.json"),
            os.path.join(self.dir, "captcha_answer.json"),
        )

    def solve(self, image_bytes: bytes) -> Optional[str]:
        import json

        if not image_bytes:
            return None
        png, meta, ans = self._paths()
        os.makedirs(self.dir, exist_ok=True)
        req_id = uuid.uuid4().hex
        for p in (ans,):
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            with open(png, "wb") as fh:
                fh.write(image_bytes)
            payload = {"id": req_id, "created": time.time()}
            try:
                import progress_events
                payload.update({k: v for k, v in progress_events.get_captcha_context().items() if v})
            except Exception:
                pass
            with open(meta, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            deadline = time.time() + self.timeout
            while time.time() < deadline:
                if os.path.isfile(ans):
                    try:
                        with open(ans, "r", encoding="utf-8") as fh:
                            data = json.load(fh)
                    except (OSError, ValueError):
                        time.sleep(self.poll)
                        continue
                    if data.get("id") == req_id:
                        return sanitize_captcha_text(str(data.get("code") or "")) or None
                time.sleep(self.poll)
            return None
        finally:
            for p in (png, meta, ans):
                try:
                    os.remove(p)
                except OSError:
                    pass


def relay_dir() -> str:
    return (os.environ.get(RELAY_DIR_ENV) or "").strip()


def human_solver() -> CaptchaSolver:
    if relay_dir():
        return RelayCaptchaSolver(relay_dir())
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
    """OCR an already-fetched official image with the accuracy-first pipeline
    (ec_captcha_ocr: multi-variant preprocessing, A-Z whitelist decode, consensus, confidence
    gates). Returns an UPPERCASE code, or None when the read is rejected. Never verifies or logs it."""
    if not image_bytes:
        return None
    try:
        from ec_captcha_ocr import get_default_solver
        return sanitize_captcha_text(get_default_solver()(image_bytes)) or None
    except Exception:
        return None


def refresh_captcha(session, timeout: int = 12) -> bool:
    """Ask the portal for a new captcha image and discard it (same as the page's refresh button).
    A plain SimpleCaptcha GET: not a search/print/download, so no ledger hit. True if it answered 200."""
    try:
        return bool(fetch_captcha_image(session, timeout=timeout))
    except Exception:
        return False


def _note_captcha_retry(ledger) -> None:
    if ledger is None:
        return
    try:
        if hasattr(ledger, "note_captcha_retry"):
            ledger.note_captcha_retry()
    except Exception:
        return


def _ocr_decision(solver_fn):
    d = getattr(solver_fn, "last_decision", None)
    return d if d is not None and hasattr(d, "reason") else None


def _attempt(session, csrf: str, solver_fn, log, attempt: int, total: int, label: str,
             ledger=None, sid: str = ""):
    """One fresh official image -> solver_fn(image_bytes) -> (gate) -> checkCaptcha.

    Returns (code_or_None, outcome). outcome is one of: accepted, rejected (portal said no),
    verify_error, fetch_failed, empty_image, solver_error, no_code, ocr_unavailable, or
    reject_<reason> (the accuracy gates declined to submit; costs one image GET, no check POST).
    Never logs the code. Appends a code-free stats line."""
    from ec_captcha_stats import record_event, collect_accepted_sample
    ev = {"session": sid, "mode": label, "attempt": attempt, "submitted": False}
    t_start = time.perf_counter()

    def _done(code, outcome):
        ev["outcome"] = outcome
        ev["total_ms"] = round((time.perf_counter() - t_start) * 1000)
        record_event(ev)
        return code, outcome

    log(f"[*] Captcha {label} attempt {attempt}/{total}...")
    t0 = time.perf_counter()
    try:
        image = fetch_captcha_image(session)
    except Exception:
        ev["fetch_ms"] = round((time.perf_counter() - t0) * 1000)
        log(f"[!] Could not fetch the official captcha image (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return _done(None, "fetch_failed")
    ev["fetch_ms"] = round((time.perf_counter() - t0) * 1000)
    if not image:
        log(f"[!] Empty captcha image (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return _done(None, "empty_image")
    t1 = time.perf_counter()
    try:
        raw = solver_fn(image)
    except Exception:
        ev["solve_ms"] = round((time.perf_counter() - t1) * 1000)
        log(f"[!] Captcha {label} solver failed (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return _done(None, "solver_error")
    ev["solve_ms"] = round((time.perf_counter() - t1) * 1000)
    dec = _ocr_decision(solver_fn)
    if dec is not None:
        ev.update({"read_len": dec.length, "mean_conf": round(dec.mean_conf, 2), "min_conf": round(dec.min_conf, 2),
                   "agreement": round(dec.agreement, 2), "variants": dec.n_variants, "reads": dec.n_reads,
                   "ms_pre": round(dec.ms_preprocess), "ms_ocr": round(dec.ms_ocr), "gate": dec.reason})
    code = sanitize_captcha_text(raw)
    if not code:
        reason = dec.reason if dec is not None else "no_code"
        if reason == "ocr_unavailable":
            log("[!] OCR engine is not available on this computer (install rapidocr-onnxruntime, opencv, numpy).")
            return _done(None, "ocr_unavailable")
        if dec is not None:
            log(f"[!] OCR read rejected by the accuracy gate ({reason}); loading a fresh image instead of submitting a likely-wrong code (attempt {attempt}/{total}).")
            return _done(None, f"reject_{reason}")
        log(f"[!] No captcha code from {label} (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return _done(None, "no_code")
    ev["submitted"] = True
    t2 = time.perf_counter()
    try:
        ok = verify_captcha(session, csrf, code)
    except Exception:
        ev["verify_ms"] = round((time.perf_counter() - t2) * 1000)
        log(f"[!] Captcha verification request failed (attempt {attempt}/{total}).")
        _note_captcha_retry(ledger)
        return _done(None, "verify_error")
    ev["verify_ms"] = round((time.perf_counter() - t2) * 1000)
    if ok:
        ev["code_len"] = len(code)
        ev["code_has_digit"] = any(c.isdigit() for c in code)
        try:
            collect_accepted_sample(image, code)
        except Exception:
            pass
        log(f"[+] Captcha accepted ({label}, attempt {attempt}/{total}).")
        return _done(code, "accepted")
    log(f"[!] Captcha not accepted ({label}, attempt {attempt}/{total}); loading a new official image.")
    _note_captcha_retry(ledger)
    return _done(None, "rejected")


def _fetch_and_solve(session, csrf: str, solver_fn, log, attempt: int, total: int, label: str, ledger=None) -> Optional[str]:
    """Backward-compatible wrapper: returns the accepted code or None."""
    return _attempt(session, csrf, solver_fn, log, attempt, total, label, ledger)[0]


_SUBMITTED_OUTCOMES = ("rejected", "verify_error")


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

    1. REFRESH FIRST: the image shown on first load is discarded; one extra SimpleCaptcha GET.
    2. OCR: up to OCR_MAX_ATTEMPTS submitted codes. Reads that fail the accuracy gates are not
       submitted; a fresh image is fetched (at most OCR_MAX_REJECTS times, then the gates are
       relaxed so the flow still ends).
    3. Typed prompt fallback (Tk / CLI) when allowed.

    An installed/injected solver is used as the typed-prompt solver (and, in manual mode, as the
    only solver). Returns the accepted code, or None (caller should treat that as
    CAPTCHA_UNSOLVED). Never logs the code."""
    def log(m):
        if log_callback:
            log_callback(m)
        else:
            print(m)

    mode = captcha_mode()
    installed = captcha_solver or get_captcha_solver()
    ocr = ocr_fn
    if ocr is None:
        try:
            from ec_captcha_ocr import get_default_solver
            ocr = get_default_solver()
        except Exception:
            ocr = ocr_solve_image
    typed = human or installed or human_solver()
    sid = uuid.uuid4().hex[:8]

    # Injected solver in tests / extension: honour it as the human (typed) solver.
    # auto still tries OCR first unless the caller is in manual mode.
    if mode == "manual" and installed is not None:
        typed = installed

    # Refresh first (all modes): never solve or show the image that came with the page load.
    if refresh_captcha(session):
        log("[*] Captcha refreshed; the first-load image is discarded and a fresh one will be captured.")
    else:
        log("[*] Captcha refresh request did not answer; continuing with a fresh image fetch.")

    if mode in ("auto", "ocr"):
        log(f"[*] Captcha mode: {mode} (OCR first, up to {OCR_MAX_ATTEMPTS} submitted attempt(s); "
            f"low-confidence reads are refreshed, not submitted; codes are not logged).")
        submitted, rejects, ocr_ok = 0, 0, True
        if hasattr(ocr, "relaxed"):
            ocr.relaxed = False
        while submitted < OCR_MAX_ATTEMPTS:
            relaxed = rejects >= OCR_MAX_REJECTS
            if hasattr(ocr, "relaxed"):
                ocr.relaxed = relaxed
            code, outcome = _attempt(session, csrf, ocr, log, submitted + 1, OCR_MAX_ATTEMPTS, "OCR", ledger, sid)
            if code:
                if hasattr(ocr, "relaxed"):
                    ocr.relaxed = False
                return code
            if outcome == "ocr_unavailable":
                ocr_ok = False
                break
            if outcome in _SUBMITTED_OUTCOMES or relaxed:
                submitted += 1          # a real submission (or, past the reject cap, a spent try)
            else:
                rejects += 1            # unsubmitted reject / fetch problem: cost = one image GET
        if hasattr(ocr, "relaxed"):
            ocr.relaxed = False
        if mode == "ocr":
            log(f"[!] CAPTCHA_UNSOLVED: OCR failed ({submitted} submitted, {rejects} refreshed).")
            return None
        if ocr_ok:
            log(f"[*] OCR did not succeed after {submitted} submitted attempt(s); falling back to a typed prompt.")
        else:
            log("[*] OCR is unavailable; falling back to a typed prompt.")

    if mode == "manual":
        log("[*] Captcha mode: manual (typed official image; codes are not logged).")

    if not display_available() and human is None and installed is None:
        log("[!] CAPTCHA_UNSOLVED: no display or interactive terminal for a typed captcha.")
        return None

    for attempt in range(1, HUMAN_MAX_ATTEMPTS + 1):
        def _human_fn(image, _s=typed):
            return _s.solve(image)
        log("[*] Official TNREGINET captcha loaded. Type the code in the prompt (capital letters; it is not written to the log).")
        code, _ = _attempt(session, csrf, _human_fn, log, attempt, HUMAN_MAX_ATTEMPTS, "typed", ledger, sid)
        if code:
            return code
    log(f"[!] CAPTCHA_UNSOLVED: typed prompt did not succeed after {HUMAN_MAX_ATTEMPTS} attempt(s).")
    return None
