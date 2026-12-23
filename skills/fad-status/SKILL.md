---
name: fad-status
description: Read-only observability for FAD runs and sprints. Aggregates state from .fad/runs/*/state.json, .fad/sprints/*/sprint-state.json and .fad/state.global.json, emits a compact text dashboard (counts, durations, retries, AC review coverage, lessons hot list). Use when /fad-status is invoked or the user asks for FAD activity summary, sprint progress, last-run health, or backlog throughput.
argument-hint: "[--sprint ID] [--last N] [--verbose] [--lessons] [--export PATH]"
model: sonnet
---

# fad-status

Auxiliary read-only skill. Aggregates the persistent state that other FAD skills already write — never modifies anything. It does not call MCP or touch git, so it is a quick review to run before `/fad-sprint` or `/fad-next-ticket`.

Inputs (all optional, parsed from `$ARGUMENTS`):

- `--sprint ID` — Show progress of a specific sprint (default: most recent active sprint, or latest completed if none active).
- `--last N` — Show last N runs only (default: 10).
- `--verbose` — Include phase-level timings and per-repo verify retries.
- `--lessons` — Render the lessons hot-list from `state.global.json` (the full list sorted by `seen_count`, see Step 3).
- `--export PATH` — Write the dashboard to `<path>` in addition to printing it.

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the first that is set of: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

State values (phases, statuses, severities, `cost_source`) stay as written.

## Procedure

### Step 1 — Locate state files

Use `Glob` and `Read` (never `Bash` for file reads):

1. `<project_root>/.fad/state.global.json` — cross-ticket history.
2. `<project_root>/.fad/sprints/*/sprint-state.json` — active and historic sprints.
3. `<project_root>/.fad/runs/*/state.json` — individual ticket runs.

If `<project_root>/fad.config.yml` is missing, emit: *"No `fad.config.yml` in the current directory. Run from a FAD project root."* and stop.

**Schema gate.** Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>`. On `version_key_misnamed` print `message` verbatim and exit cleanly without generating the dashboard; on `schema_legacy` emit: *"⚠️ Schema legacy detected. This project uses fad.config.yml v1. Run `/rogue-full-auto-dev:fad-migrate-config` to migrate. fad-status (v0.5.0+) requires v2."* and exit cleanly without generating the dashboard. On any other `ok: false`, print `message` verbatim and exit cleanly without generating the dashboard. The gate may add a missing `role:` line to `fad.config.yml` (the only write it can make); when its output carries `role_backfilled`, print one line: `⚙ role added to fad.config.yml for: <repo> (<role>), ...`. (Read-only otherwise: do not attempt the migration here.)

If none of the state files exist, emit: *"No FAD activity yet in this project. Run `/rogue-full-auto-dev:fad-next-ticket` or `/rogue-full-auto-dev:fad-sprint` to start."* and stop.

### Step 2 — Aggregate

For each `runs/*/state.json`:
- Read `ticket_key`, `current_phase`, `started_at`, `completed_at`, `auto`, `dry_run`, `verify_retries`, `commits`, `pr_url`, `last_error`, `tokens_consumed`, `cost_usd`, `cost_source`, `peak_context`, `runs`.
- Classify each run by its terminal `current_phase`: `completed`, `completed_dry_run`, `rejected_at_cp3`, `blocked`, `failed`. Any other value means the run is still in flight (or was interrupted). A run whose `current_phase` is `completed` but whose `runs[-1].status` is still `active` has its closure pending: count it as in flight, not completed.
- Skip dry-runs (`completed_dry_run`) unless `--verbose`.

For each `sprints/*/sprint-state.json`:
- Read `sprint_id`, `sprint_name`, `current_phase`, `mode`, `levels`, `merged_to_sprint`, `failed_tickets`, `blocked_tickets`, `tokens_consumed`, `wall_minutes`.

From `state.global.json` if present:
- `runs[]` history (consolidated metrics)
- `lessons[]` (deduplicated)

### Step 3 — Render the dashboard

Render to stdout as a single markdown block (no code-fence — Claude Code renders it). The dashboard must fit in ~60 lines to be useful at a glance. Always include:

```
═══════════════════════════════════════════════════════
  FAD Status — <project.name> — <ISO timestamp>
