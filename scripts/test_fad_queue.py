import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_fs  # noqa: E402
import fad_queue  # noqa: E402


def test_start_and_status(tmp_path):
    q = fad_queue.queue_start(tmp_path, 3, True)
    assert q["count_total"] == 3
    assert q["done"] == [] and q["current"] is None and q["auto"] is True
    assert q["started_at"]
    assert (tmp_path / ".fad" / "queue.json").exists()
    st = fad_queue.queue_status(tmp_path)
    assert st["remaining"] == 3 and st["count_total"] == 3


def test_advance_started_then_closed(tmp_path):
    fad_queue.queue_start(tmp_path, 3, False)
    q = fad_queue.queue_advance(tmp_path, "AB-1", "started")
    assert q["current"] == "AB-1" and q["remaining"] == 3
    q = fad_queue.queue_advance(tmp_path, "AB-1", "closed")
    assert q["current"] is None and q["done"] == ["AB-1"]
    assert fad_queue.queue_status(tmp_path)["remaining"] == 2


def test_closed_twice_counts_once(tmp_path):
    fad_queue.queue_start(tmp_path, 3, False)
    fad_queue.queue_advance(tmp_path, "AB-1", "closed")
    fad_queue.queue_advance(tmp_path, "AB-1", "closed")
    st = fad_queue.queue_status(tmp_path)
    assert st["done"] == ["AB-1"] and st["remaining"] == 2


def test_start_refuses_when_in_progress(tmp_path):
    fad_queue.queue_start(tmp_path, 2, False)
    with pytest.raises(ValueError, match="a queue is already in progress: 2 left"):
        fad_queue.queue_start(tmp_path, 5, False)


def test_start_allowed_after_finished(tmp_path):
    fad_queue.queue_start(tmp_path, 1, False)
    fad_queue.queue_advance(tmp_path, "AB-1", "closed")
    assert fad_queue.queue_start(tmp_path, 2, False)["count_total"] == 2


def test_status_without_file(tmp_path):
    assert fad_queue.queue_status(tmp_path) == {
        "count_total": 0, "done": [], "current": None, "remaining": 0}


def test_clear(tmp_path):
    fad_queue.queue_start(tmp_path, 2, False)
    fad_queue.queue_clear(tmp_path)
    assert not (tmp_path / ".fad" / "queue.json").exists()
    fad_queue.queue_clear(tmp_path)  # idempotent
    assert fad_queue.queue_status(tmp_path)["remaining"] == 0


def test_advance_invalid_status(tmp_path):
    fad_queue.queue_start(tmp_path, 2, False)
    with pytest.raises(ValueError):
        fad_queue.queue_advance(tmp_path, "AB-1", "bogus")


def test_remaining_never_negative(tmp_path):
    fad_queue.queue_start(tmp_path, 1, False)
    fad_queue.queue_advance(tmp_path, "AB-1", "closed")
    out = fad_queue.queue_advance(tmp_path, "AB-2", "closed")
    assert out["remaining"] == 0
    assert fad_queue.queue_status(tmp_path)["remaining"] == 0


def test_queue_id_binds_advance(tmp_path):  # re-review 1
    q = fad_queue.queue_start(tmp_path, 2, True)
    qid = q["queue_id"]
    assert qid and fad_queue.queue_advance(tmp_path, "AB-1", "started", qid)["current"] == "AB-1"
    fad_queue.queue_clear(tmp_path)
    with pytest.raises(ValueError, match="no longer exists"):
        fad_queue.queue_advance(tmp_path, "AB-1", "closed", qid)
    new = fad_queue.queue_start(tmp_path, 3, True)
    with pytest.raises(ValueError, match="was replaced"):
        fad_queue.queue_advance(tmp_path, "AB-1", "closed", qid)
    assert fad_queue.queue_status(tmp_path)["done"] == []
    assert fad_queue.queue_advance(tmp_path, "AB-2", "closed", new["queue_id"])["done"] == ["AB-2"]


def test_atomic_write_is_shared_helper():
    assert fad_queue._atomic_write is fad_fs.atomic_write
