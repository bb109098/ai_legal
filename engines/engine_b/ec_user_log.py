"""Quiet one-line-per-window user log plus a detailed debug log."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional


def _now() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Calcutta")).strftime("%H:%M:%S")
    except Exception:
        return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M:%S")


class RunLogger:
    """Writes run/user.log (quiet) and _debug/debug.log (everything)."""

    def __init__(self, user_path: str, debug_path: str, also: Optional[Callable[[str], None]] = None):
        self.user_path = user_path
        self.debug_path = debug_path
        self.also = also
        self.user_lines = []
        self.debug_lines = []
        for p in (user_path, debug_path):
            if p:
                os.makedirs(os.path.dirname(os.path.abspath(p)) or ".", exist_ok=True)

    def _write(self, path: str, line: str) -> None:
        if not path:
            return
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line if line.endswith("\n") else line + "\n")

    def user(self, message: str) -> None:
        line = f"{_now()}  {message}".rstrip()
        self.user_lines.append(line)
        self._write(self.user_path, line)
        self._write(self.debug_path, line)
        if self.also:
            self.also(line if line.endswith("\n") else line + "\n")

    def debug(self, message: str) -> None:
        text = message if message.endswith("\n") else message + "\n"
        # Keep timestamps only when the caller didn't already prefix one
        if not text[:2].isdigit():
            text = f"{_now()}  {text}"
        self.debug_lines.append(text.rstrip())
        self._write(self.debug_path, text.rstrip())
        if self.also:
            self.also(text if text.endswith("\n") else text + "\n")

    def summary(self, lines) -> None:
        block = ["", "======= RUN SUMMARY ======="] + [str(x) for x in lines] + ["======= END SUMMARY =======", ""]
        for line in block:
            self.user(line) if line.startswith("=======") or line == "" else self.user(line)
