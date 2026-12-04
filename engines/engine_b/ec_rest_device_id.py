"""Per-install REST deviceUUID, stored in a gitignored local file.

The official public app sends a ``deviceUUID`` header (not a login token).
Each install of this product gets one stable UUID, created on first use and
reused thereafter. The value is never logged, never printed, and never
committed. Rotating it to evade the daily 1015 limit is not allowed.
"""

from __future__ import annotations

import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Optional

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

DEFAULT_RELATIVE_PATH = os.path.join("data", "rest_device_uuid")
ENV_PATH = "AI_LEGAL_REST_DEVICE_UUID_PATH"


class DeviceIdError(RuntimeError):
    """The local deviceUUID file could not be read or created."""


def _looks_like_repo_root(path: Path) -> bool:
    return (path / "run_scrutiny_pipeline.py").is_file() and (path / "engines").is_dir()


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        if _looks_like_repo_root(candidate):
            return candidate
    return Path.cwd()


def default_device_uuid_path() -> Path:
    override = os.environ.get(ENV_PATH, "").strip()
    if override:
        return Path(override)
    return repo_root() / DEFAULT_RELATIVE_PATH


def _valid_uuid(text: str) -> bool:
    return bool(_UUID_RE.match((text or "").strip()))


def load_or_create_device_uuid(path: Optional[os.PathLike[str] | str] = None) -> str:
    """Return the install's UUID, creating the file if needed.

    The return value is for the HTTP header only. Callers must not log it.
    """
    dest = Path(path) if path is not None else default_device_uuid_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        try:
            existing = dest.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise DeviceIdError("could not read the local deviceUUID file") from exc
        if _valid_uuid(existing):
            return existing
        raise DeviceIdError("local deviceUUID file is present but is not a valid UUID")

    value = str(uuid.uuid4())
    fd, tmp = tempfile.mkstemp(prefix="rest_device_uuid_", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(value)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise DeviceIdError("could not create the local deviceUUID file")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return value
