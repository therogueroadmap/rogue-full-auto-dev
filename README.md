# Full Auto Dev (FAD)

A Claude Code plugin that takes Jira tickets, and whole sprints, from spec to pull request across multiple repositories, with human checkpoints or without pauses.

**Version:** 0.20.0 · **License:** MIT · Changes: [CHANGELOG.md](CHANGELOG.md)

## What it does

For one ticket, FAD reads it from Jira, writes a technical spec and a plan with a dependency map, creates a branch in each affected repository, implements the plan with subagents, runs the build and test commands of each repository, commits, pushes, reviews the diff against the acceptance criteria, moves the ticket to In Review and comments on it. With `--auto` it also opens the pull requests.

For a sprint, it builds a dependency map of the tickets (Jira links plus model inference), creates a sprint branch in each repository, works through the tickets level by level, merges each successful one into the sprint branch and, at the end, opens one sprint pull request per affected repository.

It also:

- resumes interrupted runs with `--resume`;
- hands long runs over to headless sessions (see [unattended runs](#supervised---auto-and-unattended-modes));
- writes a certification plan (manual and automated QA steps, GO/NO-GO criteria) when a ticket or sprint reaches review;
- records lessons from past runs, shows a status dashboard and produces a retrospective report.

## What it does not do

- It does not merge pull requests. A person reviews and merges them.
- It does not close tickets. In Review is the last status it sets.
- It does not create or edit `CLAUDE.md` files. Onboarding only suggests a template for repositories without one.
- It does not set up repositories or CI. Each repository must already be a git repository with at least one commit.
- It does not treat several apps inside one git repository as separate repositories.
- It works with Jira only, and each repository has a role of `backend` or `frontend`.

## Requirements

| Requirement | Notes |
|---|---|
| Claude Code | With plugin support. |
| `rogue-workflow@therogueroadmap` (min 0.3.2) | Executes the plans. Declared as a plugin dependency. |
| `multisession-dev-plugin@therogueroadmap` 0.3.0+ and PowerShell 7 (`pwsh`) | Declared as a plugin dependency. Used for unattended runs; without them the run stays in your session. |
| `engineering@knowledge-work-plugins` | Required: `engineering:testing-strategy` is used by onboarding and checked before every ticket. |
| Atlassian MCP server named `Atlassian` | FAD calls its tools as `mcp__Atlassian__*`. A connector registered under another name is not used. |
| Python 3.12+ with `PyYAML` and `jsonschema` | Runs the plugin scripts. It must be available as `python` on the PATH. |
| git | With a remote you can push to. |
| GitHub CLI (`gh`), authenticated | Needed to open pull requests. |

The build tools of your repositories (Maven, npm, Flutter and so on) must be installed too.

## Install

```
/plugin marketplace add therogueroadmap/marketplace
/plugin install rogue-full-auto-dev@therogueroadmap
```

If you do not have the `engineering` plugin yet:

```
/plugin marketplace add anthropics/knowledge-work-plugins
/plugin install engineering@knowledge-work-plugins
```

For the Python packages:

```
python -m pip install PyYAML jsonschema
```

## Quick start

1. Pick a project root: the folder that will hold the FAD configuration and state for your repositories.
2. Create `fad-repos.yml` there (full example in [templates/fad-repos.yml.example](templates/fad-repos.yml.example)):

   ```yaml
   schema_version: 1
   project:
     name: "Example Project"
     root: "/path/to/project"
   repos:
     - id: api
       path: "/path/to/project/api"
       type: spring-boot        # optional, autodetected
       role: backend
       base_branch: develop
     - id: web
       path: "/path/to/project/web"
       type: angular
       role: frontend
       base_branch: develop
   ```

3. Open Claude Code in that folder and run `/rogue-full-auto-dev:fad-onboard`. It validates the repositories and writes `fad.config.yml`.
4. Review `fad.config.yml`: check `jira.project_key` (guessed, may be empty or wrong) and `jira.next_ticket_jql` (generated from a template: it decides which ticket FAD takes). `jira.component_to_repo` is optional and onboarding leaves it empty: fill it in only if FAD must use the Jira Component to decide which repository a ticket belongs to. `fad-sprint` does need it for tickets that have no earlier plan: without the mapping it skips them as unmapped.
5. Try a ticket without changing code or Jira: `/rogue-full-auto-dev:fad-next-ticket --dry-run --ticket PROJ-123`. It stops after the plan.
6. Run it for real: `/rogue-full-auto-dev:fad-next-ticket --ticket PROJ-123`.

Supported repository types: `spring-boot`, `nextjs`, `react-vite-ts`, `react-vite-js`, `angular`, `flutter`, `node-express`.

## Commands

| Command | Arguments | What it does |
|---|---|---|
| `/rogue-full-auto-dev:fad-next-ticket` | `[--ticket KEY] [--resume] [--count N] [--dry-run] [--auto]` | Processes the next ticket from your JQL, a given ticket, or N tickets in series. |
| `/rogue-full-auto-dev:fad-sprint` | `[--sprint ID] [--base BRANCH] [--max-parallel N] [--auto] [--dry-run] [--resume] [--token-budget N]` | Processes a sprint level by level. |
| `/rogue-full-auto-dev:fad-certify` | `[--sprint ID \| --ticket KEY] [--dry-run]` | Writes a certification plan. Never merges or changes Jira statuses. |
| `/rogue-full-auto-dev:fad-status` | `[--sprint ID] [--last N] [--verbose] [--lessons] [--export PATH]` | Dashboard of runs, sprints and lessons. Does not touch Jira or git. |
| `/rogue-full-auto-dev:fad-onboard` | `[--force]` | Generates `fad.config.yml` from `fad-repos.yml`. |
| `/rogue-full-auto-dev:fad-retrospective` | `[--sprint ID] [--last N] [--since YYYY-MM-DD] [--min-evidence N] [--severity LEVEL] [--export PATH] [--compare-previous]` | Report of recurring problems with proposed improvements. Proposes only. |
| `/rogue-full-auto-dev:fad-migrate-config` | none | Converts a schema v1 `fad.config.yml` to v2 and keeps a backup. |

The short form, such as `/fad-sprint`, also works if no other plugin uses that name.

Without `--base`, `fad-sprint` cuts the sprint branch from each repository's own `base_branch`. Without `--sprint`, it takes the active sprint. `--max-parallel` (default 3) sets how many tickets of the same level run at once, each in its own git worktree.

## Supervised, `--auto` and unattended modes

### Supervised (default)

A ticket stops at three checkpoints:

| Checkpoint | You review | Your options |
|---|---|---|
| 1 | The spec | Approve, adjust, reject |
| 2 | The plan and its dependency map | Approve, adjust, reject |
| 3 | The commits, before the push | Approve, edit the closing commit message, approve only some repositories, reject |

A supervised ticket ends with a pushed branch and the ticket in In Review; you open the pull request.

A sprint adds two gates: you approve the dependency map before any branch is created, and you decide whether to continue after each level.

**In a parallel sprint (`--max-parallel` 2 or more, which includes the default) the three ticket checkpoints are skipped.** Your control points are the two sprint gates and the sprint pull request. Use `--max-parallel 1` to keep the ticket checkpoints. A level with only one ticket to run still stops at the three checkpoints.

### `--auto`

Checkpoints and sprint gates are approved automatically. Read [Safety model](#safety-model) before using it. Before the first ticket, FAD probes Bash, `git status`/branch reads, `git push --dry-run` and `gh auth status`:

- Bash or git reads blocked: it stops.
- `git push` blocked by permissions: it commits locally, still moves the ticket to In Review, and gives you the commands to push and open the PR.
- `gh` missing or not authenticated: it pushes, but creates no PR.

FAD needs to run `git` and `gh` commands, the build and test commands of your repositories and the plugin's `python` scripts. Allow them in your Claude Code permission settings, or approve them when asked.

### Unattended runs

With `multisession-dev-plugin` 0.3.0+ and `pwsh`, long work moves to a chain of headless Claude Code sessions:

- a ticket with more than 2 dependency levels, after checkpoints 1 and 2;
- `fad-sprint --auto` and `fad-next-ticket --count N --auto`, near the start.

`--dry-run` never goes unattended. Your session shows the driver's process id and status file, then ends. Without `--auto`, the unattended run stops before checkpoint 3 and notifies you; resume with `/rogue-full-auto-dev:fad-next-ticket --ticket PROJ-123 --resume`.

The headless sessions use the permission profiles in [profiles/](profiles/), which allow Bash, PowerShell, file edits and web access without asking, minus a deny list. Review them first:

- The deny list prevents common mistakes. It does not stop an equivalent form of the same command.
- An unattended session can read the files and credentials your user can read, and has network access.
- Ticket text (description, acceptance criteria, comments) enters these sessions, so someone who can write tickets could try to steer the agent. Use `--auto` and unattended runs only in projects where you trust the people who write tickets.

To turn the hand-off off, set in `fad.config.yml`:

```yaml
unattended:
  enabled: false
  level_threshold: 2     # hand off with more than this many levels
  jira_mcp: Atlassian    # the only MCP server the profiles allow
```

## Configuration

| File | Where | Purpose |
|---|---|---|
| `fad-repos.yml` | Project root | Your list of repositories. Written by you. |
| `fad.config.yml` | Project root | Generated by onboarding: commands, git, Jira and conventions. Review it and fill in what is pending. Running onboarding again with `--force` replaces it, including manual edits (an existing `graph` choice is normally kept). |
| `fad.defaults.yml` | `~/.claude/` | Optional user-wide defaults. FAD caches the Jira transition ids it discovers here. |
| `.fad/` | Project root | Run and sprint state, specs, plans, logs, lessons and reports. |

[templates/fad.config.yml.example](templates/fad.config.yml.example) documents the options. Common ones:

| Key | Effect |
|---|---|
| `repos[].base_branch` | Branch that ticket work starts from. If omitted in `fad-repos.yml`, onboarding uses `develop` if it exists, otherwise `main`. |
| `repos[].build`, `repos[].verify` | Commands run to verify each repository. |
| `verify.exclude_in_mvp` | Verification steps to skip. Check it: the example skips `npm-test`. |
| `git.ci_economy` | On by default. In sprints, ticket branches are not pushed and get no PR, and each sprint branch is pushed once, at the end. |
| `jira.extended_comments` | Extra run-summary comment on tickets. On by default. |
| `certification.enabled` | Automatic certification plan. On by default. |
| `conventions.language` | Language FAD uses with you. See [Language](#language). |
| `tramos` | Model, effort and retry limits for each step of a ticket. |
| `graph` | Optional use of a graphify knowledge graph. Off by default. |

Ticket branches are named `<type>/<KEY>` (for example `feat/PROJ-123` or `fix/PROJ-123`), with the type taken from the issue type and labels.

## Language

The plugin itself (skills, scripts, templates) is written in English. What it says to you follows your language: chat, checkpoints, questions, warnings, specs, plans, reports, Jira comments, PR bodies and commit descriptions.

The language is chosen in this order:

1. `conventions.language` in `fad.config.yml`, if set. Use it to fix one language for a team.
2. Otherwise, `conventions.language` in `~/.claude/fad.defaults.yml`, your user-wide file.
3. Otherwise, the language of your conversation. Unattended runs have no conversation, so they skip this step.
4. Otherwise, English.

A run stores the chosen language in its state, passes it on to subagents and unattended sessions, and keeps it on resume.

Items that programs read are not translated: keys, statuses, log events, trailers, Conventional Commits types and the headings FAD looks for.

## Jira support and limits

Status, issue type and heading names are recognized in English and Spanish. With other languages or custom names FAD may not find the target status, or may not recognize a closed ticket.

You can fix the two transitions FAD makes:

```yaml
jira:
  in_progress_transition_id: "31"   # your workflow's ids
  in_review_transition_id: "41"
```

These ids set which transitions are used. They do not extend the list of statuses FAD treats as closed.

Acceptance criteria are picked up from a heading such as "Acceptance Criteria", "Definition of Done" or "Criterios de aceptación".

## Safety model

### What `--auto` does without asking

- Edits code and runs the build and test commands configured for your repositories.
- Discards a pending `--count` queue when you start a new one.
- Creates branches, commits and pushes to your remote.
- Opens pull requests with `gh`.
- Moves tickets to In Progress and then to In Review.
- Comments on tickets: acceptance-criteria review, closure, PR links and, when relevant, a run summary.
- In a sprint: approves the dependency map, merges ticket branches into the sprint branch, pushes it and opens the sprint PR. If a failed ticket blocks others, it comments on it; if `jira.failure_label` is set, it adds that label.

With `git.ci_economy` on, a sprint moves tickets to In Review before their commits reach the remote: they are pushed with the sprint branch at the end.

Supervised mode asks first at the checkpoints and opens no per-ticket PR. It still moves the ticket to In Progress before checkpoint 1. In a parallel sprint, tickets run without their checkpoints, as described above.

### What it never does

- Merge the sprint pull request, or run `gh pr merge` on any pull request.
- Close a ticket or move it to Done or another final status.
- Work directly on `main` or `master` for a ticket.
- Create or edit `CLAUDE.md`.

These are rules the agent follows, not a sandbox. The unattended profiles also deny commands such as force push, `git reset --hard` and branch deletion, by pattern matching. In the full unattended profile, not merging and not closing tickets depends on the agent following these rules. Run unattended work under an account or on a machine with limited permissions, and keep branch protection on your shared branches.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "Schema legacy detected" | Run `/rogue-full-auto-dev:fad-migrate-config`. |
| It aborts because a repository is dirty | Commit or stash the changes in the repository it names. |
| A run was interrupted | Run the same command with `--resume`. A ticket with an active run also resumes by itself. |
| `--resume` is refused while a driver is running | Wait for the unattended driver, or check the folder it names. |
| "Unattended mode unavailable" | Check `pwsh` and `multisession-dev-plugin`. The run continues in your session. |
| The push works but the ticket does not reach In Review | Set `jira.in_review_transition_id`. See the status limits above. |
| Verification keeps failing | At the prompt, choose to force, rethink with guidance, or abort. With `--auto` there is no prompt: the ticket is marked blocked. |
| No PR was created | PRs are opened in `--auto` mode and at sprint close. Check `gh auth status`; in `--auto` runs FAD writes the PR body to the run folder so you can create it (not after a supervised ticket). |

Run state and logs are in `.fad/runs/<KEY>/` and `.fad/sprints/<id>/`.

## Tested platforms

| System | What was tested |
|---|---|
| Windows 11 | Daily use on real projects, and the test suite. |
| Linux (Ubuntu) | The test suite only. No real ticket has been run there. |
| macOS | Not tested yet. |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
