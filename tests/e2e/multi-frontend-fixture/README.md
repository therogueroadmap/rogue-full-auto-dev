# E2E-3 — Synthetic multi-frontend fixture

Tests the orchestrator's behavior when a ticket touches two frontend repos with no backend.

## Setup

```bash
cd tests/e2e/multi-frontend-fixture
mkdir -p fake-project/web-a fake-project/web-b
( cd fake-project/web-a && git init && git commit --allow-empty -m "init" )
( cd fake-project/web-b && git init && git commit --allow-empty -m "init" )
```

## Run

In Claude Code, with cwd at this fixture directory:

```
/fad-onboard
```

This validates `fad-repos.yml` and produces `fad.config.yml` v2 (it creates no `CLAUDE.md`). Then:

```
/fad-next-ticket --dry-run --ticket SYNTHETIC-1
```

Provide the synthetic plan via `--plan synthetic-plan.md` (if the orchestrator supports a plan override flag in dry-run; if not, hand-place it at `.fad/runs/SYNTHETIC-1/plan.md` after Phase 3).

## Expected

- `state.active_repos == ["web-a", "web-b"]`.
- `tier_backend == []`, `tier_frontend == ["web-a", "web-b"]`.
- Phase 6 loops twice in declaration order.
- Phase 7 generates 2 diffs, 2 commit messages, 2 placeholders for PRs.
- `state.current_phase == "completed_dry_run"`.

## Pass/fail capture

Record the outcome in `tests/e2e/results-<YYYY-MM-DD>.md`:

```markdown
## E2E-3 — multi-frontend dry-run (<date>)

- Orchestrator phase trace: <copy from run.log>
- state.active_repos: <observed>
- state.tier_progress: <observed>
- state.current_phase final: <observed>
- Pass/fail: <PASS | FAIL>
- Notes: <any divergence from expected>
```
