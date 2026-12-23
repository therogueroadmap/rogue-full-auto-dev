"""No skill, agent, template or script may write, edit or regenerate CLAUDE.md (PO decision)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERBS = re.compile(
    r"\b(write|writes|update|updates|regenerate|edit|append|generate|generates|overwrite|overwrites"
    r"|escribir|actualizar|regenerar|genera|sobrescribe)\b",
    re.I,
)
SKILL_AND_SCRIPT_FILES = sorted(
    list((ROOT / "skills").rglob("*.md"))
    + list((ROOT / "agents").glob("*.md"))
    + [p for p in (ROOT / "templates").glob("*") if p.is_file()]
    + [p for p in (ROOT / "scripts").glob("*.py") if not p.name.startswith("test_")]
)


def test_no_skill_or_script_writes_claude_md():
    offenders = [
        f"{p}:{n}"
        for p in SKILL_AND_SCRIPT_FILES
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if "CLAUDE.md" in line and VERBS.search(line) and "fad-rule: no-claude-md" not in line
    ]
    assert offenders == []
