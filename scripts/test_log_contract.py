import re
from pathlib import Path

import pytest

PLUGIN = Path(__file__).parent.parent
SKILLS = PLUGIN / "skills"
LOGGERS = ["fad-next-ticket", "fad-sprint", "fad-certify", "fad-tramo",
           "fad-commit", "fad-create-pr"]


def text(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", LOGGERS)
def test_skill_logs_through_engine(name):
    assert 'fad_tramo.py" log --' in text(name)


def test_no_skill_appends_logs_by_hand():
    for f in sorted(SKILLS.glob("*/SKILL.md")):
        for line in f.read_text(encoding="utf-8").splitlines():
            assert not re.search(r">>\s*\S*(run\.log|sprint\.log)", line), (f, line)
            assert not line.startswith("echo '{\"ts\""), (f, line)


@pytest.mark.parametrize("name", LOGGERS)
def test_no_handwritten_ts_in_templates(name):
    assert '{"ts":' not in text(name)
    assert "never write `ts` yourself" in text(name)


def test_spec_template_has_date_only():
    t = text("fad-writing-specs")
    assert "**Generated:** <YYYY-MM-DD>" in t and "**Generated:** <ISO timestamp>" not in t
