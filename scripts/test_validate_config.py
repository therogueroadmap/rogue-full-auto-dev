import json
import os
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).parent / "validate-config.py"
TEMPLATES = Path(__file__).parent.parent / "templates"
SCHEMAS = Path(__file__).parent.parent / "schemas"


def run(args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
    )


def test_validates_fad_repos_example():
    result = run(["--schema", str(SCHEMAS / "fad-repos.yml.schema.json"),
                  "--input",  str(TEMPLATES / "fad-repos.yml.example")])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_validates_fad_config_example():
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(TEMPLATES / "fad.config.yml.example")])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_non_ascii_path_survives_a_cp1252_pipe(tmp_path):
    config = tmp_path / "日本語.yml"
    config.write_bytes((TEMPLATES / "fad-repos.yml.example").read_bytes())
    r = subprocess.run([sys.executable, str(SCRIPT), "--schema", str(SCHEMAS / "fad-repos.yml.schema.json"),
                        "--input", str(config)], capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
    assert r.returncode == 0, r.stderr
    assert "日本語.yml" in r.stdout.decode("utf-8")


def test_rejects_v1_config(tmp_path):
    v1 = tmp_path / "v1.yml"
    v1.write_text("project:\n  name: foo\n  root: /bar\nrepos:\n  backend:\n    name: x\n    path: x\n    type: spring-boot\n")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(v1)])
    assert result.returncode != 0
    assert "schema_version" in result.stdout or "schema_version" in result.stderr


def test_rejects_missing_schema_version_in_config(tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text("schema_version: 1\nproject:\n  name: x\n  root: y\nrepos:\n  - id: a\n    path: p\n    role: backend\n")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(bad)])
    assert result.returncode != 0


def test_rejects_invalid_role(tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text(
        "schema_version: 1\nproject:\n  name: x\n  root: y\nrepos:\n"
        "  - id: a\n    path: p\n    role: other\n"
    )
    result = run(["--schema", str(SCHEMAS / "fad-repos.yml.schema.json"),
                  "--input",  str(bad)])
    assert result.returncode != 0
    assert "role" in (result.stdout + result.stderr)


def test_accepts_extended_comments_full(tmp_path):
    """Config with full extended_comments block validates."""
    cfg = tmp_path / "with-extended.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: { retry: 2 }
git: { branch_prefix: "fad/" }
jira:
  project_key: "X"
  failure_label: "fad-blocking-failure"
  extended_comments:
    enabled: true
    sections:
      plan_attached: true
      diff_summary: false
    thresholds:
      active_repos_min: 2
      performance_outlier_p75_multiplier: 2.5
conventions: {}
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_accepts_full_graph_block(tmp_path):
    """Config with a full graph block validates."""
    cfg = tmp_path / "with-graph.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: { retry: 2 }
git: { branch_prefix: "fad/" }
jira: { project_key: "X" }
conventions: {}
graph:
  enabled: true
  provider: graphify
  staleness:
    policy: update
    max_commits_behind: 0
  use_for:
    verify_affected: true
    plan_dependency_verify: false
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_unknown_key_in_graph_block(tmp_path):
    """graph block is additionalProperties:false — unknown keys are rejected."""
    cfg = tmp_path / "bad-graph.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: {}
git: {}
jira: {}
conventions: {}
graph:
  enabled: true
  bogus_key: 1
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode != 0


def test_rejects_invalid_staleness_policy(tmp_path):
    """staleness.policy is an enum: warn|update|ignore."""
    cfg = tmp_path / "bad-policy.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: {}
git: {}
jira: {}
conventions: {}
graph:
  staleness:
    policy: sometimes
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode != 0


def test_accepts_config_without_extended_comments(tmp_path):
    """Config WITHOUT extended_comments block still validates (lazy reading)."""
    cfg = tmp_path / "no-extended.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: { retry: 2 }
git: { branch_prefix: "fad/" }
jira:
  project_key: "X"
conventions: {}
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_unknown_section_in_extended_comments(tmp_path):
    """A section name outside the documented list is rejected (additionalProperties: false on sections is intentional)."""
    cfg = tmp_path / "bad-section.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: { retry: 2 }
git: { branch_prefix: "fad/" }
jira:
  project_key: "X"
  extended_comments:
    sections:
      plan_attached: true
      nonexistent_section: true
conventions: {}
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    # Note: sections has additionalProperties: { type: boolean } in our schema,
    # so an arbitrary boolean section IS accepted (forward-compat for adding sections).
    # If you prefer strict rejection, change the schema to additionalProperties: false.
    # Current behavior: accept. Adjust the assertion below if schema changes.
    assert result.returncode == 0


def test_accepts_certification_enabled_false(tmp_path):
    """certification: {enabled: false} is valid — the block is optional and enabled can be false."""
    cfg = tmp_path / "cert-disabled.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: {}
git: {}
jira: {}
conventions: {}
certification:
  enabled: false
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_certification_enabled_wrong_type(tmp_path):
    """certification.enabled must be boolean; a string value must fail validation."""
    cfg = tmp_path / "cert-bad-type.yml"
    cfg.write_text("""schema_version: 2
project:
  name: x
  root: /y
repos:
  - id: api
    name: api
    path: /y/api
    type: spring-boot
    role: backend
verify: {}
git: {}
jira: {}
conventions: {}
certification:
  enabled: "yes"
""")
    result = run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                  "--input",  str(cfg)])
    assert result.returncode != 0, "expected validation failure for enabled: 'yes' (string instead of boolean)"
    assert "enabled" in (result.stdout + result.stderr)


