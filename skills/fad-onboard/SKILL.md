---
name: fad-onboard
description: "Manifest-driven onboarding of a FAD multi-repo project. Reads a user-authored `fad-repos.yml`, validates each repo, autodetects type when omitted, applies the corresponding analysis block per repo, suggests a CLAUDE.md template for repos that lack one (it creates no such file), and emits `fad.config.yml` v2 at the project root. Invokes engineering:testing-strategy once per repo for test diagnostics. Stack-agnostic by design — contains specific blocks per repo type, extensible. Use when the user invokes `/fad-onboard`, or when the orchestrator detects that `fad.config.yml` is missing."
argument-hint: "[--force]"
model: opus
---

# fad-onboard

Project onboarding skill, executed **once per project** (idempotent, but not repeated per ticket). It consumes the user-authored declarative manifest `<project_root>/fad-repos.yml` and produces:

- `<project_root>/fad.config.yml` (schema v2) with the project configuration.
- In the final report, a suggested `CLAUDE.md` template for each repo that has none, for the user to create by hand. fad-onboard creates no `CLAUDE.md`; an existing one is only read as context.
- (Optionally updates `~/.claude/fad.defaults.yml` if new global things are discovered.)

## Language

Write everything meant for people in the resolved language: chat, questions, warnings, reports, the prose of specs and plans, Jira comments, PR bodies and commit descriptions. Keep machine-read text as written: keys, statuses, log events, trailers, Conventional Commits types, headings the engine parses, and driver markers. Message templates in this skill are written in English: present them in the resolved language.

The resolved language is the first that is set of: `conventions.language` of the project's `fad.config.yml`, then `conventions.language` of `~/.claude/fad.defaults.yml`, then the language of the conversation with the user, then English. A value that is absent, null, empty or only spaces is not set: go on to the next source.

`fad.config.yml` may not exist yet: skip that source then. YAML keys and values stay as written.

## Initial announcement

*"Activating fad-onboard. I will read fad-repos.yml, validate each repo, emit fad.config.yml v2 and suggest a CLAUDE.md template for repos without one."*

## Inputs

- `<project_root>/fad-repos.yml` — declarative manifest, user-authored. **The only input file.**
- Arguments parsed from `$ARGUMENTS`: `--force` — overwrite `fad.config.yml` if it already exists (default: preserve it; see Idempotency).

There is **no `--repo PATH` arg, no `--type` arg, and no autodetection of the manifest itself**. The manifest is the contract: if it is absent or invalid, the skill aborts and tells the user how to author it.

Never write, edit or regenerate any CLAUDE.md file. <!-- fad-rule: no-claude-md -->

Validation of the manifest is performed against `${CLAUDE_PLUGIN_ROOT}/schemas/fad-repos.yml.schema.json`.

**Handling multiple candidates:** If during Step 3 type autodetection produces multiple matches for a single repo (e.g. a folder where both `nextjs` and `react-vite-ts` detectors fire because the detector priority cannot disambiguate cleanly for that case), **do not choose automatically and do not break ties alphabetically**. Use `AskUserQuestion` to present the options to the user in this format:

> *"I detected multiple candidate types for the repo `<repo.id>` at `<repo.path>`. Which one is correct?"*
> Options: one per detected type (e.g. `nextjs`, `react-vite-ts`), plus a `Cancel` option.

Use the user's response to continue. If the user chooses one, proceed with that one. If they cancel, abort with a clear message. **Never use alphabetical criteria to break ties between types**: detector order is not a reliable signal when more than one detector fires for the same repo.

## Prerequisites

- `<project_root>/fad-repos.yml` exists. To start a new project, copy `${CLAUDE_PLUGIN_ROOT}/templates/fad-repos.yml.example` and edit it before invoking.
- Every repo declared in the manifest has `.git` initialized and an initial commit.

## Procedure

### Step 1 — Locate and validate the manifest

Locate `<project_root>/fad-repos.yml`. If absent, abort with an actionable templated message that includes the content of `${CLAUDE_PLUGIN_ROOT}/templates/fad-repos.yml.example` as a starter, e.g.:

