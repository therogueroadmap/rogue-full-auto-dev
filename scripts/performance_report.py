#!/usr/bin/env python3
"""Aggregates `.fad/runs/*/state.json` of completed runs into a performance report.

Usage:
    python performance_report.py --project-root <path> [--output <md-path>] [--include-dry-run]

Reads `<project-root>/.fad/runs/*/state.json`, filters by
`current_phase == 'completed'` (or `'completed_dry_run'` when `--include-dry-run`)
and reports the real per-tramo telemetry the engine writes since 0.15.0:
`tokens_consumed`, `cost_usd`, `peak_context` and root `wall_seconds`. There are
no estimates: runs without that telemetry (pre-0.15.0) show `n/a`.

When a ticket has two or more `runs/<run_id>/telemetry.json`, a "Runs per ticket"
section compares them run by run (delta tokens / delta cost vs the previous run).

Per-run rows + summary statistics (count, avg, p50, p75, max) over the values
present help identify outliers.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any


def _percentile(values: list[float], pct: float) -> float:
    """Returns the percentile (0-100) of a list. Uses statistics.quantiles with n=100 if available, else linear interp."""
    if not values:
        return 0.0
    sorted_v = sorted(values)
    if len(sorted_v) == 1:
        return float(sorted_v[0])
    k = (len(sorted_v) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_v) - 1)
    if f == c:
        return float(sorted_v[f])
    return sorted_v[f] + (sorted_v[c] - sorted_v[f]) * (k - f)


def load_runs(project_root: Path, include_dry_run: bool = False) -> list[dict[str, Any]]:
    """Reads every <project_root>/.fad/runs/*/state.json and returns those whose current_phase indicates completion."""
    runs_root = project_root / ".fad" / "runs"
    if not runs_root.exists():
        return []
    completed: list[dict[str, Any]] = []
    accepted_phases = {"completed"}
    if include_dry_run:
        accepted_phases.add("completed_dry_run")
    for state_file in sorted(runs_root.glob("*/state.json")):
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        phase = data.get("current_phase")
        if phase not in accepted_phases:
            continue
        # A non-empty `runs` list means the closure may still be pending: the
        # last run must carry the same terminal status as `current_phase`.
        history = data.get("runs")
        if isinstance(history, list) and history:
            last = history[-1]
            if not isinstance(last, dict) or last.get("status") != phase:
                continue
        completed.append(data)
    return completed


def total_tokens(run: dict[str, Any]) -> int:
    """Real tokens of a run: `tokens_consumed` (0 if absent or malformed)."""
    v = run.get("tokens_consumed")
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _fmt(v: Any, decimals: int | None = None) -> str:
    n = _num(v)
    if n is None:
        return "n/a"
    if decimals is None:
        return str(int(n)) if n == int(n) else str(n)
    return f"{n:.{decimals}f}".rstrip("0").rstrip(".") if decimals else str(int(n))


