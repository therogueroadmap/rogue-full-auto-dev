# Performance baselines

This directory holds per-project performance reports generated from `.fad/runs/*/state.json` of completed runs. Reports document `wall_seconds`, `tokens_consumed`, `cost_usd` and `peak_context` distributions and are used to:

- Validate that token consumption scales linearly with `len(active_repos)` (±20 % tolerance).
- Detect performance outliers (`wall > p75 * 2` or `tokens > p75 * 2`) — referenced by the extended-comments section B4 (`performance_outlier`).
- Inform prioritization of follow-ups (e.g. `Intra-tier parallelism` is justified only if Phase 6 wall-time is dominant in the baseline).

## How to capture a baseline

After at least one completed run exists under `<project_root>/.fad/runs/`:

```bash
cd <project-root>  # e.g. /path/to/project
python <plugin-dir>/scripts/performance_report.py \
    --project-root . \
    --output <plugin-dir>/tests/performance/<YYYY-MM-DD>-<project-name>.md
```

The script emits a markdown report with per-run rows + aggregate statistics (count, avg, p50, p75, max) for `wall_seconds`, `tokens_consumed`, `cost_usd` and `peak_context`. Commit the resulting `.md` to the plugin repo so future runs can be compared against it.

## When to re-baseline

- After every full sprint (capture under `tests/performance/sprint-<id>-<project>.md`).
- After significant plugin changes that affect runtime (e.g. `Intra-tier parallelism`, `Per-skill model selection` changes).
- Whenever the extended-comments section B4 starts firing more frequently than expected — the baseline may have shifted.

## Interpreting the report

- **Aggregate statistics row `count`** must be ≥ 5 before B4 outlier detection becomes meaningful (the threshold is `runs_history_min_for_outlier: 5` per the spec).
- **Avg and p50 close together** → the workload is consistent.
- **p75 > 2 × p50** → high variance; investigate which runs are outliers.
- **Per-repo `verify_retries` column** → identifies which repo is flakiest. Surfacing as a `verify-flaky-<repo>` lesson is automatic via `fad-commit` Step 7 lesson harvesting.

## Instrumentation status (v0.7.1+)

From v0.7.1 to v0.14.x, the orchestrator populated `state.phase_durations[<phase>]` and `state.phase_tokens[<phase>]`. Both were removed in 0.15.0: the `fad_tramo.py` engine records consumption per tramo in `tramos[*].attempts` and derives `tokens_consumed`, `cost_usd` and `peak_context` at the root of the state. `state.wall_seconds` and `state.completed_at` are still populated; `fad-commit` Step 7 does the final writeback of `wall_seconds`.

## Real telemetry per tramo (since 0.15.0)

Since 0.15.0 execution is split into tramos and the `fad_tramo.py` engine writes real measurements, not estimates:

- `tokens_consumed`: sum of the tokens of the attempts of each tramo (root of `state.json`).
- `cost_usd` and `cost_source` (`transcript` | `estimate` | `unavailable`): cost computed from the subagent transcript with the rates in `fad_rates.json`; `cost_usd` is `null` if no attempt has a cost.
- `peak_context`: highest context reached across the attempts.
- `wall_seconds`: only at the root of `state.json`.

`performance_report.py` reads those fields. Runs older than 0.15.0 (with `phase_tokens`/`phase_durations`) show `n/a` for tokens, cost and peak; the script does not read `phase_tokens`. Statistics are computed only over the values present.

### Comparing runs

Each run of a ticket archives `.fad/runs/<KEY>/runs/<run_id>/telemetry.json`. If a KEY has two or more, the report adds the `## Runs per ticket` section with one row per `run_id` (sorted by `run_id`): tokens, cost, peak, dispatches and `Δ tokens` / `Δ cost` against the previous run.

## Historical schema version

In versions before v0.7.1 (v0.5.0 to v0.7.0), the `wall_seconds` and `phase_tokens` fields were declared but not populated. Reports generated from runs of those versions show zeros in those columns — `performance_report.py` processes them correctly but the data is invalid. For useful baselines, run at least one complete ticket with plugin ≥ v0.7.1.