> *"No `fad-repos.yml` found at `<project_root>`. Create one with the structure below and re-run `/rogue-full-auto-dev:fad-onboard`."*
> ```yaml
> schema_version: 1
>
> project:
>   name: "<project name>"
>   root: "<absolute path to project root>"
>
> repos:
>   - id: api
>     path: "<absolute path to backend repo>"
>     type: spring-boot          # optional — autodetected if omitted
>     role: backend
>     base_branch: develop
>
>   - id: web-app
>     path: "<absolute path to frontend repo>"
>     type: react-vite-ts
>     role: frontend
>     base_branch: develop
> ```

If present, parse it as YAML and validate against `${CLAUDE_PLUGIN_ROOT}/schemas/fad-repos.yml.schema.json`. On any schema violation (missing required field, id pattern mismatch, role outside enum, type outside enum, etc.), abort listing **every** offending entry — not just the first one — so the user can fix them all in one pass.

### Step 2 — Per repo: validate path + `.git/` presence

For each `repos[i]` in the manifest:

- Resolve `path` (absolute, or relative to `project.root`).
- Ensure the resolved path exists on disk and is readable.
- Ensure the path contains a `.git/` directory (rejecting submodules disguised as `.git` files is acceptable for MVP).

Collect **all** failures across all repos and abort once at the end with a single message listing every offender (`<repo.id> at <path>: <reason>`). Do not abort on the first failure; the user must see the complete picture.

### Step 3 — Per repo: autodetect type if absent

For each `repos[i]` whose `type` field is missing in the manifest, apply the detectors in order until one matches:

| Type (`repos[i].type`) | Detector | Examples |
|---|---|---|
| `spring-boot` | `pom.xml` or `build.gradle` at root, `org.springframework.boot:*` packages in deps | Java/Kotlin Spring backend |
| `nextjs` | `package.json` with `next` in deps | Next.js app (App Router or Pages Router) |
| `react-vite-ts` | `package.json` with `react` + `vite` in deps, `tsconfig.json` present, without `next` | SPA Frontend React + TS |
| `react-vite-js` | same as `react-vite-ts` but without tsconfig | SPA Frontend React JS |
| `angular` | `angular.json` at root (generated by Angular CLI) | Angular app (any version) |
| `flutter` | `pubspec.yaml` with `flutter:` section | Flutter app (mobile/web) |
| `node-express` | `package.json` with `express` in deps, without `react` | Node backend |
| `<other>` | extensible — see "Adding a new type" section | n/a |

**Important:** detectors are applied in the listed order. `nextjs` comes before `react-vite-ts` because a Next.js project also has `react` in deps; without this priority, the detector would incorrectly classify it as Vite.

If **multiple detectors match** for the same repo (an edge case where the priority ordering is not sufficient to disambiguate, e.g. a repo with both `next.config.js` and an isolated `vite.config.ts` for a side tool), use `AskUserQuestion` per the "Handling multiple candidates" section above. **Do NOT pick alphabetically.**

If **no detector matches** for a repo, abort with an actionable message: *"I don't recognize the type of the repo `<repo.id>` at `<path>`. Supported types: spring-boot, nextjs, react-vite-ts, react-vite-js, angular, flutter, node-express. If your stack is not on the list, declare the `type` explicitly in fad-repos.yml or extend the fad-onboard SKILL (see 'Adding a new type')."*

### Step 4 — Per repo: apply analysis block

For each `repos[i]`, load the block corresponding to its (manifest-declared or autodetected) type from the "Analysis blocks by type" section below. Each block defines what files to read, what heuristics to apply, and what commands to generate for `repos[i].build.*` and `repos[i].verify.include` in the eventual `fad.config.yml` v2.

The output of this step, per repo, is a partial dict:

```yaml
build:
  <command_key>: "<command_value>"
  ...
verify:
  include: ["<name>", ...]
```