def load_run_history(project_root: Path) -> dict[str, list[dict[str, Any]]]:
    """KEY -> telemetries of `.fad/runs/<KEY>/runs/*/telemetry.json`, sorted by run_id."""
    runs_root = project_root / ".fad" / "runs"
    history: dict[str, list[dict[str, Any]]] = {}
    if not runs_root.exists():
        return history
    for tel_file in sorted(runs_root.glob("*/runs/*/telemetry.json")):
        try:
            data = json.loads(tel_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        data.setdefault("run_id", tel_file.parent.name)
        history.setdefault(tel_file.parent.parent.parent.name, []).append(data)
    for key in history:
        history[key].sort(key=lambda t: str(t.get("run_id")))
    return history


def _stat_row(label: str, fn, cols: list[list[float]]) -> str:
    cells = [f"{fn(c):.1f}" if c else "n/a" for c in cols]
    return f"| {label} | " + " | ".join(cells) + " |"


def render_report(runs: list[dict[str, Any]], history: dict[str, list[dict[str, Any]]] | None = None) -> str:
    """Renders the markdown report for a list of completed runs (+ optional per-ticket run history)."""
    out: list[str] = []
    out.append("# FAD performance report")
    out.append("")
    if not runs:
        out.append("No completed runs found in `.fad/runs/`.")
        return "\n".join(out) + "\n"
    out.append(f"Aggregating {len(runs)} completed run(s). Real telemetry only; `n/a` = not recorded.")
    out.append("")
    out.append("## Per-run breakdown")
    out.append("")
    out.append("| Ticket | Wall (s) | Tokens | Cost (USD) | Peak context | Active repos | Verify retries |")
    out.append("|---|---:|---:|---:|---:|---|---|")
    cols: list[list[float]] = [[], [], [], []]
    for r in runs:
        vals = [r.get("wall_seconds"), r.get("tokens_consumed"), r.get("cost_usd"), r.get("peak_context")]
        for col, v in zip(cols, vals):
            n = _num(v)
            if n is not None:
                col.append(n)
        active = r.get("active_repos") or []
        retries = r.get("verify_retries") or {}
        retries_str = ", ".join(f"{k}({v})" for k, v in retries.items()) or "none"
        out.append(
            f"| {r.get('ticket_key', '?')} | {_fmt(vals[0])} | {_fmt(vals[1])} | {_fmt(vals[2], 4)} "
            f"| {_fmt(vals[3])} | {','.join(active) or 'n/a'} | {retries_str} |"
        )
    out.append("")
    out.append("## Aggregate statistics")
    out.append("")
    out.append("Computed over the values present only.")
    out.append("")
    out.append("| Metric | Wall seconds | Tokens | Cost (USD) | Peak context |")
    out.append("|---|---:|---:|---:|---:|")
    out.append("| count | " + " | ".join(str(len(c)) for c in cols) + " |")
    out.append(_stat_row("avg", statistics.fmean, cols))
    out.append(_stat_row("p50", lambda c: _percentile(c, 50), cols))
    out.append(_stat_row("p75", lambda c: _percentile(c, 75), cols))
    out.append(_stat_row("max", max, cols))
    out.append("")
    out.append("> Outlier detection: `wall > p75 * 2` or `tokens > p75 * 2` are candidates for `B4 Performance outlier`.")
    out.append("")
    multi = {k: v for k, v in (history or {}).items() if len(v) >= 2}
    if multi:
        out.append("## Runs per ticket")
        out.append("")
        out.append("| Ticket | Run | Tokens | Cost (USD) | Peak context | Dispatches | Δ tokens | Δ cost |")
        out.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for key in sorted(multi):
            prev: dict[str, Any] | None = None
            for tel in multi[key]:
                t = tel.get("totals") or {}
                d_tok = d_cost = "n/a"
                if prev is not None:
                    a, b = _num(t.get("tokens_consumed")), _num(prev.get("tokens_consumed"))
                    if a is not None and b is not None:
                        d_tok = f"{a - b:+.0f}"
                    a, b = _num(t.get("cost_usd")), _num(prev.get("cost_usd"))
                    if a is not None and b is not None:
                        d_cost = f"{a - b:+.4f}".rstrip("0").rstrip(".")
                out.append(
                    f"| {key} | {tel.get('run_id')} | {_fmt(t.get('tokens_consumed'))} | {_fmt(t.get('cost_usd'), 4)} "
                    f"| {_fmt(t.get('peak_context'))} | {_fmt(t.get('dispatches'))} | {d_tok if prev else '-'} "
                    f"| {d_cost if prev else '-'} |"
                )
                prev = t
        out.append("")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # report contains "Δ"; Windows default is cp1252
    parser = argparse.ArgumentParser(description="Per-ticket performance report from real per-tramo telemetry (tokens_consumed, cost_usd, peak_context, wall_seconds); no estimates, pre-0.15.0 runs show n/a.")
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=None, help="If given, also write the markdown report to this path")
    parser.add_argument("--include-dry-run", action="store_true", help="Also include runs with current_phase=completed_dry_run")
    args = parser.parse_args()

    runs = load_runs(args.project_root, include_dry_run=args.include_dry_run)
    report = render_report(runs, load_run_history(args.project_root))
    print(report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
        print(f"\nReport written to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
