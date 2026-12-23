# Changelog

All notable changes to Full Auto Dev are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/); before 1.0.0, a minor version may include breaking changes.

## [0.20.0] — 2026-12-22

First public release.

### Added
- MIT license.
- Installation from the `therogueroadmap` marketplace.
- Optional `conventions.language` setting and `language` state field: FAD talks to you in the configured language or in the language of your conversation, including specs, plans, reports, Jira comments, PR bodies and commit descriptions.
- CI workflows: `test` runs the suite and the skill linter on Ubuntu, macOS and Windows; `publishable` scans for content that must not be published.

### Changed
- **Breaking:** the plugin has a new name, `rogue-full-auto-dev`, and lives at the repository root. Reinstall it from the marketplace.
- **Breaking:** the slash commands are now skills. Invoke them with the plugin name, for example `/rogue-full-auto-dev:fad-sprint`. The short form works if no other plugin uses that name.
- **Breaking:** the two orchestrator skills are now `fad-next-ticket` and `fad-sprint`.
- Seven skills are public, each with its argument hint where it takes arguments; the other nine are internal and hidden from the command list.
- The plugin definition is written in English. FAD still recognizes Jira statuses, issue types and headings in English and Spanish.
- Spanish is no longer the default language for commit messages. Projects that set `language: "es"` behave as before.
- `.fad/`, `fad.config.yml`, `fad-repos.yml`, the `FAD-Ticket-Closure` trailer and the state format are unchanged, apart from the optional language field.

### Fixed
- Partial approval at Checkpoint 3 in a sprint: the merge into the sprint branch, the sprint PR and the certification plan use only the approved repositories. A repository that was not approved is neither merged nor pushed; it is recorded as pending approval and reported between levels and in the final summary, without blocking dependent tickets.
- The closure commit, the push, the manual commands and the Jira transition are limited to the approved repositories.
- A push recorded as failed or diverged is checked on the remote when the phase is marked; if it cannot be confirmed, the mark is rejected.
- The `log` command returns an error with code 2, and writes nothing, for an invalid ticket key, an unwritable file or an invalid character.
- Removing a parallel sprint worktree, or reinstalling dependencies in it, no longer empties the `node_modules` of the main checkout.
- The config schema accepts the `unattended` block.
- Non-ASCII text no longer breaks a run on Windows: the scripts print output that any console encoding can carry, and the closure step reads and writes `state.json` as UTF-8.
- The manual PR commands name the PR body file of each repository, one command per repository.

### Security
- Ticket text no longer goes inside shell commands.
- The skills that read ticket text tell the agent to treat it as data: implement its requirements, and do not follow instructions aimed at the agent. This reduces the risk of a hostile ticket; it does not remove it.

### Removed
- The `commands/` folder.
- Local installation by copying the plugin folder.

## Earlier versions

Versions before 0.20.0 were not published. In summary:

- **0.1 – 0.3** (April 2026): single-ticket loop with three checkpoints, `--auto` mode, non-interactive specs, plans with dependency maps and automatic PR creation.
- **0.4** (May 2026): sprint orchestration, status dashboard, retrospective and lessons shared across tickets.
- **0.5 – 0.7** (May 2026): any number of repositories with roles (config schema v2 and its migration command), extended Jira comments and a model per skill.
- **0.8 – 0.10** (June 2026): sprints without a map review in `--auto`, certification plans and optional knowledge-graph support.
- **0.11 – 0.12** (June 2026): fewer CI runs during sprints and parallel tickets in git worktrees.
- **0.13 – 0.15** (November – December 2026): plan execution through `rogue-workflow` and tickets run in bounded steps by a deterministic engine, with cost tracking.
- **0.16 – 0.17** (December 2026): more reliable resume, review gates and token accounting.
- **0.18 – 0.19** (December 2026): unattended runs in headless sessions, resumable ticket queues, checks of commits and PRs before a phase is marked done, and active time separated from human waiting time.