These will be embedded under `fad.config.yml`'s `repos[i].build` and `repos[i].verify` in Step 7.

### Step 5 — Per repo: invoke `engineering:testing-strategy`

For each `repos[i]`, invoke `engineering:testing-strategy` with the prompt:

> *"Analyze the test strategy of the repo at `<repo.path>`. Identify: test pyramid (unit/integration/e2e), frameworks used, mocking patterns, approximate coverage, known flaky tests (look for skip, ignore, @Disabled, @Ignore), and areas with low coverage. Output: structured summary in 8-12 lines that can be condensed into a 'Test strategy' section of the repo's CLAUDE.md. NOT interactive: do not ask me questions, infer what you can and mark anything uncertain."*

Capture the output for use in Step 6.

### Step 6 — Per repo: suggested CLAUDE.md template (report only)

For each `repos[i]`: if `<repo.path>/CLAUDE.md` exists, read it only as extra context for Steps 3–5 and do nothing else with it. If it does not exist, compose the following template **in memory** and keep it for the final report (end of Step 7). Never create the file.

```markdown
# CLAUDE.md — <repo.id>

> Exploitable summary for AI agents. Suggested by fad-onboard on <date>; create it by hand.
> Keep it current manually when the repo changes significantly.

## Stack
- Language: <Java 21 | TypeScript | Dart | ...>
- Framework: <Spring Boot 3.x | React 18 + Vite | Angular 17 | Flutter 3.x | ...>
- Build: <Maven | Vite + npm | Angular CLI | Flutter | ...>

## Structure
<description of main folders and what lives in each one>

## Architectural pattern
<traditional layers | hexagonal | DDD | feature-based, component-based, etc.>

## Conventions
- Naming: <camelCase, kebab-case depending on context>
- Imports: <grouping, order, alias `@/` for src/>
- Formatter: <google-java-format | prettier | dart format>
- Linter: <active rules: eslint:recommended, @typescript-eslint/recommended, etc.>

## Commands
- Build: <command>
- Test: <command>
- Test affected: <command with classes/paths placeholder>
- Lint: <command>
- Format: <command>
- Typecheck: <tsc --noEmit on TS frontends, not applicable otherwise>

## Test strategy
<condensed output from engineering:testing-strategy, 8-12 lines>

## Dependencies (from graph)
<ONLY include this section if this repo is graph-enabled (Step 6.5). Populate from
  `python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" god-nodes "<repo.path>" --code-only --limit 12`:
  list the most depended-upon symbols (the de-facto public surface) as
  "- <label> (<N> dependents) — <source_file>". Omit the whole section if the repo has no graph.>

## Areas of attention
- <legacy code, flaky tests, gotchas, deprecated patterns the agent should avoid>

## What the agent must NOT do in this repo
- <e.g. touch security configuration without an extra checkpoint>
- <e.g. add heavy dependencies without justification>
```

Fill each section with the data extracted from Steps 3–5. **Never leave "TODO" or "(fill in)"**: if you don't have information, write the best inference and mark it with `[INFERENCE]`.

The template has no "Cross-repo contract" section: the sibling repos, their roles and their types already live in `fad-repos.yml`.

### Step 6.5 — Graph bootstrap (optional, opt-in)

The FAD plugin stays self-contained, so a code knowledge graph (graphify) is **never** built automatically — it is offered, never forced. Run this step only if the `graphify` skill is available in the loaded-skills context **or** at least one repo already has `<repo.path>/graphify-out/graph.json`. If neither holds, skip silently (no `graph` block, no Dependencies section — identical to today).

1. **Detect.** For each `repos[i]`, check `python "${CLAUDE_PLUGIN_ROOT}/scripts/graph_query.py" status "<repo.path>"` → `exists`. Note which repos already have a graph and which do not.
2. **Offer (AskUserQuestion).** Ask how to proceed:
   - **Enable graph integration for all repos** — build a graph for repos that lack one (`/graphify <repo.path>` per repo) and register all of them.
   - **Register existing graphs only** — do not build anything; enable integration only for repos that already have `graph.json`.
   - **Skip** — no graph integration (choose this if unsure).
   Building can be expensive on large repos and consumes LLM tokens during semantic extraction — that is why it is opt-in, never a default.
3. **Git hook (freshness).** For each graph-enabled repo, check for graphify's commit hook (it rebuilds the graph on each commit, which is what keeps FAD's queries fresh — see `graph.staleness` in `fad.config.yml`). If absent, offer to install it. If the user declines, set the project's `graph.staleness.policy` to `update` so FAD refreshes the graph itself at the cost of an explicit `--update`; otherwise leave it `warn`.
4. **Record.** Remember the set of graph-enabled repos and the chosen `staleness.policy` — Step 7 uses this to emit the `graph` block, and Step 6's template adds a "Dependencies (from graph)" section for those repos.

### Step 7 — Generate `fad.config.yml` v2 at project root

Compose `<project_root>/fad.config.yml` from the manifest plus the per-repo analysis results from Steps 4–5. Structure (matching `${CLAUDE_PLUGIN_ROOT}/schemas/fad.config.yml.schema.json`):

```yaml
schema_version: 2

