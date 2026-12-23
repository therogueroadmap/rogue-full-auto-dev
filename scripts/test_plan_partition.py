import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parent / "plan_partition.py"


def run_partition(payload):
    return subprocess.run([sys.executable, str(SCRIPT)],
                          input=json.dumps(payload),
                          capture_output=True, text=True)


def test_disjoint_tickets_pack_up_to_max(tmp_path):
    payload = {"max_parallel": 3, "tickets": [
        {"key": "A", "paths": ["a.ts"]},
        {"key": "B", "paths": ["b.ts"]},
        {"key": "C", "paths": ["c.ts"]},
        {"key": "D", "paths": ["d.ts"]},
    ]}
    r = run_partition(payload)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["batches"] == [["A", "B", "C"], ["D"]]


def test_overlapping_tickets_split_into_different_batches():
    payload = {"max_parallel": 3, "tickets": [
        {"key": "A", "paths": ["shared.ts"]},
        {"key": "B", "paths": ["shared.ts"]},
        {"key": "C", "paths": ["c.ts"]},
    ]}
    out = json.loads(run_partition(payload).stdout)
    for batch in out["batches"]:
        assert not ("A" in batch and "B" in batch)
    assert ["A", "B"] in out["serialized_pairs"] or ["B", "A"] in out["serialized_pairs"]


def test_tickets_without_paths_are_optimistic():
    payload = {"max_parallel": 2, "tickets": [
        {"key": "A", "paths": []},
        {"key": "B", "paths": []},
    ]}
    out = json.loads(run_partition(payload).stdout)
    assert out["batches"] == [["A", "B"]]
    assert out["serialized_pairs"] == []


def test_single_ticket():
    out = json.loads(run_partition(
        {"max_parallel": 3, "tickets": [{"key": "A", "paths": ["a.ts"]}]}).stdout)
    assert out["batches"] == [["A"]]
