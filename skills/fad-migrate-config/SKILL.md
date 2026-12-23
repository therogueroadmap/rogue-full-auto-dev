---
name: fad-migrate-config
description: Migrates a FAD project's fad.config.yml from schema v1 to v2. Reads the legacy config, generates fad.config.yml v2 + fad-repos.yml (manifest), backs up the original as fad.config.yml.v1.bak. One-shot, idempotent. Use when a plugin command aborts with a schema-legacy message.
model: sonnet
---

# fad-migrate-config

One-shot migration skill that converts a FAD project from schema v1 to v2.

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the first that is set of: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

YAML keys and values stay as written.

## Initial announcement

*"Activating fad-migrate-config. I will read the current fad.config.yml, generate the v2 schema + the fad-repos.yml manifest, and back up the original. The plugin will not touch repos, git, or Jira."*

## Inputs

- `project_root`: absolute path of the FAD project (the folder containing `fad.config.yml`). Default: current working directory. The skill takes no arguments.

Prerequisites: invoke from the root of the FAD project, and the current config must be v1 (no `schema_version`, or `schema_version: 1`). It is a one-shot, idempotent operation that needs no network.

## Procedure

### Step 1 — Locate the config

Look for `<project_root>/fad.config.yml`. If absent, abort with:

> *"No `fad.config.yml` found at `<project_root>`. Nothing to migrate. If this is a new project, run `/rogue-full-auto-dev:fad-onboard` instead."*

### Step 2 — Detect schema version

Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>` before parsing the YAML: on `version_key_misnamed` print `message` verbatim and abort (do not migrate a misnamed v2); on any other `ok: false` (for example `role_missing`), print `message` verbatim and abort; on `ok: true`, abort with:

> *"ABORT: Config is already v2 (`schema_version: <N>`). Nothing to migrate."*

On `schema_legacy`, continue with the migration. Then parse the YAML.

If parse fails (malformed YAML), abort with:

> *"ERROR: `fad.config.yml` is not valid YAML. Parse error: <message>. Aborting. Original file preserved."*

### Step 3 — Map v1 → v2

Build the v2 structure in memory:

- `schema_version: 2`
- `project` ← copy verbatim
- `repos[]`: produce two entries:
  - From `repos.backend`: `id: "backend"`, `name`, `path`, `type`, `role: backend`, `build_tool`, `base_branch`. Embed `build.backend.*` as `repos[0].build.*`. Embed `verify.include_backend` as `repos[0].verify.include`.
  - From `repos.frontend`: analogous with `id: "frontend"`, `role: frontend`, `package_manager`, `build.frontend.*`, `verify.include_frontend`.
- `verify`:
  - `exclude_in_mvp` ← copy
  - `retry` ← copy
  - `scope` ← copy
- `git` ← copy verbatim
- `jira`:
  - All scalar fields ← copy
  - `component_to_repo: {}` (empty, user must fill manually)
  - `cloud_id`: default `null` if absent
- `conventions`:
  - `commit_scope_by_repo.backend` → `commit_scope_by_repo.backend` (keyed by new repo id, which equals "backend" in v1→v2 migration)
  - `commit_scope_by_repo.frontend` → `commit_scope_by_repo.frontend`
  - Rest copy verbatim.

### Step 4 — Build the manifest

In memory, build `fad-repos.yml`:

```yaml
schema_version: 1
project:
  name: <v1.project.name>
  root: <v1.project.root>
repos:
  - id: backend
    path: <v1.repos.backend.path>
    type: <v1.repos.backend.type>
    role: backend
    base_branch: <v1.repos.backend.base_branch>
  - id: frontend
    path: <v1.repos.frontend.path>
    type: <v1.repos.frontend.type>
    role: frontend
    base_branch: <v1.repos.frontend.base_branch>
```

### Step 5 — Validate

Run the validator (`${CLAUDE_PLUGIN_ROOT}/scripts/validate-config.py`) against:
- The new v2 config (`${CLAUDE_PLUGIN_ROOT}/schemas/fad.config.yml.schema.json`)
- The new manifest (`${CLAUDE_PLUGIN_ROOT}/schemas/fad-repos.yml.schema.json`)

If either fails, abort with the validation errors and write nothing.

### Step 6 — Detect unknown fields → warnings

For any top-level key in v1 not in {`project`, `repos`, `build`, `verify`, `git`, `jira`, `conventions`}, emit a warning:

> *"WARNING: Field `<name>` in v1 was not migrated to v2 (unknown field). Preserved verbatim in `fad.config.yml.v1.bak` for reference."*

Collect warnings into a list.

### Step 7 — Detect existing target files

If `<project_root>/fad-repos.yml` exists, use `AskUserQuestion`:
- *"`fad-repos.yml` already exists. Overwrite, abort, or merge?"*
- Options: `Overwrite`, `Abort`, `Merge` (default: `Abort`).

If `<project_root>/fad.config.yml.v1.bak` exists, append a numeric suffix (`.v1.bak.2`, `.v1.bak.3`, ...) until unused.

### Step 8 — Write files atomically

1. `mv <project_root>/fad.config.yml <project_root>/fad.config.yml.v1.bak` (or `.v1.bak.<N>`)
2. Write `<project_root>/fad.config.yml` (v2)
3. Write `<project_root>/fad-repos.yml` (if not aborting per Step 7)

If any write fails, restore the `.bak` to its original name and exit.

### Step 9 — Summary

Print:

```
✓ Migration complete.

Files written:
  <project_root>/fad.config.yml      (v2)
  <project_root>/fad-repos.yml       (manifest)

Backup:
  <project_root>/fad.config.yml.v1.bak

Warnings:
  <list, or "(none)">

Pending manual completion:
  - jira.component_to_repo: empty. Fill in component name → repo id mappings
    if you want the Jira-based fallback in /rogue-full-auto-dev:fad-next-ticket. Example:
        component_to_repo:
          "Backend":  backend
          "Frontend": frontend

Next steps:
  - Review fad.config.yml v2 and fad-repos.yml.
  - Edit jira.component_to_repo as noted above (optional).
  - Run /rogue-full-auto-dev:fad-status to verify the new config loads cleanly.
```

## DO NOT

- DO NOT touch `.fad/` — existing run state stays as is.
- DO NOT use the network.
- DO NOT touch any repo, git branch, or Jira ticket.
- DO NOT delete the `.bak` file under any circumstance.
- DO NOT emit ceremonial closing phrases. End with the Step 9 summary.
