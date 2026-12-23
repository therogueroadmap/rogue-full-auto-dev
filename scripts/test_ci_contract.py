import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"


def test_workflows_are_minimal_and_pinned():
    assert {f.name for f in WF.glob("*.yml")} == {"publishable.yml", "test.yml"}
    for f in WF.glob("*.yml"):
        t = f.read_text(encoding="utf-8")
        assert yaml.safe_load(t)["permissions"] == {"contents": "read"}, f.name
        for ref in re.findall(r"uses:\s*(actions/\S+)", t):
            assert re.search(r"@[0-9a-f]{40}$", ref), ref


def test_suite_runs_on_three_systems():
    job = yaml.safe_load((WF / "test.yml").read_text(encoding="utf-8"))["jobs"]["test"]
    assert job["strategy"]["matrix"]["os"] == ["ubuntu-latest", "macos-latest", "windows-latest"]
    runs = " ".join(s.get("run", "") for s in job["steps"])
    assert "pytest scripts" in runs and "validate-skills.py skills" in runs


def test_license():
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
