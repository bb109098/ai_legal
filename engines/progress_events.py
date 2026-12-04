"""Customer-facing progress events and the confirmation hand-off between the pipeline and the web app.

The local web app starts the pipeline as a child process and sets two environment variables:

* ``AI_LEGAL_PROGRESS_FILE``: a JSON-lines file the pipeline appends events to. The web page reads it.
* ``AI_LEGAL_CAPTCHA_RELAY_DIR``: the existing hand-off folder. The confirmation question uses the
  same file pattern as the captcha (a request file, then an answer file with the same id).

Without those variables (plain command line use) events are dropped and the confirmation is treated
as "yes", so the pipeline behaves as it always did.

Events carry only what a customer may see: step number, plain sentences, names, dates, document
numbers, survey numbers and counts. No tokens, cookies, captcha codes or file hashes.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

PROGRESS_ENV = "AI_LEGAL_PROGRESS_FILE"
RELAY_ENV = "AI_LEGAL_CAPTCHA_RELAY_DIR"
CONFIRM_TIMEOUT_SECONDS = 300

STEP_PROPERTY = 1
STEP_CHAIN = 2
STEP_PLAN = 3
STEP_COLLECT = 4
STEP_REPORT = 5
STEP_NAMES = {
    STEP_PROPERTY: "Confirm your property",
    STEP_CHAIN: "Trace the ownership chain",
    STEP_PLAN: "Plan the record search",
    STEP_COLLECT: "Collect the records",
    STEP_REPORT: "Prepare your report",
}

CONFIRM_IMAGE = "confirm_captcha.png"
CONFIRM_YES = "yes"
CONFIRM_NO = "no"
CONFIRM_TIMEOUT = "timeout"

_lock = threading.Lock()
_seq = {"n": 0}
_captcha_context: Dict[str, str] = {}
_confirm_extra: Dict[str, str] = {}


def progress_path() -> str:
    return (os.environ.get(PROGRESS_ENV) or "").strip()


def relay_dir() -> str:
    return (os.environ.get(RELAY_ENV) or "").strip()


def emit(kind: str, **data: Any) -> None:
    """Append one event. Never raises: progress must not break a case."""
    path = progress_path()
    if not path:
        return
    try:
        with _lock:
            _seq["n"] += 1
            row = {"seq": _seq["n"], "t": round(time.time(), 3), "kind": kind}
            row.update(data)
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def step(number: int, message: str) -> None:
    emit("step", step=int(number), name=STEP_NAMES.get(int(number), ""), message=message)


def note(message: str) -> None:
    emit("note", message=message)


def read_events(path: str, after: int = 0) -> List[Dict[str, Any]]:
    """Events with ``seq`` greater than ``after``. Bad lines are skipped."""
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and int(row.get("seq") or 0) > after:
                    rows.append(row)
    except OSError:
        return []
    return rows


def set_captcha_context(purpose: str, item: str = "") -> None:
    """Plain sentence shown beside the next security-code image. Cleared with clear_captcha_context."""
    _captcha_context["purpose"] = str(purpose or "")
    _captcha_context["item"] = str(item or "")


def clear_captcha_context() -> None:
    _captcha_context.clear()


def get_captcha_context() -> Dict[str, str]:
    return dict(_captcha_context)


def _confirm_paths(directory: str):
    return (
        os.path.join(directory, "confirm_request.json"),
        os.path.join(directory, "confirm_answer.json"),
    )


def take_confirm_code() -> str:
    """The security code typed on the confirmation card (read once, then cleared). Never logged."""
    code = _confirm_extra.get("code", "")
    _confirm_extra.clear()
    return code


def wait_for_confirmation(
    card: Dict[str, Any],
    timeout: float = CONFIRM_TIMEOUT_SECONDS,
    poll: float = 0.4,
    captcha_png: Optional[bytes] = None,
) -> str:
    """Show the property card to the customer and wait for yes or no.

    Returns ``yes``, ``no`` or ``timeout``. With no relay folder (command line use) returns ``yes``.
    Only an explicit ``yes`` continues the case; a timeout or ``no`` must stop it.

    ``captcha_png`` is the official website security-code image shown at the end of the card. The code
    the customer types with their answer is returned once by ``take_confirm_code``.
    """
    directory = relay_dir()
    _confirm_extra.clear()
    if not directory:
        return CONFIRM_YES
    request, answer = _confirm_paths(directory)
    image_path = os.path.join(directory, CONFIRM_IMAGE)
    request_id = uuid.uuid4().hex
    os.makedirs(directory, exist_ok=True)
    for stale in (answer,):
        try:
            os.remove(stale)
        except OSError:
            pass
    try:
        has_captcha = bool(captcha_png)
        if has_captcha:
            with open(image_path, "wb") as fh:
                fh.write(captcha_png)
        tmp = request + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"id": request_id, "created": time.time(), "card": card,
                       "captcha": has_captcha}, fh, ensure_ascii=False)
        os.replace(tmp, request)
        emit("awaiting_confirmation", id=request_id)
        deadline = time.time() + float(timeout)
        while time.time() < deadline:
            if os.path.isfile(answer):
                try:
                    with open(answer, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    time.sleep(poll)
                    continue
                if data.get("id") == request_id:
                    if data.get("answer") == CONFIRM_YES:
                        _confirm_extra["code"] = str(data.get("code") or "")
                        return CONFIRM_YES
                    return CONFIRM_NO
            time.sleep(poll)
        return CONFIRM_TIMEOUT
    finally:
        for path in (request, answer, request + ".tmp", image_path):
            try:
                os.remove(path)
            except OSError:
                pass
