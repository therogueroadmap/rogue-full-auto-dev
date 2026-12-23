from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
RULE = "Write everything meant for people in the resolved language"
WRITERS = ["fad-next-ticket", "fad-sprint", "fad-tramo", "fad-commit", "fad-create-pr",
           "fad-prepare-diff", "fad-certify", "fad-writing-specs", "fad-writing-plans",
           "fad-retrospective", "fad-status", "fad-onboard", "fad-migrate-config"]


def text(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def test_every_writer_states_the_rule():
    for n in WRITERS:
        assert RULE in text(n), n


def test_resolution_order_and_transport():
    for n in ("fad-next-ticket", "fad-sprint"):
        sec = text(n).split("## Language", 1)[1].split("\n## ", 1)[0]
        assert sec.index("fad.config.yml") < sec.index("fad.defaults.yml") < sec.index("conversation")
        assert "--language" in sec
    assert "`language`" in text("fad-tramo")
    assert "sprint-state.json" in text("fad-sprint").split("## Language", 1)[1].split("\n## ", 1)[0]


def test_plan_values_the_engine_parses_are_never_translated():  # "Tarea 1" loses the dependency
    sec = text("fad-writing-plans").split("## Language", 1)[1].split("\n## ", 1)[0]
    rule = sec.split("Also keep as written", 1)[1].split("Code, identifiers", 1)[0]
    for literal in ("the word `Task` in every task reference", "`**Depends on:** Task 1, Task 2`",
                    "Dependency Map", "Parallel groups", "`none`", "`Level N`",
                    "(`Task`, `Depends On`, `Level`)", "only the title after `Task N:` is translated"):
        assert literal in rule, literal


def test_every_start_command_carries_the_language():
    commands = [("fad-next-ticket", 'fad_tramo.py" start --key'),
                ("fad-sprint", 'fad_tramo.py" start --key'),
                ("fad-next-ticket", "queue-start --count")]
    for skill, command in commands:
        lines = [line for line in text(skill).splitlines() if command in line]
        assert lines, (skill, command)
        for line in lines:
            assert '--language "<L>"' in line, (skill, line)


def test_sprint_pr_carries_the_language():
    call = text("fad-sprint").split("Invoke `fad-create-pr` with overrides:", 1)[1].split("\n2. ", 1)[0]
    assert "- `language`: the `language` of `sprint-state.json`" in call
    sec = text("fad-create-pr").split("## Language", 1)[1].split("\n## ", 1)[0]
    assert sec.index("passed by the caller") < sec.index("of `state`") < sec.index("fad.config.yml")


def test_no_spanish_default():
    assert "default Spanish" not in text("fad-prepare-diff")


def test_markers_are_never_translated():  # duplicate detection relies on them
    for n in ("fad-commit", "fad-create-pr", "fad-sprint"):
        assert "Never translate the `[FAD - <type>]` prefix" in text(n), n
