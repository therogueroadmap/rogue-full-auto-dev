from pathlib import Path

SKILL = Path(__file__).parent.parent / "skills" / "fad-verify" / "SKILL.md"


def test_verify_no_longer_calls_code_review():
    text = SKILL.read_text(encoding="utf-8")
    assert "engineering:code-review" not in text
    assert "code_review:" not in text
    assert "final review" in text  # note saying where the review happens now


def test_verify_output_keys_unchanged():
    text = SKILL.read_text(encoding="utf-8")
    for key in ("status:", "attempt:", "duration_seconds:", "commands_run:", "failures:"):
        assert key in text