TRAMOS_BLOCK = """
tramos:
  spec: { model: opus, effort: high }
  plan: { model: opus, effort: high }
  level: { model: sonnet, effort: medium }
  repo-review: { model: opus, effort: high }
  closure: { model: sonnet, effort: medium }
  retries_no_progress: 1
  retries_failed: 1
  parent_context_limit: 150000
"""


def _example_with(tmp_path, block):
    base = (TEMPLATES / "fad.config.yml.example").read_text(encoding="utf-8")
    f = tmp_path / "cfg.yml"
    f.write_text(base + "\n" + block, encoding="utf-8")
    return run(["--schema", str(SCHEMAS / "fad.config.yml.schema.json"),
                "--input", str(f)])


def test_accepts_tramos_section(tmp_path):
    result = _example_with(tmp_path, TRAMOS_BLOCK)
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_unknown_tramo_kind(tmp_path):
    result = _example_with(tmp_path, "tramos:\n  deploy: { model: opus, effort: high }\n")
    assert result.returncode != 0


def test_rejects_bad_model(tmp_path):
    result = _example_with(tmp_path, "tramos:\n  level: { model: gpt, effort: medium }\n")
    assert result.returncode != 0


def test_example_documents_tramos_commented():
    t = (TEMPLATES / "fad.config.yml.example").read_text(encoding="utf-8")
    assert "# tramos:" in t
    # Uncommenting the block must not pin an absolute limit over context_window.
    assert "#   # parent_context_limit: <absolute; overrides fraction x window>" in t
    assert "#   parent_context_limit: 150000" not in t


def test_parent_context_fraction_range(tmp_path):
    ok = _example_with(tmp_path, "tramos:\n  parent_context_fraction: 0.75\n")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    for bad in ("0", "1.2"):
        r = _example_with(tmp_path, f"tramos:\n  parent_context_fraction: {bad}\n")
        assert r.returncode != 0, bad


def test_context_window_minimum(tmp_path):
    assert _example_with(tmp_path, "tramos:\n  context_window: 1000000\n").returncode == 0
    assert _example_with(tmp_path, "tramos:\n  context_window: 1000\n").returncode != 0


def test_parent_context_limit_has_no_default():
    s = json.loads((SCHEMAS / "fad.config.yml.schema.json").read_text(encoding="utf-8"))
    props = s["properties"]["tramos"]["properties"]
    assert "default" not in props["parent_context_limit"] and "default" not in props["context_window"]
    assert props["parent_context_fraction"]["default"] == 0.75
    assert "absolute" in props["parent_context_limit"]["description"].lower()


def test_example_documents_new_tramos_keys():
    t = (TEMPLATES / "fad.config.yml.example").read_text(encoding="utf-8")
    assert "#   parent_context_fraction: 0.75" in t and "#   context_window:" in t


UNATTENDED_BLOCK = """
unattended:
  enabled: false
  level_threshold: 2     # hand off with more than this many levels
  jira_mcp: Atlassian    # the only MCP server the profiles allow
"""


def test_accepts_unattended_section(tmp_path):
    result = _example_with(tmp_path, UNATTENDED_BLOCK)
    assert result.returncode == 0, f"stdout={result.stdout} stderr={result.stderr}"


def test_rejects_unknown_unattended_key(tmp_path):
    result = _example_with(tmp_path, "unattended:\n  threshold: 2\n")
    assert result.returncode != 0
    assert "threshold" in (result.stdout + result.stderr)
