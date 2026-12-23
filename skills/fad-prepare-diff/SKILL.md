---
name: fad-prepare-diff
description: Generates the combined diff of both FAD repos after a green verify, and proposes commit messages in Conventional Commits format with the Jira key. Output ready to present to the user at Checkpoint 3. Use when the orchestrator finishes the verify phase.
model: sonnet
user-invocable: false
---

# fad-prepare-diff

Auxiliary skill that prepares the artifacts for Checkpoint 3 (pre-commit): a combined diff and the proposed commit messages.

## Inputs

- `ticket_key`: e.g. `PROJ-123`.
- `summary`: the ticket's `summary` field (used to compose the commit message).
- `config`: the loaded `fad.config.yml v2`. **Schema gate.** Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>`. On `version_key_misnamed` print `message` verbatim and abort; on `schema_legacy` print the standard schema-legacy message (see fad-next-ticket «Configuration loading») and abort. On any other `ok: false`, print `message` verbatim and abort.
- `repos_modified`: list of `repo.id` values that have changes (e.g. `["api", "web"]` or any subset of `config.repos[]`).
- `run_folder`: `<project_root>/.fad/runs/<ticket_key>/`.

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the `language` you were given (the dispatch of the tramo, or `language` in `<run_folder>/state.json`). Without one, take the first that is set: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

In commit messages only the description and the body are translated: the type, the scope, `[<TICKET_KEY>]` and the two trailers stay as written.

## Procedure

### Step 1 — Generate the combined diff

For each repo in `repos_modified`:

0. `mb=$(git merge-base <base_branch> HEAD)`. Emit a `Task commits:` block with the output of `git log --oneline <base_branch>..HEAD` (the per-task commits made by the controller).
1. `git diff --stat $mb -- . ':(exclude)docs/superpowers/plans/.controller-state.json'` in the repo → per-file summary.
2. `git diff $mb -- . ':(exclude)docs/superpowers/plans/.controller-state.json'` → full diff. It covers the per-task commits and the residual uncommitted changes. The checkpoint file `docs/superpowers/plans/.controller-state.json` never enters the diff nor `diff.patch`.
3. If the full diff > 1000 lines, **truncate**: keep the first 500 and last 500 with a marker `[... <N> lines omitted ...]` in between.

Compose a single file `<run_folder>/diff.patch` with this structure (repo names read dynamically from `config.repos[where id=<id>].name`, iterating `repos_modified` in declaration order):

```text
=== <config.repos[id=<id>].name> (<id>) ===
Task commits:
<git log --oneline <base_branch>..HEAD output>

<git diff --stat output>

<full or truncated git diff>


=== <config.repos[id=<next-id>].name> (<next-id>) ===
<git diff --stat output>

<full or truncated git diff>
```

Repeat the `=== ... ===` block once per `repo_id` in `repos_modified`.

### Step 2 — Compose the commit messages

For each modified repo, generate the message of the **ticket closure commit** (the per-task commits already exist locally; this one closes the ticket) in Conventional Commits format:

**Format:**
```
<type>(<scope>): <concise description> [<TICKET_KEY>]

<optional body explaining the why (not the what — the code tells that)>

Refs: <link to Jira ticket>
FAD-Ticket-Closure: <TICKET_KEY>
```

**Rules:**

- `type`: infer from the nature of the change.
  - New functionality → `feat`
  - Bug → `fix`
  - Refactor without functional change → `refactor`
  - Docs/config change → `chore` or `docs`
  - Test added/changed only → `test`
  - Build/CI change → `ci` or `build`
  - If the ticket is a Jira Story and there are new features, default to `feat`.
- `scope`: from `config.conventions.commit_scope_by_repo[<repo.id>]` (keyed by repo id, not role).
- `description`: 50 chars max, in imperative mood, in the resolved language (see "Language").
- `body`: 1-3 short paragraphs explaining *why* the change was made, and how many per-task commits (`state.task_commits[<repo.id>]`) this closure commit groups. Draw from the ticket spec.
- Last paragraph: exactly two trailers, `Refs: <Jira URL>` (`https://<host>.atlassian.net/browse/<KEY>`) and `FAD-Ticket-Closure: <TICKET_KEY>`. The closure trailer is what `fad-commit` uses to detect an already-closed ticket; per-task commits never carry it.

**Example (generic — replace placeholders with real values from config):**

```
<type>(<config.conventions.commit_scope_by_repo[<repo.id>]>): <description of this repo's change> [<TICKET_KEY>]

<body: 1-3 paragraphs explaining the why, drawn from the ticket spec>

Refs: <full Jira URL of the ticket>
FAD-Ticket-Closure: <TICKET_KEY>
```

Save to `<run_folder>/commit-message-<repo.id>.txt` (one file per `repo.id` in `repos_modified`).

### Step 3 — Build the Checkpoint 3 summary

**Skill output** — an object stays in memory that the orchestrator will consume at Checkpoint 3:

```yaml
diff_path: "<run_folder>/diff.patch"
diff_stats:                          # keyed by repo.id, one entry per repo in repos_modified
  <repo.id>:
    files_changed: <int>
    insertions: <int>
    deletions: <int>
commit_messages:                     # keyed by repo.id
  <repo.id>: "<contents of the commit-message-<repo.id>.txt>"
preview_for_checkpoint: |
  === <config.repos[id=<id>].name> (<id>) ===
  <first 30 lines of diff --stat + first 50 lines of diff>
  <repeat block per repo.id in repos_modified>
```

The orchestrator will use `preview_for_checkpoint` as the content of the `AskUserQuestion` Checkpoint 3.

## Degenerate case: only one repo modified

If `repos_modified` has a single element, generate a single `commit-message-<repo.id>.txt`. The `diff.patch` contains only the section for that repo. The skill scales naturally to any N — including N=1.

## DO NOT

- DO NOT commit here (that is `fad-commit`'s job).
- DO NOT modify the commit message `.txt` files once the checkpoint is approved (they are reused verbatim by `fad-commit`).
- DO NOT include `docs/superpowers/plans/.controller-state.json` in the diff or in any commit; always exclude it with the pathspec `:(exclude)docs/superpowers/plans/.controller-state.json`.
- DO NOT include files from `.fad/`, `target/`, or `build/` in the diff (they should be in `.gitignore`, but verify).
- **DO NOT emit ceremonial closing phrases** such as *"Returning to orchestrator"*, *"Reporting to orchestrator"*, *"End of skill"*. Finish by leaving the written files (`diff.patch`, `commit-message-*.txt`) and the summary object available — the orchestrator will continue automatically with Checkpoint 3 in the same turn.
