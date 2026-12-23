# Certification fixtures

Each `case-XX-*/` directory validates the **stable section identifiers** that `fad-certify` would render for a given combination of inputs.

## Directory layout

```
case-XX-<slug>/
  input/
    state.json          # single-ticket run state (ticket mode)  — OR —
    sprint-state.json   # sprint-level state (sprint mode)
    config.yml          # fad.config.yml v2 for this case
    spec.md             # sample spec / acceptance criteria
    ac-review.md        # sample AC review (pass/fail per criterion)
    diff.patch          # unified diff representing the code change
    loaded-skills.txt   # (optional) one plugin id per line listing which
                        #   qa-* plugins are "installed" for this case
                        #   (empty = no qa plugin available)
    sprint-context.yml  # (optional, case-05 only) presence triggers
                        #   skip-per-ticket-certification gating logic
    README.md           # (optional) inline notes for unusual cases
  expected/
    sections.txt        # stable section identifiers expected to render,
                        #   one per line — OR — a single SKIPPED sentinel
```

## Stable section identifiers

From the skill (`fad-certify/SKILL.md §4`), in render order:

```
SCOPE
ENVIRONMENT
SMOKE
PER_TICKET
EDGE_CASES
SQL            ← CONDITIONAL: only when diff touches DB migrations/entities
COVERAGE_MATRIX
AUTOMATED_QA   ← CONDITIONAL: only when a qa-* plugin is mapped AND installed
GO_NO_GO
OPERATIONAL_NOTES
```

The two CONDITIONAL identifiers (`SQL`, `AUTOMATED_QA`) appear in `expected/sections.txt` only for cases where the conditions are met.

## SKIPPED sentinel

When `sprint-context.yml` is present in `input/`, `fad-next-ticket` skips per-ticket certification entirely (the sprint orchestrator runs it once for the full sprint). In that case `expected/sections.txt` contains the single sentinel line:

```
SKIPPED:sprint_mode
```

## Cases

| Case | Mode | DB change | qa plugin loaded | Expected conditional sections |
|---|---|---|---|---|
| case-01-sprint-multi-repo | sprint | yes (backend migration) | qa-flutter | SQL + AUTOMATED_QA |
| case-02-ticket-frontend | ticket | no | qa-flutter | AUTOMATED_QA only |
| case-03-ticket-db-change | ticket | yes (migration) | none | SQL only |
| case-04-repo-without-qa-plugin | ticket | no | none | neither |
| case-05-ticket-in-sprint-mode | ticket | n/a | n/a | SKIPPED sentinel |

## Validation procedure

Until an automated harness exists, run manually:

1. For each case, resolve whether `SQL` and `AUTOMATED_QA` would fire by inspecting `input/diff.patch` (DB touch) and `input/loaded-skills.txt` (plugin installed).
2. Diff the computed identifier list against `expected/sections.txt`.

Quick listing of all `expected/sections.txt` paths:

```
python -c "import glob; [print(p) for p in sorted(glob.glob('tests/certification-fixtures/case-*/expected/sections.txt'))]"
```

The implementation in `fad-certify/SKILL.md §4` is the canonical source of truth for section conditionality; these fixtures are the executable contract.
