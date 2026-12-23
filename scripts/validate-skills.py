#!/usr/bin/env python3
"""Validates SKILL.md frontmatter across a directory of skills.

Usage:
    python validate-skills.py <skills-root-directory>

For each immediate subdirectory containing a SKILL.md, validate:
  - File contains a YAML frontmatter block delimited by '---'.
  - Frontmatter parses as strict YAML.
  - 'name' field present and matches the parent directory name.
  - 'description' field present and non-empty.
  - 'model' field (optional) is one of: opus, sonnet, haiku.

Exits 0 if all SKILL.md files pass. Exits 1 if any fails (with details on stderr).
Exits 2 on usage error (path does not exist).
"""
import argparse
import sys
from pathlib import Path

import yaml

VALID_MODELS = {"opus", "sonnet", "haiku"}


def validate_one(skill_file: Path) -> list[str]:
    """Validate a single SKILL.md. Returns a list of error messages (empty = OK)."""
    errors: list[str] = []
    text = skill_file.read_text(encoding="utf-8")
    parts = text.split("---", 2)
    if len(parts) < 3 or not text.lstrip().startswith("---"):
        errors.append(f"missing YAML frontmatter (file must start with '---' delimiter)")
        return errors
    try:
        fm = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        errors.append(f"YAML frontmatter does not parse strictly: {exc}")
        return errors
    if not isinstance(fm, dict):
        errors.append("frontmatter is not a mapping")
        return errors
    parent_name = skill_file.parent.name
    declared = fm.get("name")
    if declared != parent_name:
        errors.append(f"name field '{declared}' does not match parent directory '{parent_name}'")
    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("description field is missing or empty")
    if "model" in fm and fm["model"] not in VALID_MODELS:
        errors.append(f"invalid model value '{fm['model']}' (must be one of {sorted(VALID_MODELS)})")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("skills_root", type=Path, help="Directory containing skill subdirectories")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # paths and messages; a Windows pipe is cp1252

    if not args.skills_root.exists() or not args.skills_root.is_dir():
        print(f"ERROR: {args.skills_root} does not exist or is not a directory", file=sys.stderr)
        return 2

    skill_files = sorted(args.skills_root.glob("*/SKILL.md"))
    if not skill_files:
        print(f"WARNING: no SKILL.md found under {args.skills_root}")
        return 0

    failed = 0
    for sk in skill_files:
        errors = validate_one(sk)
        if errors:
            failed += 1
            print(f"FAIL {sk.relative_to(args.skills_root)}:", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
        else:
            print(f"OK   {sk.relative_to(args.skills_root)}")

    if failed:
        print(f"\n{failed} of {len(skill_files)} SKILL.md files failed validation.", file=sys.stderr)
        return 1
    print(f"\nAll {len(skill_files)} SKILL.md files passed validation.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
