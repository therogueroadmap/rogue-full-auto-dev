---
name: fad-verify
description: Runs deterministic verification (build + tests + analyze) on a FAD project repo according to fad.config.yml. Returns green/red status with structured failures. Use when the orchestrator finishes an implementation phase.
model: sonnet
user-invocable: false
---

# fad-verify

Auxiliary skill that runs verification on one of the repos (any `repo.id` declared in `fad.config.yml v2`) and returns a verdict to the orchestrator.

## Inputs

- `repo`: `<repo.id>` — any id declared in `fad.config.yml v2 repos[]` (e.g. `"api"`, `"web"`, `"mobile"`).
- `config`: the loaded `fad.config.yml v2` (in particular `repos[where id=<repo>].build.*` and `repos[where id=<repo>].verify.*`).
- `branch`: current branch of the repo (`<branch_name>` from `state.json`).
- `base_branch`: base branch for diffs (typically `develop`).
- `scope`: `"affected"` or `"full"` (inherited from `config.verify.scope`).
- `attempt`: current attempt number (1-based).

## Procedure

Code review happens once, in the execution phase's final review (`rogue-workflow:subagent-driven-development`, invoked by `fad-subagent-driven-development`); this skill stays deterministic.

**Pre-step — Schema gate.** Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>`. On `version_key_misnamed` print `message` verbatim and abort; on `schema_legacy` print the standard schema-legacy message (see fad-next-ticket «Configuration loading») and abort. On any other `ok: false`, print `message` verbatim and abort. This is the first line of defense in case the orchestrator forgets the check.

### Step 1 — Determine commands to run (declarative rule)

Read `config.repos[where id=<repo>].verify.include`. Each entry is a name `<prefix>-<action>` where:

- `<prefix>` identifies the toolchain (not used for mapping; it is descriptive only).
- `<action>` identifies the command within `config.repos[where id=<repo>].build`. To map:
  1. Replace hyphens with underscores: `format-check` → `format_check`, `build` → `build`, `test` → `test`.
  2. Concatenate with `_cmd`: `format_check_cmd`, `build_cmd`, `test_cmd`.
  3. If `scope: affected` and the variant `<action>_affected_cmd` exists in config, use it instead of `<action>_cmd`. If the affected variant does not exist, use the base one.

Example (three steps, without assuming a specific stack):

| Entry in `config.repos[id=<repo>].verify.include` | `<action>` | Lookup in `config.repos[id=<repo>].build` | Affected (if scope=affected) |
|---|---|---|---|
| `<prefix>-test` | `test` | `test_cmd` | `test_affected_cmd` if it exists |
| `<prefix>-build` | `build` | `build_cmd` | (typically does not apply) |
| `<prefix>-format-check` | `format_check` | `format_check_cmd` | n/a |

Exclude the names listed in `config.verify.exclude_in_mvp` (top-level, global).

**Pre-step install (frontends with package manager):** if `config.repos[where id=<repo>].build.install_cmd` exists, run it before the first command if dependencies are not installed (heuristic by toolchain: for npm/yarn/pnpm, `node_modules/` absent or lockfile changed; for Maven/Gradle, not applicable — the test command already resolves them). Cache the decision per session. Right before running `install_cmd`, run `python "${CLAUDE_PLUGIN_ROOT}/scripts/worktree_prep.py" unlink-modules "<repo_path>"`, where `<repo_path>` is the folder where the install will run (the worktree when the ticket runs in worktrees). A sprint worktree links `node_modules` to the main checkout, and the install would empty that folder; the command removes only the link and does nothing to a real folder. If it exits with an error, do not run `install_cmd`: report the repo as red with that error. If it answers `unlinked` and `<repo_path>` is not a sprint worktree, tell the user in one line that the `node_modules` link was removed.

### Step 2.0 — Graph-assisted affected set (optional, capability-detected)

If `config.graph.enabled` is true **and** `config.graph.use_for.verify_affected` is not `false`, prefer the code knowledge graph (graphify) over the diff+convention heuristic — but **only when the graph is fresh**. This is non-blocking: any miss falls through to the General algorithm in Step 2.

1. **Freshness gate.** The graph lives at `<repo.path>/graphify-out/graph.json` and records the commit it was built at. Check it with the zero-dependency plugin helper (read-only; it never invokes graphify):
   ```bash
   python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" status "<repo.path>" --head "$(git -C '<repo.path>' rev-parse HEAD)"
   ```
   - `exists:false` → no graph for this repo. Skip to Step 2 General algorithm (current behavior). No signal.
   - `fresh:false` (graph older than HEAD) → apply `config.graph.staleness.policy`:
     - `update` → run `/graphify <repo.path> --update`, then re-check `status`; if now fresh, continue.
     - `warn` (default) or `ignore` → skip to Step 2 General algorithm and emit a `graph-staleness-<repo>` lesson signal (severity `warn`) for `fad-retrospective`.
2. **Compute the affected test set** from the changed files:
   ```bash
   git diff --name-only -z <base_branch>..HEAD | xargs -0 python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" affected-tests "<repo.path>"
   ```
   The `tests` array is the **transitive closure** of test files reachable from the changed files (member-level edges are followed, so it catches consumers a convention regex misses). Map that array to the placeholder shape the affected command expects:
   - `{classes}` (JVM): convert each `src/test/.../XTest.java` to its fully-qualified class name.
   - `{paths}` (Jest/Vitest): pass the test file paths as-is.
   - `{files}`: the raw changed-file list (graph not needed).
3. **Fallback contract.** If the helper errors, returns `{"error": ...}`, or yields an **empty** `tests` array, fall through to the Step 2 General algorithm. The graph optimizes the affected set; it is **never** required for correctness, and an empty graph result is not authoritative (a convention match may still find tests).

### Step 2 — Resolve placeholders in affected commands

If Step 2.0 produced a test set, the placeholders are already resolved — skip to Step 3 (the quoting rule below still applies). Otherwise (no graph, stale graph, or empty graph result) resolve them here.

The `<action>_affected_cmd` commands may contain placeholders in braces that you resolve by reading the diff:

- `{classes}` — list of relevant test classes, comma-separated. Convention by toolchain (typical):
  - **Java/JVM:** modified `src/main/.../X.java` files → look for `src/test/.../XTest.java` and `XIT.java`. The list uses fully qualified names with `.`.
  - **Other languages:** consult `config.repos[where id=<repo>].path / CLAUDE.md` for the class-specific test convention.
- `{paths}` — list of file paths, space-separated. Typical convention:
  - For Jest/Vitest-style frontends: paths of modified `src/**/*.{ts,tsx,js,jsx}` files; the test runner infers related tests.
  - For tools that expect test file paths, `config.repos[where id=<repo>].path / CLAUDE.md` defines the convention.
- `{files}` — raw list of modified files (unfiltered by convention).

In the command, put each file name of `{paths}` and `{files}` in single quotes: inside double quotes Bash expands `$`, and `app/$id.tsx` is lost.

General algorithm:

1. Run `git diff --name-only <base_branch>..HEAD`.
2. Identify the placeholder in the affected command.
3. Apply the toolchain convention (consult `config.repos[where id=<repo>].path / CLAUDE.md` if it has a "tests-affected Convention" section). If no convention is documented, use the toolchain's standard heuristic.
4. If the result is empty, **fallback to `<action>_cmd`** (full suite) and emit *"No specific tests found for the modified files; running full suite."* (without a ceremonial closing phrase).
5. If the result has files but no tests (case "changes without coverage"), report it and consider the command as skipped (not failed).

### Step 3 — Execute commands

For each resolved command:

1. Announce: *"Verifying: `<command>` (timeout `<seconds>`)"*.
2. Execute via Bash tool in the repo directory.
3. Capture stdout, stderr, exit code, elapsed time.
4. If exit code != 0:
   - Mark this command as `failed`.
   - Truncate logs if > 200 lines: keep first 80 + last 80.
   - Continue with the following commands (do not abort the verify here — we want to know all failures).
5. If exit code == 0: mark as `passed`.

### Step 4 — Build output

**Skill output** — the following verdict is held in memory for the next phase to consume:

```yaml
status: "green" | "red"
attempt: <number>
duration_seconds: <total>
commands_run:
  - name: <prefix>-<action>           # taken from config.repos[id=<repo>].verify.include
    cmd: "<executed command, with placeholders already resolved>"
    status: "passed" | "failed"
    duration_seconds: <int>
    exit_code: 0
    logs: "<truncated if >200 lines>"
failures:
  - "<executive summary of what failed and where>"
```

## Retries

This skill **does not** decide to retry — that is the orchestrator's responsibility (which knows about `verify.retry`). You return the verdict, it decides.

## Dry-run mode

If the orchestrator passes `dry_run: true`, you **do** run the commands (we want to know if it compiles), but you **do not** modify anything. Verification is read-only by nature.

## DO NOT

- DO NOT `git checkout` or change branches.
- DO NOT modify code if tests fail ("auto-fix"). Fixing is the executor's responsibility in another phase.
- DO NOT transition Jira tickets.
- **DO NOT emit ceremonial closing phrases** like *"Returning verdict to orchestrator"*, *"Verify completed, reporting"*, *"End of skill"*. Finish by leaving the verdict available and nothing more — the orchestrator interprets the `status: green | red` and continues automatically.
