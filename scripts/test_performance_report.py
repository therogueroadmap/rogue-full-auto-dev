import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "performance_report.py"


def run(args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _write_run(runs_root: Path, key: str, wall: int, tokens, retries: dict, cost=None, peak=None, extra=None):
    """Write a single .fad/runs/<KEY>/state.json fixture (real 0.15.0 telemetry on the root)."""
    run_dir = runs_root / key
    run_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "ticket_key": key,
        "current_phase": "completed",
        "wall_seconds": wall,
        "active_repos": list(retries.keys()),
        "verify_retries": retries,
        "completed_at": "2026-05-16T10:00:00Z",
    }
    if tokens is not None:
        data["tokens_consumed"] = tokens
    if cost is not None:
        data["cost_usd"] = cost
    if peak is not None:
        data["peak_context"] = peak
    data.update(extra or {})
    (run_dir / "state.json").write_text(json.dumps(data), encoding="utf-8")


def _write_telemetry(runs_root: Path, key: str, run_id: str, tokens: int, cost: float, peak: int, dispatches: int):
    d = runs_root / key / "runs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "telemetry.json").write_text(json.dumps({
        "run_id": run_id,
        "tramos": {},
        "totals": {"tokens_consumed": tokens, "cost_usd": cost, "peak_context": peak, "dispatches": dispatches},
    }), encoding="utf-8")


def test_empty_runs_dir_reports_no_data(tmp_path):
    """If .fad/runs/ has no runs, the script emits a 'no data' message and exits 0."""
    fad_dir = tmp_path / ".fad"
    (fad_dir / "runs").mkdir(parents=True)
    result = run(["--project-root", str(tmp_path)])
    assert result.returncode == 0
    assert "no completed runs" in result.stdout.lower() or "no runs" in result.stdout.lower()


def test_aggregates_single_run(tmp_path):
    """A single completed run produces an aggregate row."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-1", wall=600, tokens=8000, retries={"api": 0})
    result = run(["--project-root", str(tmp_path)])
    assert result.returncode == 0
    assert "EX-1" in result.stdout
    assert "600" in result.stdout
    # total tokens = 8000
    assert "8000" in result.stdout or "8,000" in result.stdout


def test_aggregates_multiple_runs_and_emits_summary(tmp_path):
    """Multiple runs produce per-run rows + aggregate summary (avg/p50/p75)."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-1", wall=500, tokens=5000, retries={"api": 0})
    _write_run(fad_dir, "EX-2", wall=700, tokens=7000, retries={"api": 1})
    _write_run(fad_dir, "EX-3", wall=900, tokens=9000, retries={"api": 0})
    result = run(["--project-root", str(tmp_path)])
    assert result.returncode == 0
    for key in ("EX-1", "EX-2", "EX-3"):
        assert key in result.stdout
    # avg wall_seconds = 700
    assert "700" in result.stdout


def test_skips_incomplete_runs(tmp_path):
    """Runs whose state.json has current_phase != 'completed' are excluded."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-DONE", wall=500, tokens=5000, retries={"api": 0})
    # incomplete run
    incomplete_dir = fad_dir / "EX-RUNNING"
    incomplete_dir.mkdir(parents=True)
    (incomplete_dir / "state.json").write_text(json.dumps({
        "ticket_key": "EX-RUNNING",
        "current_phase": "phase-5-backend-tier",
        "wall_seconds": 100,
    }), encoding="utf-8")
    result = run(["--project-root", str(tmp_path)])
    assert result.returncode == 0
    assert "EX-DONE" in result.stdout
    assert "EX-RUNNING" not in result.stdout


def test_writes_report_to_output_path(tmp_path):
    """With --output, the script writes the markdown report to disk and prints the path."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-1", wall=600, tokens=5000, retries={"api": 0})
    out_file = tmp_path / "report.md"
    result = run(["--project-root", str(tmp_path), "--output", str(out_file)])
    assert result.returncode == 0
    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    assert "EX-1" in content
    assert "# FAD performance report" in content or "# Performance" in content


def test_reads_real_tokens_cost_and_root_wall_seconds(tmp_path):
    """Tokens, cost and peak come from the real fields; wall_seconds from the root (not metrics)."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-1", wall=600, tokens=8000, retries={"api": 0}, cost=1.25, peak=90000,
               extra={"metrics": {"wall_seconds": 1}})
    out = run(["--project-root", str(tmp_path)]).stdout
    assert "8000" in out and "1.25" in out and "90000" in out and "| 600 |" in out


def test_legacy_run_without_telemetry_shows_na(tmp_path):
    """A pre-0.15.0 run (phase_tokens only) shows n/a in tokens and cost; phase_tokens is not read."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-OLD", wall=300, tokens=None, retries={"api": 0}, extra={"phase_tokens": {"p": 4242}})
    out = run(["--project-root", str(tmp_path)]).stdout
    row = next(line for line in out.splitlines() if line.startswith("| EX-OLD"))
    assert row.count("n/a") >= 3
    assert "4242" not in out


def test_compares_two_runs_of_same_ticket(tmp_path):
    """Two telemetries of one KEY produce a 'Runs per ticket' section with deltas, ordered by run_id."""
    fad_dir = tmp_path / ".fad" / "runs"
    _write_run(fad_dir, "EX-1", wall=600, tokens=8000, retries={"api": 0}, cost=1.25, peak=90000)
    _write_telemetry(fad_dir, "EX-1", "20261201T120000Z-2", 7000, 1.0, 80000, 4)
    _write_telemetry(fad_dir, "EX-1", "20261201T100000Z-1", 9000, 1.5, 95000, 5)
    out = run(["--project-root", str(tmp_path)]).stdout
    assert "## Runs per ticket" in out
    assert out.index("20261201T100000Z-1") < out.index("20261201T120000Z-2")
    assert "Δ tokens" in out
    assert "-2000" in out


def _load_runs(project_root, **kw):
    sys.path.insert(0, str(Path(__file__).parent))
    import performance_report
    return performance_report.load_runs(project_root, **kw)


def test_load_runs_excludes_closure_pending(tmp_path):
    _write_run(tmp_path / ".fad" / "runs", "AB-1", 10, 100, {}, extra={"runs": [{"status": "active"}]})
    assert _load_runs(tmp_path) == []


def test_load_runs_includes_closed(tmp_path):
    _write_run(tmp_path / ".fad" / "runs", "AB-1", 10, 100, {}, extra={"runs": [{"status": "completed"}]})
    assert len(_load_runs(tmp_path)) == 1


def test_load_runs_dry_run_needs_matching_status(tmp_path):
    _write_run(tmp_path / ".fad" / "runs", "AB-1", 10, 100, {},
               extra={"current_phase": "completed_dry_run", "runs": [{"status": "completed_dry_run"}]})
    assert _load_runs(tmp_path) == []
    assert len(_load_runs(tmp_path, include_dry_run=True)) == 1


def test_load_runs_legacy_without_runs_unchanged(tmp_path):
    _write_run(tmp_path / ".fad" / "runs", "AB-1", 10, 100, {})
    assert len(_load_runs(tmp_path)) == 1
