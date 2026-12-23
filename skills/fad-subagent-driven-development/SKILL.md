---
name: fad-subagent-driven-development
description: Use when fad-next-ticket must execute a FAD multi-repo plan for one repo. Adapts the plan (filters it to that repo) and delegates execution to rogue-workflow:subagent-driven-development, then collects task commits and rulings. FAD keeps ownership of push, PR and Jira. Also has a minimal standalone mode for the fad-writing-plans handoff (no ticket, no closure commit).
model: sonnet
user-invocable: false
---

# FAD Subagent-Driven Development (adapter)

Thin adapter. It filters the ticket's multi-repo plan down to one repo and hands execution to `rogue-workflow:subagent-driven-development`. Dispatch tables, model selection, prompts, timeouts and review loops belong to that skill, not to this one.

## Modes

- **Orchestrated** (invoked by `fad-next-ticket` with `plan_path` and `repo_prefix`): the full process below, steps 1-5.
- **Single-step** (orchestrated with `mode`): `mode=level` runs only the next pending level of the filtered plan; `mode=review` runs only the final review and its single fix wave once every level is closed. Used by `fad-tramo`, which dispatches one level or one review per tramo. Without `mode`, the orchestrated process runs whole.
- **Standalone** (invoked without `plan_path`/`repo_prefix`, e.g. from the `fad-writing-plans` handoff with `auto=true`): run step 1 (precondition), then invoke `rogue-workflow:subagent-driven-development` directly with the `Skill` tool on the plan that was just written, from the current working directory, with no FAD driver block, and stop. Defaults: the plan is the file the caller just saved (`docs/superpowers/plans/<filename>.md`), the repo is the current working directory, and base branch, spec and Close options are whatever rogue-workflow decides on its own. There is no ticket: no plan filtering, no clean-tree check here (rogue-workflow's own Setup handles it), no `FAD-Ticket-Closure` closure commit, and no outputs to collect for an orchestrator. `auto` changes nothing.

## Inputs

- `repo_id`: repo being executed.
- `repo_path`: absolute path, already resolved with `effective_repo_path`. All commands run from here.
- `repo_prefix`: `config.repo_by_id[repo_id].path`.
- `all_prefixes`: every `config.repos[].path`, comma-separated.
- `plan_path`: `<run_folder>/plan.md` (multi-repo plan).
- `spec_path`: `<run_folder>/spec.md`.
- `run_folder`, `ticket_key`, `commit_scope`.
- `base_branch`: `state.effective_base[repo_id]`.
- `mode` (optional): `level` | `review`; absent = current behavior (every level, then the final review).
- `rulings_path`: `<run_folder>/rulings-<repo_id>.md`. Written only by `mode=review` or by a run without `mode`.
- `auto` (bool): kept for signature compatibility only. `rogue-workflow` does not pause between tasks, so it does not change the internal execution.
- `worktree_base`: accepted and unused. `rogue-workflow` creates no worktrees; the sprint already provides them at `repo_path`.

## Outputs (in memory)

- `status`: `done` | `blocked` | `skipped`.
- `blocked_reason` (when blocked): includes `levels_incomplete` (`mode=review` with levels still open in the checkpoint).
- `task_commits`: short SHAs, oldest first.
- `rulings_path`: `<run_folder>/rulings-<repo_id>.md`.
- `filtered_plan_path`: `<run_folder>/plan-<ticket_key>-<repo_id>.md` (named per ticket: rogue-workflow's checkpoint keys on the plan filename, so a name shared across tickets would inherit a stale `completed_levels`).

## Process

### 1. Precondition

If `rogue-workflow:subagent-driven-development` is not among the available skills, return `status: blocked`, `blocked_reason: rogue_workflow_missing`, and tell the user to install the plugin (minimum version `0.3.2`): `/plugin install rogue-workflow@therogueroadmap`. Stop.

If it is available, record `<rogue-workflow>` = the rogue-workflow plugin's root directory, taken from the available-skills/plugins listing that locates that skill (two levels above its `skills/subagent-driven-development/` directory). Never write a literal path for it.

### 2. Filter the plan

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/plan_filter.py" \
  --plan "<plan_path>" --repo-prefix "<repo_prefix>" \
  --all-prefixes "<all_prefixes>" --out "<run_folder>/plan-<ticket_key>-<repo_id>.md"
```

- Exit 2: `status: blocked`, `blocked_reason: plan_defect: <error from the script>`. Stop.
- JSON on stdout with `tasks: []`: `status: skipped`. Stop.
- Otherwise `filtered_plan_path` is the file written by `--out`.

### 3. Clean tree

```bash
git -C "<repo_path>" status --porcelain -- . ':(exclude)docs/superpowers/plans/.controller-state.json'
```

If the output is not empty, check for a resumable ledger before blocking. Resolve the workspace of the filtered plan with the `<rogue-workflow>` value recorded in step 1:

```bash
bash "<rogue-workflow>/skills/subagent-driven-development/scripts/sdd-workspace" -C "<repo_path>" "<filtered_plan_path>"
```

Capture its stdout as `<workspace>`.

If `<rogue-workflow>` could not be resolved and the tree is dirty, return `status: blocked`, `blocked_reason: dirty_tree`. Stop.

If `<workspace>/progress.md` exists, the tree is dirty because of a previous partial run: continue (the delegated skill resumes from its ledger). If it does not exist, return `status: blocked`, `blocked_reason: dirty_tree`. Stop.

### 4. Delegate

Invoke `rogue-workflow:subagent-driven-development` with the `Skill` tool, from `repo_path`, with this driver block as active context (replace placeholders with the input values):

```text
FAD driver block
- Plan file: <filtered_plan_path> (absolute). Spec: <spec_path>. Base branch: <base_branch>.
- Commit message per task: <type>(<commit_scope>): <task title> [<ticket_key>]. Never write FAD-Ticket-Closure in a task commit.
- Every commit, fix commits included: write its message with the Write tool to <run_folder>/commit-task-<N>.txt (absolute path, one file per commit) and use `git commit -F "<that file>" -- <files>`, never `-m`: titles come from the ticket and Bash would run any $(...) or backticks in them. If the file already exists from an earlier attempt, read it first and then overwrite it; never run the command with an old file.
- Before any dependency install (`npm ci`, `npm install` or similar), implementers included, run `python "<absolute plugin path>/scripts/worktree_prep.py" unlink-modules "<repo_path>"`: a worktree may link `node_modules` to the main checkout and the install would empty it. If it exits with an error, do not install: report BLOCKED with that error. Copy this rule into every implementer and fix prompt.
- A dirty tree from this plan's previous partial run is expected: resume from the ledger instead of stopping.
- Never write, edit or regenerate any CLAUDE.md file. <!-- fad-rule: no-claude-md -->
<mode line>
<close line>
- This block takes precedence over the skill's stopping rules per its driver contract.
```

`<absolute plugin path>` is `${CLAUDE_PLUGIN_ROOT}`: write the resolved absolute path in the block, never the variable, which may not be substituted in text passed to a subagent.

Fill `<mode line>` and `<close line>` by `mode`:

- `mode=level`: `<mode line>` = "Run only the next pending level (single-level mode of the driver contract); do not run the final review or Close. Dispatch one reviewer per task after its implementer; a self-review by the controller does not replace it." No `<close line>`: do not write rulings.
- `mode=review`: `<mode line>` = "All levels are closed in the checkpoint; run only the final review and its single fix wave; no Finish, no Close." `<close line>` = "Then write the "Rulings I made" list to <rulings_path> (write `None` when empty), run the full suite and stop; do not present merge/push/keep options."
- Without `mode`: `<mode line>` = "Without `mode`, run every level, then the final review and its single fix wave, as the skill defines." `<close line>` = "At Close: run the full suite; do NOT present merge/push/keep options and do not push; write the "Rulings I made" list to <rulings_path>; stop. FAD owns push, PR and Jira."

For `mode=review`, before and after the review read `completed_levels` from `docs/superpowers/plans/.controller-state.json` (its `plan` field must be the filtered plan) and compare it with the distinct levels of the filtered plan (`plan_filter.py` prints `levels`, a task→level map, in its stdout JSON: use `sorted(set(levels.values()))`). If any level is missing before the review, or the set changed after it, return `status: blocked`, `blocked_reason: levels_incomplete`.

The filtered plan is regenerated on every invocation under the same name; the checkpoint resets only when that name changes.

### 5. Collect outputs

```bash
git -C "<repo_path>" log --format=%h --reverse <base_branch>..HEAD
```

That list, oldest first, is `task_commits`.

- Without `mode`: if the Close block finished with the full suite green, `status: done`. Otherwise `status: blocked`, `blocked_reason: suite_red`.
- `mode=level`: `status: done` if the level is now in `completed_levels` of the checkpoint. Otherwise `status: blocked`. Write no rulings.
- `mode=review`: `status: done` if the suite is green and `rulings_path` exists (this adapter writes it; CP3 counts it). Otherwise `status: blocked`, `blocked_reason: suite_red`.

Return `status`, `blocked_reason`, `task_commits`, `rulings_path` and `filtered_plan_path` to the caller.

## Rules

- Do not dispatch implementers or reviewers from this skill; only `rogue-workflow:subagent-driven-development` does.
- Orchestrated mode: do not push, open PRs or transition Jira. Those belong to `fad-commit`, `fad-create-pr` and the orchestrator. In standalone mode, rogue-workflow's own Close options apply.
- The closure commit (`FAD-Ticket-Closure`) is made later by `fad-commit`, never here (and never in standalone mode, which has no ticket).
- **Do NOT emit ceremonial closing phrases** such as *"Implementation complete. Returning to orchestrator"*, *"fad-subagent-driven-development done, reporting"*, or *"Skill complete"*. End with the returned outputs; the orchestrator (when this skill is invoked from `fad-next-ticket`) continues with the verify phase in the same turn.
