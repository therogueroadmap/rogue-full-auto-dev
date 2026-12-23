"""Derive the git branch name of a ticket from its Jira issue type and labels."""
import re
import unicodedata

BUG_WORDS = {"bug", "fix", "error", "hotfix", "fallo", "defecto", "incidencia"}
DOCS_LABELS = {"docs", "documentation", "documentacion"}
REFACTOR_LABELS = {"refactor"}
TEST_LABELS = {"test", "testing"}
CHORE_LABELS = {"chore", "maintenance", "dependency"}
FEATURE_TYPES = {"story", "feature", "improvement", "new feature", "historia",
                 "historia de usuario", "mejora", "funcionalidad", "nueva funcionalidad"}
TASK_TYPES = {"task", "sub-task", "subtask", "chore", "tarea", "subtarea"}


def _norm(s):
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def branch_name(ticket: dict) -> dict:
    key = (ticket.get("key") or "").strip()
    if not key:
        raise ValueError("ticket has no key")
    itype = _norm(ticket.get("issue_type") or "")
    labels = {_norm(label) for label in (ticket.get("labels") or [])}
    words = {w for w in re.split(r"[^a-z0-9]+", itype) if w}

    if words & BUG_WORDS or labels & BUG_WORDS:
        prefix, rule = "fix/", "bug-like issue_type or label"
    elif labels & DOCS_LABELS:
        prefix, rule = "docs/", "docs label"
    elif labels & REFACTOR_LABELS:
        prefix, rule = "refactor/", "refactor label"
    elif labels & TEST_LABELS:
        prefix, rule = "test/", "test label"
    elif labels & CHORE_LABELS:
        prefix, rule = "chore/", "chore label"
    elif itype in FEATURE_TYPES:
        prefix, rule = "feat/", "feature-like issue_type"
    elif itype in TASK_TYPES:
        prefix, rule = "chore/", "task-like issue_type"
    else:
        prefix, rule = "feat/", "default"
    return {"branch_name": prefix + key, "prefix": prefix, "rule": rule}
