#!/usr/bin/env python3
"""Validates a YAML file against a JSON Schema.

Usage:
    python validate-config.py --schema <path-to-schema.json> --input <path-to-config.yml>

Exits 0 on success, non-zero on validation failure (with diagnostic on stderr).
"""
import argparse
import json
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--schema", required=True, type=Path)
    parser.add_argument("--input",  required=True, type=Path)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # paths and messages; a Windows pipe is cp1252

    try:
        schema = json.loads(args.schema.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: cannot read schema {args.schema}: {exc}", file=sys.stderr)
        return 2

    try:
        data = yaml.safe_load(args.input.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: cannot parse YAML {args.input}: {exc}", file=sys.stderr)
        return 2

    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if not errors:
        print(f"OK: {args.input} validates against {args.schema.name}")
        return 0

    print(f"FAIL: {args.input} has {len(errors)} validation error(s):", file=sys.stderr)
    for err in errors:
        path = "/".join(str(p) for p in err.absolute_path) or "(root)"
        print(f"  - at {path}: {err.message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
