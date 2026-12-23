---
name: fad-certify
description: "Generates an end-to-end certification plan (manual QA + automated QA + GO/NO-GO criteria) at the close of development activities of a sprint or a single ticket in ticket mode. Dispatches one subagent per active repo to derive per-repo sections, assembles a markdown plan under .fad/, and never transitions Jira or merges. Use at sprint Phase 12, at ticket closure in ticket mode, or via /fad-certify."
argument-hint: "[--sprint ID | --ticket KEY] [--dry-run]"
model: opus
---

# fad-certify

Central skill that generates an end-to-end **certification plan** at the close of the **development activities** of a sprint, or of a single ticket when launched in **ticket mode**. The plan is the human's input for the GO/NO-GO merge decision. It gathers context, dispatches **one subagent per active repo in parallel**, assembles a single markdown document under `.fad/`, and writes it to disk. Read-only by contract.

## 1. Purpose & non-goals

**Purpose.** Produce the consolidated document a reviewer (typically the PO) follows to certify the work before merging: environment pre-conditions per app, smoke tests with a stop gate, one validation section per ticket with expected results, edge cases, optional SQL verification, a coverage matrix, an optional automated-QA reference section, GO/NO-GO criteria, and operational notes. FAD already holds the raw material (tickets in scope, active repos, acceptance criteria, build/verify commands, the diff, PR URLs); this skill derives the certification plan from it so the GO/NO-GO decision starts from a complete document instead of a blank page.

**When it runs.** At **development-close**, the pending-review state:
- **Ticket mode:** the ticket has reached **In Review** with its PR created (after `fad-commit` + `fad-create-pr`), and `sprint-context.yml` is **absent**.
- **Sprint mode:** all tickets are **In Review** and one **sprint PR per affected repo** has been created (`fad-sprint` Phase 12, after Phase 11).
- **Manual:** `/fad-certify --sprint <id>` or `--ticket <KEY>` — reads persisted artifacts only.

**Non-goals (hard contract).** This skill is **NOT** an administrative closure:
- NEVER transitions Jira (no move to Done/Finalizada, no status change).
- NEVER posts a Jira comment.
- NEVER merges a PR, pushes, or does `git checkout`.
- NEVER performs administrative closure of the ticket/sprint — it stays In Review.

Its only side effect is **writing one markdown file** (plus one JSONL log line). It is the *input* to the human review that precedes any merge/transition.

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the `language` of the ticket's `state.json` (ticket mode) or of `sprint-state.json` (sprint mode). Without one, take the first that is set: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

The plan's section identifiers and the `---CERT-REPORT---` delimiters and field names stay as written.

## 2. Inputs & mode resolution

### 2.1 Invocation contract

On a manual run, arguments are parsed from `$ARGUMENTS`:

- `--sprint ID` — certify a sprint (all its tickets In Review and the sprint PRs created).
- `--ticket KEY` — certify a single ticket (In Review with its PR).
- `--dry-run` — generate the plan all the same, as an inspection artifact; in no case does it affect Jira or git.

When another skill dispatches this one, it passes an invocation object:

```yaml
mode: "sprint" | "ticket"
id: "<sprint id>"  |  "<TICKET-KEY>"
dry_run: true | false
```

`dry_run` does **not** suppress generation — the plan is a read-only inspection artifact and is produced normally (see §6).

### 2.2 Per-mode context resolution

Resolve every field below from persisted artifacts. When invoked manually, the same persisted artifacts are read (no re-run of the development loop).

| Field | Sprint mode | Ticket mode |
|---|---|---|
| `mode` | `sprint` | `ticket` |
| `tickets_in_scope` | `sprint-state.json` levels, excluding `excluded`/`unmapped` (and excluding failed/blocked — only `merged_to_sprint` work is certifiable) | the single `<KEY>` |
| `active_repos` | union of `active_repos_per_ticket` across in-scope tickets, leaving out of each ticket its `pending_approval_repos[<KEY>]` (not merged) | `state.json.approved_repos` when present, else `state.json.active_repos` |
| per-ticket ACs | each `.fad/runs/<KEY>/spec.md` + `.fad/runs/<KEY>/ac-review.md` | `.fad/runs/<KEY>/spec.md` + `.fad/runs/<KEY>/ac-review.md` |
| per-repo diff | `git diff <base_branch>..sprint/<slug>` run **per repo** (the full content of the sprint PR — exactly what the reviewer certifies before merging) | `.fad/runs/<KEY>/diff.patch` per repo |
| PRs | per-repo sprint PR URLs (`sprint-state.json`) | `state.json.pr_urls` |
| config | `fad.config.yml` v2 (`repos[].build`, `.verify`, `.type`, `.role`, `.path`, `.remote_url`) | same |
| dep map | `sprint-state.json` dependency map (for operational notes) | n/a (single ticket) |

