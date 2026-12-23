#!/usr/bin/env python3
"""plan_partition.py — partition a sprint level's tickets into parallel batches.

Deterministic, stdlib-only. Reads a JSON object from stdin (or argv[1]):
  {"max_parallel": 3, "tickets": [{"key": "PROJ-1", "paths": ["a.ts"]}, ...]}

Produces, on stdout, a single JSON object:
  {"batches": [["PROJ-1","PROJ-2"], ["PROJ-3"]],
   "serialized_pairs": [["PROJ-1","PROJ-3"]]}

Guarantees:
  - no batch exceeds max_parallel tickets,
  - two tickets sharing >=1 path are never in the same batch,
  - tickets with empty/absent paths are scheduled optimistically (may share),
  - deterministic: tickets are processed in input order, each placed in the
    first existing batch that has room and no path-conflict, else a new batch.

Exit 0 on success, 2 on malformed input.
"""
from __future__ import annotations

import json
import sys


def conflicts(a_paths, b_paths) -> bool:
    return bool(set(a_paths) & set(b_paths))


def partition(max_parallel, tickets):
    max_parallel = max(1, int(max_parallel))
    batches = []
    batch_pathsets = []
    serialized = []

    for t in tickets:
        key = t["key"]
        paths = set(t.get("paths") or [])
        placed = False
        for i, members in enumerate(batches):
            if len(members) >= max_parallel:
                continue
            clash = next((k for (k, ps) in batch_pathsets[i]
                          if paths and conflicts(paths, ps)), None)
            if clash is not None:
                serialized.append([clash, key])
                continue
            members.append(key)
            batch_pathsets[i].append((key, paths))
            placed = True
            break
        if not placed:
            batches.append([key])
            batch_pathsets.append([(key, paths)])
    return batches, serialized


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    raw = argv[0] if argv else sys.stdin.read()
    try:
        data = json.loads(raw)
        tickets = data["tickets"]
        mp = data.get("max_parallel", 3)
    except (ValueError, KeyError, TypeError) as e:
        print(json.dumps({"error": f"bad input: {e}"}))
        sys.exit(2)
    batches, serialized = partition(mp, tickets)
    print(json.dumps({"batches": batches, "serialized_pairs": serialized}))


if __name__ == "__main__":
    main()
