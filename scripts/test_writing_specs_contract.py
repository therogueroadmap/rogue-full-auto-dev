"""Contract tests: fad-writing-specs reuse check, prior work, technical list, reviewer."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fad-writing-specs" / "SKILL.md"
t = SKILL.read_text(encoding="utf-8")


def test_reuse_check_renamed_and_requires_prior_work_section():
    assert "Step 0 — Reuse Check" in t and "Prior Work Check" not in t
    assert "If the existing spec has no `## Prior Work Consulted` section, regenerate it" in t


def test_prior_work_search():
    for g in ["docs/superpowers/specs/*.md", "docs/superpowers/plans/*.md",
              ".fad/runs/*/spec.md", ".fad/runs/*/plan.md"]:
        assert g in t, g
    assert "## Prior Work Consulted" in t and "None found. Searched:" in t


def test_fixed_technical_sections():
    for s in ["## Architecture", "## Components", "## Data Flow", "## Error Handling",
              "## Testing", "## Assumptions"]:
        assert s in t, s
    assert "Not applicable: <reason>" in t


def test_open_questions_table_unchanged():   # fad-commit parses it
    assert "| # | Question | Tag | Blocks implementation |" in t


def test_reviewer_check():
    assert 'Agent(subagent_type="rogue-workflow:reviewer", model="sonnet"' in t
    assert "one round" in t and "[call]" in t
    assert "plugins/cache" not in t and "builder-check-prompt.md" not in t   # embedded prompt


def test_no_legacy_my_skill_refs():
    assert "my-writing-plans" not in t and "my-custom-brainstorming" not in t


def test_po_choice_rule_and_no_contract_validation():
    assert "[po-choice]" in t
    assert "| [po-choice] <question> | Yes | <option 1> / <option 2>[ / ...] |" in t
    assert "Validate documented contracts" not in t
    assert "fad-rule: no-claude-md" in t


def test_po_choice_answered_by_guidance_is_resolved():
    assert ("If the guidance (feedback) answers a PO choice, apply it, record it in "
            "`## Assumptions` as `PO decided: <question> → <answer>` and write no "
            "`[po-choice]` row for it.") in t
