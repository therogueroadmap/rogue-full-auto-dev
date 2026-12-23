"""Tests that subagent dispatches in FAD skills are typed and plugin agents exist."""
import re
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SKILLS = PLUGIN / "skills"
AGENTS = PLUGIN / "agents"
TYPED_SKILLS = {"fad-sprint", "fad-certify"}
MODELS = {"opus", "sonnet", "haiku"}
EXPECTED_MODEL = {"certify-analyst": "sonnet"}
NO_MODEL = {"ticket-runner"}


def iter_dispatch_lines() -> list[tuple[str, int, str]]:
    """Return (file, line number, text) for lines with `Agent(` or `Agent call`."""
    out = []
    for f in sorted(SKILLS.glob("*/SKILL.md")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "Agent(" in line or "Agent call" in line:
                out.append((str(f), n, line))
    return out


def test_sprint_and_certify_dispatches_are_typed():
    checked = 0
    for path, n, text in iter_dispatch_lines():
        if Path(path).parent.name in TYPED_SKILLS:
            checked += 1
            assert "subagent_type" in text, f"{path}:{n} untyped dispatch"
    assert checked >= 2


def test_plugin_agent_types_exist():
    # Only names used as subagent types (skills like fad-verify are not agents).
    used = set()
    for f in SKILLS.glob("*/SKILL.md"):
        used |= set(re.findall(r'subagent_type="rogue-full-auto-dev:([a-z0-9-]+)"', f.read_text(encoding="utf-8")))
    assert used, "no plugin agent types referenced"
    for name in used:
        assert (AGENTS / f"{name}.md").is_file(), f"missing agents/{name}.md"


def _frontmatter(path: Path) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.S)
    assert m, f"{path} has no frontmatter"
    data = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        data[k.strip()] = v.strip()
    return data


def test_plugin_agents_frontmatter():
    files = sorted(AGENTS.glob("*.md"))
    assert {f.stem for f in files} >= set(EXPECTED_MODEL) | NO_MODEL
    for f in files:
        fm = _frontmatter(f)
        assert fm.get("name") == f.stem
        assert fm.get("description")
        if f.stem in NO_MODEL:
            assert "model" not in fm
            continue
        assert fm.get("model") in MODELS
        if f.stem in EXPECTED_MODEL:
            assert fm["model"] == EXPECTED_MODEL[f.stem]


def test_ticket_runner_has_no_mcp_and_runs_one_tramo():
    f = AGENTS / "ticket-runner.md"
    fm = _frontmatter(f); body = f.read_text(encoding="utf-8")
    tools = {t.strip() for t in fm["tools"].split(",")}
    assert tools == {"Read", "Write", "Edit", "Bash", "Glob", "Grep", "Skill", "Agent", "TodoWrite"}
    assert "mcp__" not in body and "model" not in fm
    for s in ["fad-tramo", "fad_tramo.py\" finish", "exactly one tramo", "15 lines",
              "never push, merge, open a PR or touch Jira"]:
        assert s in body, s


BARE_PROFILE = re.compile(r"""subagent_type\s*[=:]\s*["'](implementer|reviewer|fix-agent)["']""")
SUBAGENT_VALUE = re.compile(r"""subagent_type\s*[=:]\s*["']([^"']+)["']""")
ALLOWED_TYPES = {
    "Explore",
    "rogue-workflow:implementer",
    "rogue-workflow:reviewer",
    "rogue-workflow:fix-agent",
}


def iter_skill_lines():
    for f in sorted(SKILLS.glob("*/SKILL.md")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            yield str(f), n, line


def test_every_dispatch_names_a_subagent_type():
    lines = iter_dispatch_lines()
    assert lines, "no dispatch lines found"
    for path, n, text in lines:
        assert "subagent_type" in text, f"{path}:{n} untyped dispatch: {text.strip()}"


def test_no_bare_profile_agents():
    for path, n, text in iter_skill_lines():
        assert not BARE_PROFILE.search(text), f"{path}:{n} bare profile agent: {text.strip()}"


def test_dispatch_types_are_allowed():
    seen = 0
    for path, n, text in iter_skill_lines():
        for value in SUBAGENT_VALUE.findall(text):
            seen += 1
            if value in ALLOWED_TYPES:
                continue
            if value.startswith("rogue-full-auto-dev:"):
                name = value.split(":", 1)[1]
                assert (AGENTS / f"{name}.md").is_file(), f"{path}:{n} unknown plugin agent {value}"
                continue
            if value == "general-purpose" and "model=" in text:
                continue
            raise AssertionError(f"{path}:{n} disallowed subagent_type {value!r}: {text.strip()}")
    assert seen, "no subagent_type values found"
