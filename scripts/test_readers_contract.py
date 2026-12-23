from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
STATUS = SKILLS / "fad-status" / "SKILL.md"
RETRO = SKILLS / "fad-retrospective" / "SKILL.md"


def test_status_reads_real_telemetry_and_terminal_states():
    t = STATUS.read_text(encoding="utf-8")
    assert "`tokens_consumed`" in t and "`cost_usd`" in t and "`cost_source`" in t
    for p in ["`blocked`", "`failed`", "`rejected_at_cp3`", "`completed_dry_run`"]:
        assert p in t, p
    assert "phase_tokens" not in t


def test_retrospective_uses_tramo_durations_and_real_cost():
    t = RETRO.read_text(encoding="utf-8")
    assert "phase_durations" not in t and "phase_tokens" not in t
    assert "tramos[*].attempts[*].duration_ms" in t
    assert "mean of `tokens_consumed`" in t and "mean of `cost_usd`" in t
