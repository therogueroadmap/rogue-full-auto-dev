# Contributing to Full Auto Dev

## Layout

| Path | Contents |
|---|---|
| `.claude-plugin/plugin.json` | Plugin manifest and version |
| `skills/<name>/SKILL.md` | Public and internal skills |
| `agents/` | Subagent definitions |
| `scripts/` | Python engine and helpers, with their tests (`test_*.py`) |
| `schemas/` | JSON schemas of `fad-repos.yml` and `fad.config.yml` |
| `templates/` | Example configuration and state files |
| `profiles/` | Permission profiles of unattended sessions |
| `tests/` | Fixtures and scenario documents |

## Tests

You need Python 3.12+ and git. From the root of your clone:

```
python -m pip install -r scripts/requirements.txt
python -m pytest scripts -q -n auto
python scripts/validate-skills.py skills
```

The `test` workflow runs these commands on Ubuntu, macOS and Windows.

Many tests check the text of the skills and documents, so run the whole suite after editing them.

`scripts/test_rogue_workflow_compat.py` also compares the `rogue-workflow` installed on your machine with the version FAD is aligned to. If a newer one fails the test, review its changes and raise `MIN_VERSION` and the declarations it lists.

## Publishable content

The `publishable` workflow rejects machine paths, personal email addresses and secrets. The scanner is shared and lives in [therogueroadmap/.github](https://github.com/therogueroadmap/.github). To run it locally, clone that repository next to yours and run:

```
python ../.github/scripts/check_publishable.py .
```

It exits with 0 when clean, 1 with findings and 2 on a usage error. A false positive can be accepted in a `.publishable-allow` file, one `<regex>  # <justification>` per line.

In examples use neutral values: tickets `PROJ-123`, repositories `api`, `web` and `mobile`, project `Example Project`, and paths such as `/path/to/project`.

## Language

Write everything in this repository in English: skills, agents, scripts, schemas, templates, tests, workflows and documents.

The only exception is Spanish that FAD has to recognize as data: Jira status and issue type names, ticket headings and test cases with non-ASCII text. Keep those lists as they are.

Text that FAD shows to a user is written in English in the skills, with the instruction to present it in the user's language. Do not translate what programs read: keys, statuses, log events, markers, trailers, Conventional Commits types and the headings the engine looks for.

## Compatibility

`.fad/`, `fad.config.yml`, `fad-repos.yml`, the `FAD-Ticket-Closure` trailer and the state format are used by existing projects. A breaking change to a schema needs a new `schema_version` and a migration path, and must update the schema, the templates, the skills that read it and the README.

## Version and changelog

- The version is in `.claude-plugin/plugin.json` and follows `MAJOR.MINOR.PATCH`.
- PATCH for fixes, MINOR for new capabilities. Before 1.0.0, breaking changes also go in a MINOR version.
- The README line `**Version:** X.Y.Z` and a `## [X.Y.Z]` heading in [CHANGELOG.md](CHANGELOG.md) must match it; the tests check this.
- Describe user-visible changes under `Added`, `Changed`, `Fixed` or `Removed`.

## Commits and pull requests

Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat`, `fix`, `chore`, `docs`, `refactor`, `ci`), and `!` for breaking changes. Open pull requests against `main`; both workflows must pass.
