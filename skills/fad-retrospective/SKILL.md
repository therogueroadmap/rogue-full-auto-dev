---
name: fad-retrospective
description: Read-only Scrum-style retrospective for the FAD agent itself. Aggregates state.global.json over a configurable window (sprint, last N runs, since last retrospective), categorizes lessons into config-tuning / prompt-drift / stack-block-staleness / policy-gap, ranks recommendations by impact, and writes a markdown retro report. Never modifies the plugin or the user's code; only proposes. Use when /fad-retrospective is invoked, when the sprint orchestrator suggests a retro at sprint close, or when the user asks for "FAD self-improvement" / "FAD retrospective".
argument-hint: "[--sprint ID] [--last N] [--since YYYY-MM-DD] [--min-evidence N] [--severity LEVEL] [--export PATH] [--compare-previous]"
model: sonnet
---

# fad-retrospective

Read-only meta-skill. Looks at FAD's own history (`state.global.json`) and produces a Scrum-style retrospective report that proposes concrete improvements **to the plugin itself** — not to the user's code. This is the mode-1 (read-only / propose-only) variant; modes 2 and 3 (auto-PR, auto-apply) remain explicitly out of scope.

**What this skill is not:** it is not a generic project retrospective for the user's team. It analyzes the agent's behavior over its runs, finds patterns, and suggests changes to FAD's config / prompts / skills. The user is the reviewer who decides which suggestions to apply.

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the first that is set of: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

Lesson `topic`, `category`, `severity` and `scope` values stay as written, in the report and in `state.global.json`: they are matching keys.

## When to run

- At the close of a sprint, if `fad-sprint` suggests it (3 or more new lessons, or a closure rate below 50 %).
- Manually every N weeks, to review the health of the agent.
- Before a release or significant merge of the plugin repo, to check there is no obvious debt.

Modes not implemented: mode 2 (propose-only, a draft PR to the plugin repo with the concrete changes) and mode 3 (auto-apply on a branch with a self-test).

## Inputs

Arguments parsed from `$ARGUMENTS`. All optional.

