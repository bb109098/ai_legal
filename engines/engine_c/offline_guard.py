"""Hard offline guard for analysis-only runs.

``--analyze-only`` promises zero portal calls. Rather than rely on that being true of every code
path, ``blocked_network()`` makes any attempt to open a network connection raise, so a stray
call fails loudly instead of silently reaching a live portal.
"""
from __future__ import annotations

import contextlib
import socket
from typing import Iterator, List


class OfflineViolation(RuntimeError):
    """Raised when code tries to use the network inside an offline-only section."""


@contextlib.contextmanager
def blocked_network() -> Iterator[List[str]]:
    """Block outbound connections and name resolution. Yields the list of blocked attempts."""
    attempts: List[str] = []

    def _deny(what: str):
        def _raiser(*args, **kwargs):
            attempts.append(what)
            raise OfflineViolation(f"network access blocked in offline analysis ({what})")
        return _raiser

    originals = {
        "socket.socket.connect": socket.socket.connect,
        "socket.socket.connect_ex": socket.socket.connect_ex,
        "socket.create_connection": socket.create_connection,
        "socket.getaddrinfo": socket.getaddrinfo,
    }
    socket.socket.connect = _deny("socket.connect")  # type: ignore[assignment]
    socket.socket.connect_ex = _deny("socket.connect_ex")  # type: ignore[assignment]
    socket.create_connection = _deny("socket.create_connection")  # type: ignore[assignment]
    socket.getaddrinfo = _deny("socket.getaddrinfo")  # type: ignore[assignment]
    try:
        yield attempts
    finally:
        socket.socket.connect = originals["socket.socket.connect"]  # type: ignore[assignment]
        socket.socket.connect_ex = originals["socket.socket.connect_ex"]  # type: ignore[assignment]
        socket.create_connection = originals["socket.create_connection"]
        socket.getaddrinfo = originals["socket.getaddrinfo"]
