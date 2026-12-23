"""Permission profiles of the unattended driver (unattended-full / unattended-until-cp3)."""
import json
from pathlib import Path

import pytest

PROFILES = Path(__file__).resolve().parent.parent / "profiles"
FULL = PROFILES / "unattended-full.settings.json"
CP3 = PROFILES / "unattended-until-cp3.settings.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))["permissions"]


@pytest.mark.parametrize("path", [FULL, CP3])
def test_json_valid_and_without_bypass(path):
    text = path.read_text(encoding="utf-8")
    json.loads(text)
    assert "bypassPermissions" not in text
    assert "dangerously" not in text


def test_full_allows_push_and_denies_pr_merge_and_force():
    deny = _load(FULL)["deny"]
    assert "Bash(git push *)" not in deny
    assert "Bash(gh pr merge*)" in deny
    assert "Bash(git push --force*)" in deny
    assert "Bash(git push -f*)" in deny
    assert "Bash(git push * --force*)" in deny
    assert "Bash(git push *+*)" in deny
    assert "PowerShell(git push * --force*)" in deny
    assert "Bash(git reset --hard*)" in deny
    assert "mcp__Atlassian" not in deny


def test_until_cp3_denies_push_gh_and_jira_writes():
    deny = _load(CP3)["deny"]
    assert "Bash(git push *)" in deny
    assert "Bash(gh *)" in deny
    assert "Bash(git merge *)" in deny
    assert "mcp__Atlassian__transitionJiraIssue" in deny
    assert "mcp__Atlassian" not in deny


@pytest.mark.parametrize("path", [FULL, CP3])
def test_jira_allowed(path):
    allow = _load(path)["allow"]
    assert any(a == "mcp__Atlassian" or a.startswith("mcp__Atlassian__") for a in allow)


@pytest.mark.parametrize("path", [FULL, CP3])
def test_base_checkout_not_denied(path):
    deny = _load(path)["deny"]
    assert not any("checkout develop" in d or "switch main" in d for d in deny)