- `--sprint ID` — Restrict the window to runs of a specific sprint (default: all runs since the last retrospective; if no previous retro, last 10 runs).
- `--last N` — Use the last N runs instead of a sprint window.
- `--since YYYY-MM-DD` — Use a date floor.
- `--min-evidence N` — Lessons must have `seen_count >= N` to surface as recommendations (default: 2). Lessons with `seen_count < N` go into a "not yet actionable" section.
- `--severity LEVEL` — Minimum severity to surface (`info|warn|blocker`; default: `warn`).
- `--export PATH` — Write the report to a custom path. Default: `.fad/retrospectives/<YYYY-MM-DD>-<window-id>.md`.
- `--compare-previous` — Render a metrics-delta table against the previous retrospective (no-op if there isn't one).

## Procedure

### Step 1 — Locate inputs

Use `Read` / `Glob`, never `Bash`:

1. `<project_root>/.fad/state.global.json` — primary source. If missing, emit *"No FAD activity to retrospect on. Run `/rogue-full-auto-dev:fad-next-ticket` or `/rogue-full-auto-dev:fad-sprint` first."* and exit cleanly.
2. `<project_root>/.fad/retrospectives/` — list previous retros via `Glob` to determine the "since last retrospective" window and to support `--compare-previous`.
3. `<project_root>/.fad/sprints/<id>/sprint-state.json` — only if `--sprint` was provided, to scope the runs.
4. `<project_root>/fad.config.yml` — to know the stack signature and current values of tunable knobs (`verify.retry`, `verify.scope`, etc.).

**Schema gate.** Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>`. On `version_key_misnamed` print `message` verbatim and exit cleanly without generating the report; on `schema_legacy` emit *"⚠️ Schema legacy detected. Run `/rogue-full-auto-dev:fad-migrate-config` to migrate to v2."* and exit cleanly without generating the report (read-only — do not migrate). On any other `ok: false`, print `message` verbatim and exit cleanly without generating the report. The gate may add a missing `role:` line to `fad.config.yml` (the only write it can make); when its output carries `role_backfilled`, print one line: `⚙ role added to fad.config.yml for: <repo> (<role>), ...`. Apart from that line, the skill stays read-only.

### Step 2 — Build the window

Determine which `runs[]` entries from `state.global.json` fall in the window. If using `--sprint`, intersect with the sprint's `merged_to_sprint + failed_tickets + blocked_tickets`. If using `--last N`, take the last N entries ordered by `completed_at`.

Reject the run if it has `dry_run: true` (dry-runs are not signal).

### Step 3 — Compute aggregate metrics

Compute and remember (for the report and for `state.global.json.retrospectives[]`):

| Metric | How |
|---|---|
| Closure rate | `count(outcome == "success") / total` |
| Avg wall-time per ticket | mean of `wall_seconds` |
| Avg verify retries (per repo.id) | mean of `verify_retries[<repo.id>]` — emit one row per repo.id observed across the window |
| AC review coverage avg | mean of `ac_review.verified / (verified + needs_human_review)` |
| Tickets multi-repo vs single-repo | counts by `len(active_repos)` |
| Top slow tramo kinds | P75 of `tramos[*].attempts[*].duration_ms` grouped by `kind`, read from each `.fad/runs/<KEY>/state.json` (if it exists) |
| Avg tokens per ticket | mean of `tokens_consumed` (runs without the field are excluded) |
| Avg cost per ticket | mean of `cost_usd` (nulls are excluded) |
| Failed-ticket reasons histogram | bucket `outcome` and `last_error.status` |

If `--compare-previous`, compute deltas against the previous retrospective's metrics and tag each with ↑ / → / ↓ (use `±5 %` band for "→").

### Step 4 — Surface lessons by category

For each lesson in `state.global.json.lessons[]` with `seen_count >= --min-evidence` and severity >= `--severity`, classify into one of four actionable categories. Use this rubric:

| Category | Heuristic |
|---|---|
| **Config tuning** | `topic` ∈ {`verify-flaky-*`, `verify-slow-*`, `graph-dependency-missed-*`}, OR recommendation mentions `fad.config.yml` / a numeric threshold |
| **Prompt drift** | `topic` ∈ {`low-automatic-AC-coverage`, `spec-open-questions-recurring`, `graph-divergence-spec-vs-actual`}, OR scope is a skill name |
| **Stack-block staleness** | `topic` mentions stack version or a framework upgrade detected, OR `topic` ∈ {`graph-staleness-*`} (the knowledge graph drifted behind the code) |
| **Policy gap** | `topic` ∈ {`jira-transition-name-not-cached`, `push-divergence-or-credentials`, `graph-hook-absent-*`}, OR the lesson references a step/path in `fad-commit` / `fad-create-pr` / `fad-next-ticket` |

> Graph-integration topics (only present when `config.graph.enabled`): `graph-hook-absent-*` (commit hook not rebuilding the graph → Policy gap, fix is installing the hook or `staleness.policy=update`), `graph-staleness-*` (graph queried while stale → Stack-block staleness), `graph-dependency-missed-*` (affected set empty though the diff has dependents → Config tuning), `graph-divergence-spec-vs-actual` (spec under-predicted affected repos vs. graph evidence → Prompt drift). They flow through the same `state.global.json.lessons[]` pipeline and impact scoring as every other lesson.

If a lesson does not fit cleanly, put it under "Other" — do not invent a category.

Each surfaced lesson becomes a **recommendation**: { category, severity, topic, evidence (tickets + run.log paths), proposed change, current value (when known), confidence }.

`confidence` is `high` if `seen_count >= 4`, `medium` if `seen_count >= 2`, `low` otherwise (but `low` only appears if the user lowered `--min-evidence` below 2).

### Step 5 — Rank recommendations by impact

Impact score (used only for ordering — show it in the report):

```
impact = severity_weight × seen_count × scope_breadth
  severity_weight: blocker=4, warn=2, info=1
  scope_breadth:   "all"=3, single repo.id=2, prompt-only=1
  (legacy entries with scope "both" are mapped to "all"; legacy "backend"/"frontend"
   are treated as single repo.id with breadth=2)
```

Sort descending. Stable tie-break on `topic` alphabetical for reproducibility.

### Step 6 — Render the report

Write to `<export_path>` (default `<project_root>/.fad/retrospectives/<YYYY-MM-DD>-<window-id>.md`). Use exactly this structure:

```markdown
# FAD Retrospective — <date> — <window-id>

> Generated by `fad-retrospective` over <N> runs · <sprints joined by comma or "ad-hoc window">.
> This report proposes changes to **the FAD plugin itself**. The user is the reviewer.

## Window
- From: <ISO start>
- To: <ISO end>
- Runs analyzed: <N> (success: <s>, partial: <p>, aborted: <a>)
- Sprints in window: [<id>, ...] or `ad-hoc`
- Min evidence threshold: `seen_count >= <min>`
- Min severity surfaced: `<sev>`

## Key metrics
| Metric | Value | vs previous |
|---|---:|---:|
| Closure rate | <X> % | <delta-arrow> |
| Avg wall-time per ticket | <m> min <s> s | <delta-arrow> |
| AC review verified rate | <X> % | <delta-arrow> |
| Tickets multi-repo / single-repo | <N> / <M> | — |

**Per-repo verify retries** (one row per repo.id observed in the window):

| Repo | Avg verify retries | vs previous |
|---|---:|---:|
| <repo.id> | <r> | <delta-arrow> |
| ... | ... | ... |

## Glad — what worked
<Auto-derived bullets from positive signals: zero-retry tickets, AC coverage spikes, no policy gaps in window. Maximum 5 bullets.>

## Sad — what slowed us down
### Config tuning candidates
<Rec table or empty>

### Prompt drift detected
<Rec table or empty>

## Mad — what broke
### Policy gaps
<Rec table or empty>

### Stack-block staleness
<Rec table or empty>

## Recommendations (ranked by impact)
| # | Impact | Category | Topic | Confidence | Proposed change |
|---|---:|---|---|---|---|
| 1 | 24 | config | verify-flaky-web-app | high | Bump `verify.retry` from 2 to 3 in `fad.config.yml` |
| 2 | 16 | prompt | low-automatic-AC-coverage | medium | Add rule to `fad-writing-specs` Step 3 self-review: when AC mentions "responsive" / "visual", classify as `needs_human_review` upfront |
| ... | | | | | |

## Action items (to apply manually)
- [ ] Edit `fad.config.yml` → `verify.retry: 3` (rec #1)
- [ ] Edit `skills/fad-writing-specs/SKILL.md` → add the responsive/visual rule (rec #2)
- [ ] (Optional, mode 2) Run `/rogue-full-auto-dev:fad-retrospective --propose-pr` to open a draft PR with these changes — not implemented yet

## Lessons below evidence threshold (revisit next retro)
- <topic> · severity=<s> · seen_count=<n>/N · scope=<scope> — keep observing

## Methodology
- Source: `<project_root>/.fad/state.global.json`
- Window selection: <which flag used>
- Impact formula: `severity_weight × seen_count × scope_breadth`
- This retrospective is read-only. No file was modified. No PR was created.
```

### Step 7 — Append to `state.global.json`

Read the file, add an entry to `retrospectives[]` (create the field if absent):

```json
{
  "generated_at": "<ISO>",
  "window": {"from": "...", "to": "...", "sprint_id": "<id|null>", "runs_count": <N>},
  "metrics_snapshot": {"closure_rate": 0.78, "avg_wall_seconds": 384, ...},
  "report_path": ".fad/retrospectives/<filename>.md",
  "top_recommendations": [
    {"rank": 1, "category": "config", "topic": "verify-flaky-frontend", "confidence": "high"},
    {"rank": 2, "category": "prompt", "topic": "low-automatic-AC-coverage", "confidence": "medium"},
    {"rank": 3, "category": "policy", "topic": "jira-transition-name-not-cached", "confidence": "high"}
  ]
}
```

Truncate `retrospectives[]` to the last 20 entries.

Write the file back. Non-blocking on failure: if the write fails, the report on disk is still valid — emit a visible warning to the user.

### Step 8 — Emit guidance

After the report, emit a single block to the user:

```
✓ Retrospective written to <path>
  Recommendations: <total>  (config: <n>, prompt: <n>, policy: <n>, stack: <n>)
  Top action: <rank-1 topic>

Open the report to review. Apply recommendations manually by editing the
files listed under "Action items". A future v0.5 will offer a `--propose-pr`
flag (mode 2) to open a draft PR automatically; not available yet.
```

If `total_recommendations == 0`, emit instead:

```
✓ Retrospective written to <path>
  No recommendations above the evidence threshold (seen_count >= <min>).
  Either the agent is performing well, or the window is too small.

Tip: re-run with `--min-evidence 1` to surface single-occurrence signals.
```

## Window scoping rules

When neither `--sprint` nor `--last` nor `--since` is provided:

1. If `state.global.json.retrospectives[]` is non-empty: window starts at the last `generated_at`, ends at the most recent `runs[].completed_at`.
2. Otherwise: window = last 10 runs.

If the window contains < 3 runs, emit a warning at the top of the report: *"Window contains only <N> runs — recommendations are low-confidence."*

## Self-test sanity

Before writing the report, sanity-check:
- Window has at least one run. If zero: emit *"No runs in the requested window."* and exit without writing.
- For every recommendation in the report, the cited evidence path (`first_seen_run`) is reachable via `Read` — if not, downgrade confidence by one level and add a note in the report.

## Idempotency

Running `/fad-retrospective` twice in a row with the same window produces the same report (same path, overwritten — not appended). The `retrospectives[]` entry in `state.global.json` is replaced (matched by exact `generated_at` ISO at second-precision is impractical; match by `report_path`).

## Logging

Append a single line per run to `.fad/retrospectives/retrospective.log` (JSONL):

```jsonl
{"ts":"...","window":{"from":"...","to":"...","sprint_id":"..."},"runs":17,"recommendations":4,"top_topic":"verify-flaky-frontend"}
```

This log is useful for trend analysis across many retros.

## DO NOT

- DO NOT modify `fad.config.yml`, any SKILL.md, or any plugin file. **Mode 1 is read-only.** Proposed changes go in the markdown report under "Action items"; the user applies them manually.
- DO NOT modify any `.fad/runs/*/state.json` or any source under the user's repos.
- DO NOT call MCP Atlassian or any external API. Everything needed is in `state.global.json` and `fad.config.yml`.
- DO NOT execute `Bash` for anything but the read-only schema gate of Step 1. Pure file reads via `Read`/`Glob` and pure writes via `Write` (only to `.fad/retrospectives/` and the single mutation to `state.global.json.retrospectives[]`).
- DO NOT invent recommendations not backed by `state.global.json` evidence. Every recommendation must cite at least one ticket + run.log path.
- DO NOT generalize from `seen_count == 1` unless the user explicitly lowered `--min-evidence` to 1 — and even then, mark confidence as `low`.
- DO NOT emit ceremonial closing phrases.