project:
  name: <from manifest.project.name>
  root: <from manifest.project.root>

repos:
  # one entry per manifest.repos[i], in the same order:
  - id:             <manifest.repos[i].id>
    name:           <derived from path basename or analysis>
    path:           <manifest.repos[i].path, resolved absolute>
    type:           <manifest or autodetected>
    role:           <manifest.repos[i].role>
    build_tool:     <from block, e.g. "maven" | "gradle"> (omit if not applicable)
    package_manager:<from block, e.g. "npm" | "yarn" | "pnpm"> (omit if not applicable)
    base_branch:    <manifest.repos[i].base_branch, default "develop" if branch exists else "main">
    build:
      <commands emitted by the analysis block for this repo>
    verify:
      include: [<names emitted by the analysis block>]

verify:
  exclude_in_mvp: <long or MVP-inapplicable commands; typically native builds, full e2e>
  retry: 2
  scope: affected

git:
  branch_prefix: "fad/"
  require_clean_tree: true
  protected_branches: <read from remote via `gh api repos/.../branches` if available; else default [main, develop]>

jira:
  project_key:      <from folder name or README hint; empty if not found>
  cloud_id:         <auto-discover via mcp__Atlassian__getAccessibleAtlassianResources; null if 0 or >1>
  next_ticket_jql:  <template: project = <KEY> AND statusCategory = "To Do" AND assignee = currentUser() ORDER BY priority DESC, rank ASC>
  component_to_repo: {}   # empty — user fills in manually if Jira Component fallback is desired
  in_progress_transition_id: null
  in_review_transition_id:   null

conventions:
  commit_message_format:    "conventional"
  commit_includes_jira_key: true
  commit_scope_by_repo:
    # one key per repo.id, defaulting the scope to the id itself unless the user overrides:
    <repo.id>: <repo.id>
    ...
  skip_pre_commit_hooks: false

# ONLY emit this block if the user opted into graph integration in Step 6.5.
# Omit it entirely otherwise — absent ⇒ disabled.
graph:
  enabled: true
  provider: graphify
  staleness:
    policy: <warn | update — from the Step 6.5 git-hook decision>
    max_commits_behind: 0
  use_for:
    spec_context: true
    plan_dependency_verify: true
    verify_affected: true
    sprint_dep_map: true
    cross_repo_impact: true
    certify_coverage: true

