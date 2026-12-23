import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
URL = "https://github.com/therogueroadmap/rogue-full-auto-dev"


def test_manifest():
    assert MANIFEST["name"] == "rogue-full-auto-dev"
    assert MANIFEST["license"] == "MIT"
    assert MANIFEST["homepage"] == MANIFEST["repository"] == URL
    assert MANIFEST["author"] == {"name": "José R. Pérez Sandó", "email": "contact@therogueroadmap.com"}
    assert MANIFEST["dependencies"] == ["rogue-workflow@therogueroadmap", "multisession-dev-plugin@therogueroadmap"]


def test_version_is_consistent():
    v = MANIFEST["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", v)
    assert f"## [{v}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"**Version:** {v}" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_schema_ids_point_to_this_repo():
    for f in (ROOT / "schemas").glob("*.schema.json"):
        assert json.loads(f.read_text(encoding="utf-8"))["$id"] == f"{URL}/schemas/{f.name}"