**Schema gate.** Run `python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" config-check --project-root <project_root>`. On `version_key_misnamed` print `message` verbatim and abort; on `schema_legacy` print the standard schema-legacy message (see fad-next-ticket «Configuration loading») and abort. On any other `ok: false`, print `message` verbatim and abort. The gate may add a missing `role:` line to `fad.config.yml` (the only write it can make); when its output carries `role_backfilled`, print one line: `⚙ role added to fad.config.yml for: <repo> (<role>), ...`. Apart from that line, the skill stays read-only.

### 2.3 Output path

- Sprint → `.fad/sprints/<id>/certification-plan.md`
- Ticket → `.fad/runs/<KEY>/certification-plan.md`

### 2.4 Zero active repos

If `active_repos` is empty (no certifiable code), emit a **minimal plan** noting *"No code changes to certify"* plus the in-scope tickets and their ACs, write it to the output path, log `event:"emitted"` with the reduced section list, and stop. Do not dispatch subagents.

## 3. Per-repo subagent fan-out

For each `repo_id` in `active_repos`, dispatch **ONE subagent in PARALLEL** (single message, multiple Agent calls, each `Agent(subagent_type="rogue-full-auto-dev:certify-analyst")`; if that agent type is unavailable, fall back to `subagent_type="general-purpose", model="sonnet"` — never dispatch without a `subagent_type`). Each subagent analyzes only its repo slice — never the whole sprint — to isolate context and parallelize.

**Work unit passed to each subagent:**

```yaml
repo_id: <id>
language: <resolved language>
type: <config.repos[id].type>
role: <config.repos[id].role>
tickets_touching_repo: [<KEY>, ...]          # in-scope tickets whose active_repos include this repo
acs:                                          # per ticket: ACs from spec.md + ac-review.md
  <KEY>: <acceptance criteria text>
repo_diff: <diff slice for this repo>         # per §2.2 (sprint branch diff or run diff.patch)
repo_claude_md: <contents of the repo's CLAUDE.md>
build_cmds: <config.repos[id].build.*>        # up command, install, runtime hints
verify_cmds: <config.repos[id].verify.*>
qa_plugin: <mapped plugin id from §5, or null if not installed>
```

**Subagent model selection** (built on the `certify-analyst` agent, whose default `model` is sonnet):
- Mechanical slice (small diff, descriptive ACs, no security/architectural derivation) → the agent as-is (sonnet).
- Security- or architecture-sensitive derivation (auth/guards in the diff, DB schema changes, cross-cutting concerns) → same `subagent_type` with a `model="opus"` override in the call.

**Subagent return contract.** Each subagent returns **only** the delimited block below — everything outside it is discarded. The orchestrator parses only these fields. The contract is verbatim:

```
---CERT-REPORT---
REPO_ID: <id>
ENVIRONMENT:
  branch: <branch name>
  runtime_reqs: <comma-separated, from CLAUDE.md / config>
  up_command: <from config.repos[].build>
  health_check: <command-or-URL → expected result>
SMOKE:
  - step: <action> | expected: <result> | ticket: <KEY|infra>
PER_TICKET:
  TICKET: <KEY>
    - step: <action> | expected: <result>
  COVERS: <KEY> (<one-line summary of what is covered>)
EDGE_CASES:
  - case: <negative/edge action> | expected: <result> | ticket: <KEY>
SQL_QUERIES: none | <SQL block, only if the repo diff touches migrations/entities/tables>
QA_SECTION: none | <rows: objective | command | expected | priority(P0-P3)>
---END---
```

