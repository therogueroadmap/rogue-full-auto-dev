"""Contract tests: fad-writing-plans is FAD's own copy of rogue-workflow writing-plans 0.3.2."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fad-writing-plans" / "SKILL.md"


def _t():
    return SKILL.read_text(encoding="utf-8")


def test_origin_header_and_format_sections():
    t = _t()
    assert "<!-- Based on rogue-workflow writing-plans 0.3.2" in t
    for s in ["**Spec:**", "## Dependency Map", "## Global Constraints", "## Review Focus",
              "**Interfaces:**", "## Task Right-Sizing", "## What a Step Contains", "**5. Proportion:**",
              "**6. Dependency correctness:**"]:
        assert s in t, s
    assert "REQUIRED SUB-SKILL: Use fad-subagent-driven-development" in t


def test_no_commit_steps():
    t = _t()
    assert "Step 5: Commit" not in t and "git commit -m" not in t
    assert "Do not run `git add` or `git commit`" in t


def test_repo_prefix_and_tier_rules():
    t = _t()
    assert "exactly one repo" in t and "backend" in t and "frontend" in t
    assert "exits with code 2" in t and "Touches repo" in t
    for f in ["**Depends on:**", "**Level:**", "**Files:**", "- Create:", "- Modify:", "- Test:"]:
        assert f in t, f


def test_dependency_verification_always_runs_and_leaves_artifact():
    t = _t()
    assert 'Agent(subagent_type="rogue-workflow:reviewer", model="sonnet"' in t
    assert "GHOST" in t and "---DEPS---" in t
    assert "Dependency Verification is mandatory" in t
    assert "<deps_path>" in t and "plan-deps.md" in t and ".deps.md" in t
    assert "Fixes applied: <n>" in t
    assert "You are a dependency verifier for an implementation plan." not in t   # old prompt gone


def test_handoff_modes_unchanged():
    t = _t()
    assert "from_orchestrator=true" in t and "auto=true" in t
    assert "invoke `fad-subagent-driven-development` in its standalone mode" in t
    assert "Which approach?" in t                     # the no-flags mode still asks
    assert "rogue-workflow:writing-plans" not in t


def test_level_is_last_column():
    t = _t()
    assert "**Dependency Map column order is a contract.**" in t
    assert "Is `Level` the last column of the Dependency Map?" in t
    assert "| Task | Depends On | Touches repo | Level |" in t
    assert "| Task | Depends On | Level | Touches repo |" not in t
