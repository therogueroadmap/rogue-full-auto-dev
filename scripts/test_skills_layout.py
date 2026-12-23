import json
import re
from pathlib import Path

import yaml

import fad_unattended

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = {"fad-next-ticket", "fad-sprint", "fad-certify", "fad-status", "fad-onboard",
          "fad-retrospective", "fad-migrate-config"}
INTERNAL = {"fad-commit", "fad-create-pr", "fad-prepare-diff", "fad-pull-ticket",
            "fad-subagent-driven-development", "fad-tramo", "fad-verify",
            "fad-writing-plans", "fad-writing-specs"}


def text(name):
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def fm(name):
    return yaml.safe_load(text(name).split("---", 2)[1])


def test_only_skills_no_commands():
    assert not (ROOT / "commands").exists()
    assert {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")} == PUBLIC | INTERNAL


def test_public_and_internal_flags():
    for n in PUBLIC:
        assert fm(n).get("user-invocable", True) is True, n
        assert "disable-model-invocation" not in fm(n), n
    for n in PUBLIC - {"fad-migrate-config"}:  # takes no arguments
        assert fm(n)["argument-hint"], n
        assert "$ARGUMENTS" in text(n), n
    for n in INTERNAL:
        assert fm(n)["user-invocable"] is False, n
        assert "$ARGUMENTS" not in text(n), n


def test_no_positional_placeholder_in_skills():
    for n in PUBLIC | INTERNAL:
        assert not re.search(r"\$\d", text(n)), n


def test_next_ticket_uses_rogue_workflow_review():
    t = text("fad-next-ticket")
    assert "rogue-workflow" in t
    assert "engineering:code-review" not in t


def test_slash_uses_the_manifest_name():
    name = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"]
    assert fad_unattended.PLUGIN_NAME == name
    assert fad_unattended.slash("fad-sprint") == f"/{name}:fad-sprint"


def test_scripts_never_emit_a_short_command():
    for f in (ROOT / "scripts").glob("*.py"):
        if not f.name.startswith("test_"):
            assert not re.search(r"""["']/fad-""", f.read_text(encoding="utf-8")), f.name