Subagent rules embedded in its prompt:
- Derive `ENVIRONMENT` from `config.repos[].build` (up command), the repo `CLAUDE.md` (runtime requirements, ports, external services), and the branch name (sprint branch or `<branch_name>` from `state.json`).
- Derive `SMOKE` health checks from config/CLAUDE.md (e.g. health/actuator endpoint, app boots).
- Derive `PER_TICKET` from the ACs of each ticket touching the repo, cross-checked against the repo diff. Each ticket block ends with a `COVERS:` line.
- Derive `EDGE_CASES` from negative ACs and validation/guard code visible in the diff (auth checks, input validation, error paths).
- **Graph-assisted coverage (optional, capability-detected).** If `config.graph.enabled` is true, `config.graph.use_for.certify_coverage` is not `false`, and the repo has a fresh graph (`python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" status "<repo.path>" --head "$(git -C '<repo.path>' rev-parse HEAD)"` → `fresh:true`), widen coverage beyond the diff text: for each changed file, `python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" reverse-deps "<repo.path>" '<file>' --transitive` (the file name in single quotes: inside double quotes Bash expands `$`) reveals the modules that **depend on** the change but are not themselves in the diff. Add one `EDGE_CASES` row per such consumer that a regression could silently break — framed as `regression check: <consumer> still behaves after change in <changed-file>`. Fallback: with no fresh graph, derive EDGE_CASES from the diff alone exactly as above. Never invoke graphify — only the read-only helper.
- Emit `SQL_QUERIES` **only** when the diff touches migrations/entities/tables; queries scoped to the touched tables. Otherwise `none`.
- Emit `QA_SECTION` **only** when `qa_plugin` is non-null **and** that plugin's skills are present in the loaded-skills context (see §5). Otherwise `none`.
- Missing artifact (e.g. no `ac-review.md`): derive from whatever exists; if a field has no input, emit `none` for it — never error.

## 4. Document assembly

The orchestrator parses each `---CERT-REPORT---` block and assembles the final document from these **10 stable section identifiers** (verbatim, in this order):

`SCOPE, ENVIRONMENT, SMOKE, PER_TICKET, EDGE_CASES, SQL, COVERAGE_MATRIX, AUTOMATED_QA, GO_NO_GO, OPERATIONAL_NOTES`

| Section id | Conditionality | How it is built |
|---|---|---|
| `SCOPE` | always | Orchestrator. Title + objective + tickets-in-scope table from mode context. **Ticket mode:** 1 row referencing `state.json.pr_urls`. **Sprint mode:** N rows grouped by dependency level, referencing the per-repo sprint PRs. |
| `ENVIRONMENT` | always | Concatenate each subagent's `ENVIRONMENT` block (branch, runtime reqs, up command, health check), one sub-block per repo/app. |
| `SMOKE` | always | Concatenate each subagent's `SMOKE` rows. Ends with a **global STOP gate**: a one-line rule stating that if any smoke step fails, certification stops and the verdict is NO-GO. |
| `PER_TICKET` | always | Group subagent `PER_TICKET` blocks **by ticket**; when a ticket spans multiple repos, merge its steps across repos under one ticket heading. Each ends with its `COVERS:` line. |
| `EDGE_CASES` | always | Concatenate each subagent's `EDGE_CASES` rows. |
| `SQL` | **CONDITIONAL** | Concatenate non-`none` `SQL_QUERIES` blocks. **Omitted entirely** when every repo returned `none`. |
| `COVERAGE_MATRIX` | always | Orchestrator. Matrix mapping each in-scope ticket → the sections that cover it (derived from which `PER_TICKET`/`EDGE_CASES`/`SQL` blocks reference each `<KEY>`). |
| `AUTOMATED_QA` | **CONDITIONAL** | Concatenate non-`none` `QA_SECTION` blocks (one sub-section per repo with a mapped+installed plugin). **Omitted entirely** when every repo returned `none`. See §5. |
| `GO_NO_GO` | always | Orchestrator. Synthesized: **GO** = all ticket sections + smoke + verify criteria green. **NO-GO** = an enumerated list of `failure → consequence` pairs derived from the highest-severity ACs and the smoke STOP gate. |
| `OPERATIONAL_NOTES` | always | Orchestrator. Time estimate (heuristic from number of sections/steps), special requirements (external services flagged in CLAUDE.md), and — **sprint mode** — ticket dependencies from the dep map plus any failed/blocked tickets listed as *"not certified — see run logs"*. |

**Rendering rule.** The two CONDITIONAL sections (`SQL`, `AUTOMATED_QA`) are omitted from the document entirely when empty. Every other section always renders; a section with no input renders a one-line *"no data"* note but **counts as present** (its identifier still appears in the logged `sections` list).

## 5. type → qa-plugin mapping

The mapping below is the **only** type-aware logic in this skill. All other env/commands derive from config + CLAUDE.md.

| `repo.type` (prefix) | QA plugin | Commands referenced |
|---|---|---|
| `flutter`, `flutter-*` | qa-flutter | `/qa-unit`, `/qa-web-drive` |
| `angular`, `*-angular` | qa-angular | `/qa-angular-run`, `/qa-angular-drive` |
| any other | — | (omit AUTOMATED_QA for that repo) |