# Per-tramo model/effort and retry limits (optional). Always emit commented out:
# without this section these defaults apply. Uncomment only to override.
# tramos:
#   spec: { model: opus, effort: medium }
#   plan: { model: opus, effort: medium }
#   level: { model: sonnet, effort: medium }
#   repo-review: { model: opus, effort: medium }
#   closure: { model: sonnet, effort: medium }
#   retries_no_progress: 1
#   retries_failed: 1
#   # parent_context_limit: <absolute; overrides fraction x window>
```

**Before writing**, validate the composed document against `${CLAUDE_PLUGIN_ROOT}/schemas/fad.config.yml.schema.json`. Abort on validation failure with the specific schema error; do not write a partial or invalid config.

After writing, end with a summary:

```
Onboarding complete.
- fad.config.yml v2 at <project_root>/fad.config.yml
- Repos without CLAUDE.md: <N> (fad-onboard did not create them)
    - <repo.id>: suggested template below, create <repo.path>/CLAUDE.md by hand
    - ...

Fields pending manual completion:
- jira.project_key            (no hint found in the repos)
- jira.component_to_repo      (empty — populate if you want the Jira Component fallback for ticket→repo mapping)

Suggested CLAUDE.md for <repo.id> (copy it into <repo.path>/CLAUDE.md if you want it):
<the Step 6 template, filled in>

