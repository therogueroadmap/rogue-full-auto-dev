# Extended comments fixtures

Each `case-XX-*/` directory contains:

- `input/state.json` — minimal `state.json` snapshot enough to evaluate triggers.
- `input/state.global.json` (optional) — only for fixtures that test outlier or lesson detection.
- `input/spec.md` (optional) — only for fixtures that test parse-of-spec triggers (A3, B2, D1).
- `input/plan.md` (optional) — only for fixtures that test parse-of-plan triggers (A1).
- `input/config-override.yml` (optional) — overrides the default config for `extended_comments` (master switch or per-section toggles).
- `expected/sections.txt` — one section id per line (e.g. `A1\nB1\nD2\n`). Empty file = no comment emitted.

The implementation in `fad-commit/SKILL.md` Step 7.0 is the canonical source of truth for the trigger logic; fixtures are the executable contract.

## Manual run procedure

Until automated, validation is manual: dispatch the relevant trigger logic against each fixture's `input/` and diff the output against `expected/sections.txt`. A future automated harness (Python script) would invoke the logic and report pass/fail across all fixtures.
