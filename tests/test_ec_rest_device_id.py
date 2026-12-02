"""Per-install REST deviceUUID file: persist, validate, never required in logs."""

from __future__ import annotations

from pathlib import Path

import pytest

from engines.engine_b.ec_rest_device_id import DeviceIdError, load_or_create_device_uuid


def test_creates_and_reuses_uuid(tmp_path):
    path = tmp_path / "rest_device_uuid"
    first = load_or_create_device_uuid(path)
    second = load_or_create_device_uuid(path)
    assert first == second
    assert path.is_file()
    assert path.read_text(encoding="utf-8").strip() == first
    assert first.count("-") == 4
    assert len(first) == 36


def test_rejects_corrupt_file(tmp_path):
    path = tmp_path / "rest_device_uuid"
    path.write_text("not-a-uuid\n", encoding="utf-8")
    with pytest.raises(DeviceIdError, match="not a valid UUID"):
        load_or_create_device_uuid(path)
