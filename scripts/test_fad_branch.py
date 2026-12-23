import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
from fad_branch import branch_name  # noqa: E402

BUG, FEAT, TASK = "bug-like issue_type or label", "feature-like issue_type", "task-like issue_type"

@pytest.mark.parametrize("issue_type,labels,prefix,rule", [
    ("Error", [], "fix/", BUG),
    ("Bug", [], "fix/", BUG),
    ("Story", ["bug"], "fix/", BUG),
    ("Incidencia", [], "fix/", BUG),
    ("ERROR de producción", [], "fix/", BUG),
    ("Errores", [], "feat/", "default"),           # word match, not substring
    ("Task", ["docs"], "docs/", "docs label"),
    ("Task", ["Documentación"], "docs/", "docs label"),
    ("Story", ["refactor"], "refactor/", "refactor label"),
    ("Story", ["testing"], "test/", "test label"),
    ("Story", ["maintenance"], "chore/", "chore label"),
    ("Historia", [], "feat/", FEAT),
    ("Historia de usuario", [], "feat/", FEAT),
    ("New Feature", [], "feat/", FEAT),
    ("Tarea", [], "chore/", TASK),
    ("Sub-task", [], "chore/", TASK),
    ("Story", ["dependency"], "chore/", "chore label"),
    ("Chore", [], "chore/", TASK),
    ("Nueva funcionalidad", [], "feat/", FEAT),
    ("Épica", [], "feat/", "default"),
])
def test_branch_name_rules(issue_type, labels, prefix, rule):
    out = branch_name({"key": "PROJ-311", "issue_type": issue_type, "labels": labels})
    assert out == {"branch_name": prefix + "PROJ-311", "prefix": prefix, "rule": rule}

def test_branch_name_missing_fields_default():
    assert branch_name({"key": "K-1"})["branch_name"] == "feat/K-1"
    assert branch_name({"key": "K-1", "issue_type": None, "labels": None})["rule"] == "default"

def test_branch_name_without_key():
    with pytest.raises(ValueError):
        branch_name({"issue_type": "Bug"})

def test_pull_ticket_emits_issue_type():
    t = (Path(__file__).parent.parent / "skills" / "fad-pull-ticket" / "SKILL.md") \
        .read_text(encoding="utf-8")
    assert '"issuetype"' in t and 'issue_type: "<issue type name>"' in t
