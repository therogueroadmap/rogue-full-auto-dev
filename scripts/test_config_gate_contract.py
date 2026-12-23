"""Contract: every gated skill runs fad_tramo.py config-check."""
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
GATED = ["fad-next-ticket", "fad-sprint", "fad-certify", "fad-commit",
         "fad-create-pr", "fad-prepare-diff", "fad-retrospective", "fad-status",
         "fad-verify", "fad-writing-specs", "fad-migrate-config"]

def read(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")

def test_every_gated_skill_runs_config_check():
    for name in GATED:
        t = read(name)
        assert 'fad_tramo.py" config-check' in t, name
        assert "version_key_misnamed" in t and "schema_legacy" in t, name
        assert "config.schema_version < 2" not in t, name
        assert "Read `config.schema_version`" not in t, name

def test_read_only_skills_exit_without_output():
    assert "exit cleanly without generating the dashboard" in read("fad-status")
    assert "exit cleanly without generating the report" in read("fad-retrospective")

def test_migrate_config_aborts_on_misnamed_key():
    t = read("fad-migrate-config")
    assert "on `version_key_misnamed` print `message` verbatim and abort" in t


def test_every_gated_skill_handles_other_ok_false():
    for name in GATED:
        t = read(name)
        assert "role_missing" in t or "any other `ok: false`" in t, name

def test_sprint_orchestrator_handles_role_results():
    t = read("fad-sprint")
    gate = t[t.index("1.5. **Schema version gate.**"):]
    gate = gate[:gate.index("After passing the gate")]
    assert "`role_missing`" in gate and "verbatim and abort" in gate
    assert "⚙ role added to fad.config.yml for: <repo> (<role>), ..." in gate

def test_read_only_skills_note_role_backfill():
    for name in ("fad-certify", "fad-retrospective", "fad-status"):
        assert "may add a missing `role:` line to `fad.config.yml`" in read(name), name