═══════════════════════════════════════════════════════

▶ Active sprint
   Sprint <id> · <name> · mode: <mode> · phase: <current_phase>
   Started <relative time>, <wall_minutes> min elapsed
   Levels:
     ✓ Level 0 (2/2)  completed
     ◐ Level 1 (1/3)  in progress: PROJ-6 (running)
     ○ Level 2 (0/2)  pending
   Merged to sprint branch: <N>  ·  Failed: <M>  ·  Blocked: <P>
   Tokens consumed: <total> / <budget if any>

▶ Last <N> ticket runs
   Repos column = state.active_repos joined with '+' (any repo ids declared in fad.config.yml v2).
   ✓ PROJ-5  · 7m 12s · api+web              · PR #42 · 0 retries · 182k tok · USD 1.84 (transcript)
   ✓ PROJ-8  · 5m 03s · web                  · PR #43 · 1 verify retry (web)
   ⚠ PROJ-9  · 4m 30s · api                  · partial_push, ticket still In Progress
   ✗ PROJ-6  · 9m 47s · api+web+mobile       · verify_red_after_retries
   …
   Append `· <tokens>k tok · $<cost> (<cost_source>)` to each line when `tokens_consumed` / `cost_usd` exist; omit the suffix otherwise.

▶ Aggregated metrics (last 30 runs)
   Closure rate without escalation: 78 %     ← target ≥ 75 %
   Average wall time per ticket:    6 m 24 s
   Average verify retries:          0.3
   AC review coverage avg:          71 % verified, 29 % needs human review
   Single-repo / multi-repo:        12 / 18

▶ Lessons hot-list (top 5 by seen_count, severity ≥ warn)
   [blocker × 4] flutter Riverpod regenerate — when adding a new provider, codegen must run before verify
   [warn × 3]    angular httpClient mocks in unit tests need provideHttpClient()
   [warn × 3]    spring-boot @Transactional + JPA cascades — add explicit fetch = LAZY
   …

▶ Health signals
   ⚠ PROJ-9 has been "In Progress" for 6 hours — investigate.
   ⚠ Last 3 verify runs on repo "web" took > 2× the average — possible drift in that repo.
   ✓ No orphan runs detected.
═══════════════════════════════════════════════════════
```

- If `--sprint <id>` is given, show only that sprint's section in detail and skip "Last N ticket runs".
- If `--lessons`, drop the dashboard layout and emit only the lessons section (full list, sorted).
- If `--export <path>`, also write the same markdown to `<path>`.

### Step 4 — Emit guidance

After the dashboard, emit a single line with the next suggested action when an anomaly is detected:

| Anomaly | Suggested action |
|---|---|
| Ticket > 24 h in current_phase != completed | *"Tip: `/rogue-full-auto-dev:fad-next-ticket --resume` to resume the interrupted run, or `--ticket <KEY>` to inspect."* |
| Sprint paused by token budget | *"Tip: re-run `/rogue-full-auto-dev:fad-sprint --resume` when ready."* |
| Closure rate < 50 % over last 30 runs | *"Tip: review `lessons[]` — a recurring blocker may need a code change before retrying."* |
| Repeated `jira_transition_no_match` | *"Tip: open `~/.claude/fad.defaults.yml` and confirm the cached transition ids for your workflow."* |

## DO NOT

- DO NOT modify any state file.
- DO NOT invoke `mcp__Atlassian__*` — Jira state is not needed; everything is in the local files.
- DO NOT run `Bash` for anything but the read-only schema gate of Step 1. Pure file reads via `Read` / `Glob`.
- DO NOT emit ceremonial closing phrases.
