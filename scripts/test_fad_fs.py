import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_fs  # noqa: E402


def test_atomic_write_creates_parent_and_writes(tmp_path):
    target = tmp_path / "a" / "b" / "x.json"
    fad_fs.atomic_write(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"


def test_atomic_write_retries_permission_error(monkeypatch, tmp_path):
    real = fad_fs.os.replace
    calls = {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise PermissionError(5, "locked")
        return real(a, b)

    monkeypatch.setattr(fad_fs.os, "replace", flaky)
    monkeypatch.setattr(fad_fs.time, "sleep", lambda s: None)
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    fad_fs.atomic_write(target, "new")
    assert target.read_text(encoding="utf-8") == "new" and calls["n"] == 4

    calls["n"] = -100  # always fails
    with pytest.raises(PermissionError):
        fad_fs.atomic_write(target, "newer")
    assert target.read_text(encoding="utf-8") == "new"
    assert [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_atomic_write_waits_for_open_reader(tmp_path):
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    fh = open(target, "r", encoding="utf-8")
    threading.Timer(0.1, fh.close).start()
    try:
        fad_fs.atomic_write(target, "new")
    finally:
        fh.close()
    assert target.read_text(encoding="utf-8") == "new"