Next step: run /rogue-full-auto-dev:fad-next-ticket to process the first ticket.
```

If all auto-filled fields succeed, still flag `jira.component_to_repo` as pending (it is always empty after onboarding by design).

## Idempotency

If `<project_root>/fad.config.yml` already exists **and** declares `schema_version: 2`, use `AskUserQuestion` with these three options (with `--force`, do not ask: take "Redo everything"):

- **Redo everything** — re-run Steps 4–7 (including the optional graph bootstrap, Step 6.5), replacing `fad.config.yml` only; no `CLAUDE.md` is touched, and the report shows the suggested templates again for repos without one. If a `graph` block already exists, preserve the user's prior opt-in and `staleness.policy` instead of re-asking, unless a repo lost or gained a graph.
- **Only refresh the suggested CLAUDE.md templates** — re-run Steps 5–6.5 only (re-derives the "Dependencies (from graph)" section for graph-enabled repos) and show the templates in the report, keep `fad.config.yml` intact; no `CLAUDE.md` is created.
- **Cancel** — abort with no changes.

If the existing `fad.config.yml` declares `schema_version: 1` (or omits `schema_version`), do **not** offer regeneration from here. Abort with the standard v1 detection message directing the user to `/rogue-full-auto-dev:fad-migrate-config` first.

## DO NOT

- DO NOT modify repo code (only generate the config).
- DO NOT create or modify any `CLAUDE.md`, not even when a repo lacks one: the report only suggests a template.
- DO NOT commit automatically: the user decides when and where to version `fad.config.yml`.
- DO NOT touch `.git/`.
- **DO NOT mutate `fad-repos.yml`.** It is user-authored. Read it, validate it, but never write to it. If the manifest needs changes, instruct the user to edit it manually and re-run `/rogue-full-auto-dev:fad-onboard`.
- **DO NOT emit ceremonial closing phrases** like *"Onboarding complete. Returning to orchestrator"*, *"fad-onboard complete, reporting"*, *"End of skill"*. End with the Step 7 summary (pending fields if any) and nothing more — `fad-onboard` is typically invoked standalone, not as a sub-skill of the flow, so after your Write the control stays with the user or the orchestrator as appropriate.

---

## Analysis blocks by type

Each block defines **what to read from the repo and what to generate in the config**. Apply only the block that matches the type detected in Step 1.

### Block: `spring-boot`

**Files to read:**
- `pom.xml` (or `build.gradle` for Gradle): `groupId`, `artifactId`, `version`, `packaging`, Java version (`<properties><java.version>` or `<maven.compiler.source>`), list of dependencies with their `artifactId`.
- `src/main/resources/application*.yml|.properties`: key properties (port, active profiles, datasource).
- Package structure in `src/main/java/<groupId-as-path>/...`: identify main packages.
- (Optional, if Maven/Gradle installed and fast) `mvn dependency:tree` or `gradle dependencies` for full tree.

**Identify:**
- Build tool (Maven or Gradle).
- Predominant architectural pattern. Heuristics: presence of `controller/`, `service/`, `repository/`, `domain/`, `application/`, `infrastructure/`, `adapter/`.
- Test framework: JUnit Jupiter (default Spring Boot 3.x), Mockito, Testcontainers, Spring Boot Test.

**Commands to generate in `repos[i].build.*`:**
- `test_cmd`: `mvn -B test` (or `gradle test`)
- `test_affected_cmd`: `mvn -B test -Dtest='{classes}'` (Maven) — with `{classes}` placeholder that the verifier resolves
- `verify_cmd`: `mvn -B verify`
- `compile_cmd`: `mvn -B compile`

**Names in `repos[i].verify.include`:** `["maven-test", "maven-verify"]` (or `["gradle-test", "gradle-build"]` for Gradle).

### Block: `nextjs`

**Files to read:**
- `package.json`: `name`, `description`, `version`, `scripts`, `dependencies`, `devDependencies`. Identify:
  - Versions of `next` and `react`. Next 13.4+ implies App Router available; Next 15+ Turbopack available.
  - If there is `next.config.js|ts|mjs`. Read export mode (`output: 'export'` for static site), images, redirects, rewrites.
  - External state management (zustand, redux, jotai, recoil). If not, assume local state + Server Components.
  - Test framework (Vitest, Jest, Playwright for e2e).
  - Linter/formatter (ESLint with `eslint-config-next`, Prettier presence).
  - Husky + lint-staged config.
- `tsconfig.json`: `strict`, `paths` (alias `@/*`).
- Structure of `src/app/` (App Router) vs `src/pages/` (Pages Router) vs both. Note which one is used.
- Structure of `src/{components, stores, data, lib, styles}` or other feature-based organization.
- `.eslintrc*` or `eslint.config.js`: active rules (typically extends `next/core-web-vitals`).
- `.nvmrc` or `engines.node` in package.json: required Node version.

**Identify:**
- Routing paradigm: App Router (recommended), Pages Router (legacy), or both (migration in progress).
- Deploy mode: server (`next start`), static export (`next export`/`output: 'export'`), or edge.
- Test structure: `src/**/*.test.ts(x)`, `__tests__/`, or `tests/`.
- If there is an active `middleware.ts` and what it does.
- If there is `app/api/` (route handlers) for internal endpoints.

**Commands to generate in `repos[i].build.*`:**
- `install_cmd`: `npm ci` (or the equivalent of the package manager detected in the `packageManager` field)
- `lint_cmd`: `npm run lint` (next lint internally)
- `format_check_cmd`: `npm run format:check`
- `typecheck_cmd`: `npm run typecheck` (custom script: `tsc --noEmit`; if it doesn't exist in package.json, note it as a recommendation to add)
- `test_cmd`: `npm test --if-present`
- `test_affected_cmd`: `npm test -- --findRelatedTests {paths}` (assumes Jest/Vitest; if using another runner, adjust)
- `build_cmd`: `npm run build` (next build → `.next/`)
- `dev_cmd`: `npm run dev`
- `start_cmd`: `npm start` (serves the production build)

**Names in `repos[i].verify.include`:** `["npm-lint", "npm-format-check", "npm-typecheck", "npm-build"]`. `npm-test` is added when the repo has written tests.

**Additional notes for the suggested CLAUDE.md template:**
- Document whether components are Server Components by default (App Router does this automatically) and when to use `'use client'`.
- Document data loading convention: `fetch` in Server Components vs hooks like `useSWR`/`@tanstack/react-query` in Client Components.
- If there is `middleware.ts`: document its scope (matchers).

### Block: `react-vite-ts` (and `react-vite-js` analogous without typecheck)

**Files to read:**
- `package.json`: `name`, `description`, `version`, `scripts`, `dependencies`, `devDependencies`. Identify state management (zustand, redux, jotai, recoil), router (react-router-dom v6+), test framework (Vitest, Jest, Testing Library), linter/formatter (ESLint config, Prettier), Husky + lint-staged.
- `vite.config.ts`: Vite configuration, path aliases, active plugins.
- `tsconfig.json`: compiler options, especially `strict`. If not enabled, **note it as an improvement recommendation** in the suggested template.
- `.eslintrc*` or `eslint.config.js`: active rules.
- Structure of `src/`: identify organization (by feature, by layer, by domain).
- `.nvmrc`: required Node version.

**Identify:**
- Test structure: `src/**/*.test.ts(x)`, `test/`, or `__tests__/`. Note the convention.
- If there is `.husky/pre-commit` with active `lint-staged`.

**Commands to generate in `repos[i].build.*`:**
- `install_cmd`: `npm ci` (or `yarn install --frozen-lockfile`, `pnpm install --frozen-lockfile` based on `packageManager` in package.json)
- `lint_cmd`: `npm run lint`
- `format_check_cmd`: `npm run format:check`
- `typecheck_cmd`: `npm run typecheck` (only if TS)
- `test_cmd`: `npm test --if-present`
- `test_affected_cmd`: `npm test -- --findRelatedTests {paths}` (Jest/Vitest)
- `build_cmd`: `npm run build`
- `dev_cmd`: `npm run dev`

**Names in `repos[i].verify.include`:** `["npm-lint", "npm-format-check", "npm-typecheck", "npm-build"]` (omit `npm-typecheck` if JS without tsconfig). `npm-test` is added when the repo has written tests.

### Block: `angular`

**Files to read:**
- `angular.json`: confirm schema version (`$schema` field), identify `projects`, the `sourceRoot` folder, build `outputPath`, and `budgets` options. Detect if it uses SSR (`server` build target present).
- `package.json`: `name`, `description`, `version`, `scripts`, `dependencies`, `devDependencies`. Identify:
  - Exact version of `@angular/core` → framework major version.
  - UI library: `@angular/material` (Azure Blue theme or custom), `@ng-bootstrap/ng-bootstrap`, `primeng`, `taiga-ui`, etc.
  - State management: `@ngrx/store`, `@ngxs/store`, `@rx-angular/state`, or just services + signals.
  - Router: `@angular/router` (always present), confirm version.
  - Test framework: detect in this priority order:
    1. **Vitest** — `vitest` in devDeps, or `@analogjs/vite-plugin-angular`, or `test` script in package.json that invokes `vitest`. Modern runner, commands via `ng test` (Angular CLI delegates to Vitest if configured).
    2. **Jest** — `jest` or `@jest/core` in devDeps, `test` script invokes `jest`.
    3. **Karma** — `karma` in devDeps (legacy, default pre-Angular 16). Commands via `ng test` with Karma flags.
    4. **No tests** — absence of any of the above.
  - Linter: `@angular-eslint/eslint-plugin` with `eslint.config.js` (v18+) or `.eslintrc.json` (pre-v18).
  - Formatter: `prettier` present and configured.
  - Husky + lint-staged config.
  - `@angular/cli` version in devDeps.
- `tsconfig.json` and `tsconfig.app.json`: `strict`, `paths` (alias `@/*`), `target`, `module`.
- Structure of `src/app/`: organization by feature (`src/app/<feature>/{components,services,models}/`) vs by layer (`src/app/{core,shared,features}/`). Identify standalone components (Angular 15+) vs NgModule modules.
- `src/app/app.config.ts` or `app.module.ts`: detect if it uses standalone bootstrap (`bootstrapApplication`) or modules (`bootstrapModule`).
- `.eslintrc*` or `eslint.config.js`: active rules (typically `@angular-eslint/recommended`).
- `src/styles.scss` (or `.css`): global imports, Angular Material custom theming.
- `.nvmrc` or `engines.node` in package.json.

**Identify:**
- Bootstrap mode: standalone (Angular 14+, recommended) or NgModules (legacy).
- If it uses Angular Signals (Angular 16+) for reactive state.
- Routing: configuration type (`provideRouter` in `app.config.ts` vs `RouterModule` in `AppModule`). Active lazy loading per feature.
- SSR enabled (`@angular/ssr` present).
- Test structure: `*.spec.ts` alongside the component (default Angular CLI) or separate directory.

**Commands to generate in `repos[i].build.*`:**
- `install_cmd`: `npm ci`
- `lint_cmd`: `npm run lint` (internally `ng lint`)
- `format_check_cmd`: `npm run format:check` (if it exists; if not, note it as a recommendation to add it in package.json)
- `typecheck_cmd`: `npm run typecheck` (custom script: `tsc --noEmit -p tsconfig.app.json`; if it doesn't exist in package.json, note it as a recommendation)
- `test_cmd`: based on detected runner:
  - **Vitest**: `ng test --watch=false`
  - **Jest**: `npm test -- --watchAll=false`
  - **Karma**: `ng test --no-watch --no-progress --browsers ChromeHeadless`
- `test_affected_cmd`: based on detected runner:
  - **Vitest**: `ng test --include={paths} --watch=false`
  - **Jest**: `jest --findRelatedTests {paths}`
  - **Karma**: `ng test --include={paths} --no-watch --browsers ChromeHeadless`
- `build_cmd`: `npm run build` (internally `ng build --configuration production`)
- `dev_cmd`: `npm run start` or `ng serve`

**Names in `repos[i].verify.include`:** `["npm-lint", "npm-format-check", "npm-typecheck", "npm-build"]`. `npm-test` is added when the repo has written tests with reasonable coverage (>0 spec files).

**Additional notes for the suggested CLAUDE.md template:**
- Document whether it uses standalone components (Angular 14+) or NgModules, and the convention that prevails in the project.
- Document whether it uses Signals (`signal()`, `computed()`, `effect()`) or RxJS/Observables as the main reactive pattern.
- If there is Angular Material: document the active theme (theme file, `mat-core` included), custom design tokens and their location.
- Document dependency injection convention: `inject()` function (recommended in Angular 14+) vs constructor injection (legacy). Point out which one the project uses.
- If there are lazy routes: document the `loadChildren` / `loadComponent` pattern used.

### Block: `flutter`

**Files to read:**
- `pubspec.yaml`: `name`, `description`, `environment.flutter`, `environment.sdk`, `dependencies`, `dev_dependencies`. Identify state management (`flutter_riverpod`, `bloc`, `provider`), router (`go_router`, `auto_route`), test framework (`flutter_test`, `mocktail`, `mockito`).
- `lib/main.dart`: entry point.
- Structure of `lib/`: organization by feature/layer/domain.
- `analysis_options.yaml`: active linter rules.
- Enabled platforms: presence of `android/`, `web/`, `ios/`, `linux/`, `macos/`, `windows/`.

**Commands to generate in `repos[i].build.*`:**
- `analyze_cmd`: `flutter analyze`
- `test_cmd`: `flutter test`
- `test_affected_cmd`: `flutter test {paths}`
- `build_web_cmd`: `flutter build web --release`
- `build_apk_cmd`: `flutter build apk --debug`

**Names in `repos[i].verify.include`:** `["flutter-analyze", "flutter-test", "flutter-build-web"]` (exclude `flutter-build-apk` by default, too slow for the cycle).

### Adding a new type

To support an additional stack (e.g. `vue-vite-ts`, `nestjs`, `django`, `rust-actix`, etc.):

1. Add the detector in the Step 3 table.
2. Add a new block in this section with: files to read, identification, commands to generate, names for `repos[i].verify.include`.
3. If the type needs new placeholders in affected commands (something different from `{classes}` or `{paths}`), document the resolution convention so that `fad-verify` understands it.
4. Add the new type string to the `type` enum in the plugin repo's schema files (`schemas/fad-repos.yml.schema.json` and `schemas/fad.config.yml.schema.json`) so the manifest and generated config validate. (This is a maintenance edit to the plugin source — not a runtime path, so it does **not** use `${CLAUDE_PLUGIN_ROOT}`.)

It is not necessary to touch the rest of the SKILL or the other SKILLs of the plugin — the `<prefix>-<action>` → `<action>_cmd` model used by `fad-verify` is generic.
