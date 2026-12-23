"""Contract tests: fad-subagent-driven-development is a thin adapter over rogue-workflow."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fad-subagent-driven-development" / "SKILL.md"


def test_adapter_delegates_to_rogue_workflow():
    t = SKILL.read_text(encoding="utf-8")
    assert "rogue-workflow:subagent-driven-development" in t
    assert "plan_filter.py" in t
    # the checkpoint path docs/superpowers/plans/ is allowed; the superpowers plugin is not
    assert "superpowers/" not in t.replace("docs/superpowers/plans/", "") and "plugins/cache" not in t
    assert "Agent(" not in t
    for name in ["repo_id", "repo_path", "repo_prefix", "all_prefixes", "plan_path", "spec_path",
                 "run_folder", "ticket_key", "commit_scope", "base_branch", "auto", "worktree_base"]:
        assert f"`{name}`" in t, name
    for out in ["task_commits", "rulings_path", "filtered_plan_path", "rogue_workflow_missing",
                "plan_defect", "dirty_tree", "suite_red"]:
        assert out in t, out
    assert "FAD-Ticket-Closure" in t
    assert ".controller-state.json" in t
    assert "do NOT present merge" in t
    assert "/plugin install rogue-workflow@therogueroadmap" in t


def test_filtered_plan_named_per_ticket():
    t = SKILL.read_text(encoding="utf-8")
    assert t.count("<run_folder>/plan-<ticket_key>-<repo_id>.md") == 2
    assert "plan-<repo_id>.md" not in t


def test_resume_on_dirty_tree_does_not_stop():
    t = SKILL.read_text(encoding="utf-8")
    assert "A dirty tree from this plan's previous partial run is expected: resume from the ledger instead of stopping." in t


def test_standalone_mode():
    t = SKILL.read_text(encoding="utf-8")
    assert "**Standalone** (invoked without `plan_path`/`repo_prefix`" in t
    assert "no FAD driver block" in t
    assert "no `FAD-Ticket-Closure` closure commit" in t
    wp = (ROOT / "skills" / "fad-writing-plans" / "SKILL.md").read_text(encoding="utf-8")
    assert "invoke `fad-subagent-driven-development` in its standalone mode" in wp


def test_modes_level_and_review():
    t = SKILL.read_text(encoding="utf-8")
    assert "`mode`" in t and "mode=level" in t and "mode=review" in t
    assert "Run only the next pending level" in t
    assert "All levels are closed in the checkpoint; run only the final review and its single fix wave; no Finish, no Close" in t
    assert "levels_incomplete" in t
    assert "before and after the review" in t
    assert "Without `mode`, run every level, then the final review" in t


RULE = ("Dispatch one reviewer per task after its implementer; "
        "a self-review by the controller does not replace it.")


def test_level_mode_line_requires_reviewer_per_task():
    t = SKILL.read_text(encoding="utf-8")
    line = next(l for l in t.splitlines() if l.startswith("- `mode=level`: `<mode line>` ="))
    assert RULE in line
