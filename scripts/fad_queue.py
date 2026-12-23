"""Persistence of the `--count N` ticket queue (`<root>/.fad/queue.json`)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import fad_fs

_EMPTY = {"count_total": 0, "done": [], "current": None}


def _queue_path(root: Path) -> Path:
    return Path(root) / ".fad" / "queue.json"


_atomic_write = fad_fs.atomic_write


def _load(root: Path) -> dict | None:
    try:
        return json.loads(_queue_path(root).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def _save(root: Path, queue: dict) -> None:
    _atomic_write(_queue_path(root), json.dumps(queue, indent=2, ensure_ascii=False) + "\n")


def _with_remaining(queue: dict) -> dict:
    out = dict(queue)
    out["remaining"] = max(0, out["count_total"] - len(out["done"]))
    return out


def queue_status(root: Path) -> dict:
    queue = _load(root)
    if queue is None:
        return _with_remaining({**_EMPTY, "done": []})
    return _with_remaining(queue)


def queue_start(root: Path, count: int, auto: bool, language: str | None = None) -> dict:
    current = queue_status(root)
    if current["remaining"] > 0:
        raise ValueError(f"a queue is already in progress: {current['remaining']} left")
    queue = {
        "queue_id": uuid.uuid4().hex[:12],
        "count_total": count,
        "done": [],
        "current": None,
        "auto": auto,
        "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if language:
        queue["language"] = language
    _save(root, queue)
    return _with_remaining(queue)


def check_queue_id(queue: dict | None, queue_id: str | None) -> None:
    """A caller bound to a queue (unattended handle) must still see that queue."""
    if queue_id is None:
        return
    if queue is None:
        raise ValueError(f"queue {queue_id} no longer exists (cleared or replaced)")
    if queue.get("queue_id") != queue_id:
        raise ValueError(f"queue {queue_id} was replaced by queue {queue.get('queue_id')}")


def queue_advance(root: Path, key: str, status: str, queue_id: str | None = None) -> dict:
    if status not in ("started", "closed"):
        raise ValueError(f"invalid status: {status!r} (expected started|closed)")
    queue = _load(root)
    check_queue_id(queue, queue_id)
    if queue is None:
        raise ValueError("no queue in progress")
    if status == "started":
        queue["current"] = key
    else:
        if key not in queue["done"]:
            queue["done"].append(key)
        queue["current"] = None
    _save(root, queue)
    return _with_remaining(queue)


def queue_clear(root: Path) -> None:
    try:
        _queue_path(root).unlink()
    except FileNotFoundError:
        pass
