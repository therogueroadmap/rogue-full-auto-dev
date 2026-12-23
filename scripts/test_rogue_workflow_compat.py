"""Contract: FAD stays aligned with the installed rogue-workflow (the newest one).

The plans written by fad-writing-plans are executed by rogue-workflow's
subagent-driven-development. This test reads the installed copy of rogue-workflow
and fails loudly when it is older than the minimum FAD declares, or when the SDD
stops reading a plan section that fad-writing-plans emits.

Location: env ROGUE_WORKFLOW_DIR, else the highest version under
~/.claude/plugins/cache/therogueroadmap/rogue-workflow/. Skipped when absent (CI).
"""
import json
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MIN_VERSION = "0.3.2"

# Every place FAD states the minimum or the alignment version.
DECLARATIONS = {
    ROOT / "skills" / "fad-next-ticket" / "SKILL.md": f"minimum version `{MIN_VERSION}`",
    ROOT / "skills" / "fad-subagent-driven-development" / "SKILL.md": f"minimum version `{MIN_VERSION}`",
    ROOT / "README.md": f"(min {MIN_VERSION})",
    ROOT / "skills" / "fad-writing-plans" / "SKILL.md": f"Based on rogue-workflow writing-plans {MIN_VERSION}",
    ROOT / "skills" / "fad-tramo" / "SKILL.md": f"aligned with rogue-workflow writing-plans {MIN_VERSION}",
}


def _ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


def _installed():
    env = os.environ.get("ROGUE_WORKFLOW_DIR")
    if env:
        return Path(env)
    base = Path.home() / ".claude" / "plugins" / "cache" / "therogueroadmap" / "rogue-workflow"
    dirs = [d for d in base.glob("*") if d.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", d.name)] if base.exists() else []
    return max(dirs, key=lambda d: _ver(d.name)) if dirs else None


RW = _installed()
needs_rw = pytest.mark.skipif(RW is None or not RW.exists(), reason="rogue-workflow not installed")


def test_declarations_share_one_minimum():
    for path, needle in DECLARATIONS.items():
        assert needle in path.read_text(encoding="utf-8"), f"{path.name}: {needle}"


@needs_rw
def test_installed_is_at_least_minimum_and_fad_is_aligned_to_it():
    manifest = json.loads((RW / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    installed = manifest["version"]
    assert _ver(installed) >= _ver(MIN_VERSION), f"rogue-workflow {installed} < {MIN_VERSION}"
    # FAD must be re-aligned (and this constant raised) when a newer rogue-workflow ships.
    assert _ver(installed) == _ver(MIN_VERSION), (
        f"rogue-workflow {installed} is newer than the version FAD is aligned to ({MIN_VERSION}): "
        "review its changes and raise MIN_VERSION and the declarations")


@needs_rw
def test_sdd_still_consumes_the_sections_fad_writes():
    sdd = (RW / "skills" / "subagent-driven-development" / "SKILL.md").read_text(encoding="utf-8")
    preflight = (RW / "skills" / "subagent-driven-development" / "references" / "preflight.md").read_text(encoding="utf-8")
    plans = (ROOT / "skills" / "fad-writing-plans" / "SKILL.md").read_text(encoding="utf-8")
    # what the SDD reads from a plan, and what fad-writing-plans must keep emitting
    for sdd_term, plan_term in [("Dependency Map", "## Dependency Map"),
                                ("Global Constraints", "## Global Constraints"),
                                ("names a Spec", "**Spec:**")]:
        assert sdd_term in sdd, f"SDD no longer mentions {sdd_term!r}"
        assert plan_term in plans, f"fad-writing-plans no longer emits {plan_term!r}"
    assert "Global Constraints" in preflight
    # what fad-subagent-driven-development relies on for recovery and the driver contract
    assert "controller-state.json" in sdd and "sdd-workspace" in sdd
    assert (RW / "docs" / "driver-contract.md").exists()
    for agent in ["implementer", "reviewer", "fix-agent"]:
        assert (RW / "agents" / f"{agent}.md").exists(), agent