Rules:
- Map `repo.type` to a plugin by prefix. Pass the mapped plugin id (or `null`) into the subagent work unit as `qa_plugin`.
- Include a repo's `AUTOMATED_QA` sub-section **ONLY** if the mapped plugin's skills appear in the **loaded-skills context** at generation time. If the plugin is unmapped or not installed, omit that repo's sub-section.
- Within a sub-section, assign **P0-P3** by heuristic from diff size + ticket type: **P0** = the largest/most-critical or security-sensitive ticket; **P3** = mechanical change. Intermediate sizes/risks → P1/P2.
- **NEVER invoke** the qa-* skills. Only **reference** their commands in the document.

## 6. Behaviors

| Case | Handling |
|---|---|
| `dry_run: true` | The plan **is** generated (read-only inspection artifact, like `spec.md`/`plan.md`/`diff.patch`). No suppression. There are no Jira/git side effects in this skill anyway. |
| Generation failure (subagent error, unreadable artifacts) | **Non-blocking.** Log `event:"failed"` with a `reason` to `run.log`/`sprint.log` with the `log` command (§ 7) and **return without aborting** the close. Never touches Jira/git. |
| Ticket mode scope | The `SCOPE` table has **1 row**, referencing `state.json.pr_urls`. |
| Sprint mode scope | The `SCOPE` table groups tickets **by dependency level** and references the **per-repo sprint PRs** from `sprint-state.json`. |
| Ticket launched inside a sprint | This skill is simply **not called per-ticket** — `fad-next-ticket` gates that (skips per-ticket certification when `sprint-context.yml` is present). The sprint orchestrator certifies the whole sprint once. No duplication here. |
| Zero active repos | Emit the minimal plan per §2.4 (*"no code changes to certify"* + ACs). |
| Missing artifact | Derive from what exists (`spec.md`, diff); **omit empty sections** that are CONDITIONAL, and render the always-on sections with a one-line *"no data"* note. Never errors. |
| Diff touches no DB | `SQL` section omitted entirely. |
| Active repo whose qa plugin is not installed | That repo's `AUTOMATED_QA` sub-section omitted; manual sections still render. |
| Manual `/fad-certify` with `certification.enabled: false` | Runs anyway — the flag governs only auto-generation, not the explicit command. |

## 7. Output & logging

1. Write the assembled markdown to the output path (§2.3).
2. Append **one JSONL line** to the run log:
   - Ticket mode → `.fad/runs/<KEY>/run.log`
   - Sprint mode → `.fad/sprints/<id>/sprint.log`

On success:

```json
{"phase":"certification","event":"emitted","mode":"<mode>","path":"<path>","sections":[<rendered section ids>]}
```

On skip or failure:

```json
{"phase":"certification","event":"skipped","mode":"<mode>","reason":"<reason>"}
{"phase":"certification","event":"failed","mode":"<mode>","detail":"<error>"}
```

The `sections` array lists the identifiers that **rendered** (always-on sections plus any CONDITIONAL section that had content). Append with the `log` command, using the form that matches the mode:

```bash
# Ticket mode
python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" log --key <KEY> --event-json '{"phase":"certification","event":"emitted","mode":"ticket","path":"<path>","sections":[<rendered section ids>]}' --project-root "<project_root>"
# Sprint mode
python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" log --sprint-log "<project_root>/.fad/sprints/<id>/sprint.log" --event-json '{"phase":"certification","event":"emitted","mode":"sprint","path":"<path>","sections":[<rendered section ids>]}' --project-root "<project_root>"
```

The engine stamps the time: never write `ts` yourself. When a value may contain quotes, pass --event-json - and send the JSON through stdin. Use a Bash heredoc with a quoted delimiter (Windows PowerShell 5.1 pipes damage accents):

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/fad_tramo.py" log --key <KEY> --event-json - --project-root "<project_root>" <<'EOF'
{"phase":"certification","event":"failed","mode":"ticket","detail":"can't read \"spec.md\""}
EOF
```

## DO NOT

- DO NOT transition any Jira ticket (no status change, no move to Done/Finalizada).
- DO NOT post a Jira comment.
- DO NOT merge a PR.
- DO NOT push or `git checkout` / change branches.
- DO NOT perform administrative closure of the ticket/sprint.
- DO NOT invoke the qa-* skills (only reference their commands).
- DO NOT abort the close on generation failure (log and return).
- **DO NOT emit ceremonial closing phrases** like *"Certification plan complete, returning to orchestrator"*, *"Done, reporting"*, or *"End of skill"*. Finish by leaving the file written and the log line appended — the caller continues on its own.
