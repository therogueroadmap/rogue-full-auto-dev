import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import fad_tramo  # noqa: E402

PLUGIN = Path(__file__).parent.parent
SUB_RE = re.compile(r'fad_tramo\.py"\s+([a-z-]+)([^\n`]*)')  # only the command form
SCANNED = [
    PLUGIN / "skills" / "fad-next-ticket" / "SKILL.md",
    PLUGIN / "skills" / "fad-sprint" / "SKILL.md",
    PLUGIN / "skills" / "fad-tramo" / "SKILL.md",
    PLUGIN / "skills" / "fad-certify" / "SKILL.md",
    PLUGIN / "agents" / "ticket-runner.md",
    PLUGIN / "skills" / "fad-commit" / "SKILL.md",
    PLUGIN / "skills" / "fad-create-pr" / "SKILL.md",
]


def _subparsers():
    parser = fad_tramo.build_parser()
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return action.choices


def test_every_cli_mention_exists():
    subs = _subparsers()
    seen = 0
    for f in SCANNED:
        text = f.read_text(encoding="utf-8")
        for sub, flags in SUB_RE.findall(text):
            seen += 1
            assert sub in subs, (f, sub)
            options = {o for a in subs[sub]._actions for o in a.option_strings}
            for flag in re.findall(r"--[a-z-]+", flags):
                assert flag in options, (f, sub, flag)
    assert seen > 0


def test_adapter_modes_match():
    tramo_skill = (PLUGIN / "skills" / "fad-tramo" / "SKILL.md").read_text(encoding="utf-8")
    adapter = (PLUGIN / "skills" / "fad-subagent-driven-development" / "SKILL.md").read_text(encoding="utf-8")
    assert "mode=level" in tramo_skill and "mode=level" in adapter
    assert "mode=review" in tramo_skill and "mode=review" in adapter


def test_no_estimated_telemetry_left():
    for f in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
        t = f.read_text(encoding="utf-8")
        assert "phase_tokens" not in t and "done_dry_run" not in t, f
