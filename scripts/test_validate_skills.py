import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "validate-skills.py"


def run(args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
    )


def _write_skill(tmp_path: Path, name: str, content: str) -> Path:
    skill_dir = tmp_path / name
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(content, encoding="utf-8")
    return tmp_path


def test_valid_skill_passes(tmp_path):
    """A skill with valid frontmatter (name matches dir, description non-empty) passes."""
    root = _write_skill(tmp_path, "my-skill", """---
name: my-skill
description: A valid skill for testing.
---

# my-skill body
""")
    result = run([str(root)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"
    assert "OK" in result.stdout


def test_non_ascii_name_survives_a_cp1252_pipe(tmp_path):
    root = _write_skill(tmp_path, "日本語", "---\nname: 日本語\ndescription: x\n---\n")
    r = subprocess.run([sys.executable, str(SCRIPT), str(root)], capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
    assert r.returncode == 0, r.stderr
    assert "日本語" in r.stdout.decode("utf-8")


def test_valid_skill_with_model_field_passes(tmp_path):
    """A skill with the optional model field set to a valid value passes."""
    root = _write_skill(tmp_path, "my-skill", """---
name: my-skill
description: A valid skill.
model: sonnet
---

# body
""")
    result = run([str(root)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_name_mismatch(tmp_path):
    """A skill whose frontmatter name does not match its directory fails."""
    root = _write_skill(tmp_path, "my-skill", """---
name: wrong-name
description: Mismatch.
---
""")
    result = run([str(root)])
    assert result.returncode != 0
    assert "name" in (result.stdout + result.stderr).lower()


def test_rejects_missing_frontmatter(tmp_path):
    """A SKILL.md without YAML frontmatter fails."""
    root = _write_skill(tmp_path, "my-skill", "# Just a heading, no frontmatter\n")
    result = run([str(root)])
    assert result.returncode != 0
    assert "frontmatter" in (result.stdout + result.stderr).lower()


def test_rejects_invalid_yaml_in_frontmatter(tmp_path):
    """Frontmatter that does not parse as strict YAML fails (e.g. unquoted colon in description)."""
    root = _write_skill(tmp_path, "my-skill", """---
name: my-skill
description: Has a colon: which breaks strict parse.
---
""")
    result = run([str(root)])
    assert result.returncode != 0


def test_rejects_invalid_model_value(tmp_path):
    """A model value outside {opus, sonnet, haiku} fails."""
    root = _write_skill(tmp_path, "my-skill", """---
name: my-skill
description: ok.
model: gpt-4
---
""")
    result = run([str(root)])
    assert result.returncode != 0
    assert "model" in (result.stdout + result.stderr).lower()


def test_rejects_empty_description(tmp_path):
    """An empty description fails."""
    root = _write_skill(tmp_path, "my-skill", """---
name: my-skill
description: ""
---
""")
    result = run([str(root)])
    assert result.returncode != 0
    assert "description" in (result.stdout + result.stderr).lower()


def test_validates_real_plugin_skills():
    """All 14 skills under skills/ pass the linter."""
    plugin_skills = Path(__file__).parent.parent / "skills"
    result = run([str(plugin_skills)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"
