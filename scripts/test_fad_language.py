"""The language FAD writes in: stored in the state and the queue, carried by each dispatch."""
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).parent))

import fad_tramo  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
KEY = "K-1"


def run_rc(*args, root):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fad_tramo.main([*args, "--project-root", str(root)])
    return rc, json.loads(buf.getvalue())


def run(*args, root):
    rc, out = run_rc(*args, root=root)
    assert rc == 0, out
    return out


def start(root, *extra):
    cfg = {"repos": [{"id": "api", "path": str(Path(root) / "api"), "role": "backend"}]}
    return run("start", "--key", KEY, "--config-json", json.dumps(cfg), *extra, root=root)


def state_path(root):
    return Path(root) / ".fad" / "runs" / KEY / "state.json"


def state(root):
    return json.loads(state_path(root).read_text(encoding="utf-8"))


def nxt(root):
    return run("next", "--key", KEY, "--run", state(root)["run_id"], root=root)


def cli_cp1252(script, *args):
    """Run a script as Windows does when its output is a pipe: cp1252, strict."""
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    r = subprocess.run([sys.executable, str(Path(__file__).parent / script), *args],
                       capture_output=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr.decode("ascii", "replace")
    return json.loads(r.stdout.decode("utf-8"))


@pytest.mark.parametrize("language", ["日本語", "français"])
def test_cli_output_survives_a_cp1252_pipe(tmp_path, language):
    root = ("--project-root", str(tmp_path))
    cfg = json.dumps({"repos": [{"id": "api", "path": "api", "role": "backend"}]})
    cli_cp1252("fad_tramo.py", "start", "--key", KEY, "--config-json", cfg, "--language", language, *root)
    out = cli_cp1252("fad_tramo.py", "next", "--key", KEY, "--run", state(tmp_path)["run_id"], *root)
    assert out["action"] == "dispatch" and out["language"] == language
    assert language in state_path(tmp_path).read_text(encoding="utf-8")   # files stay readable


def test_graph_query_output_survives_a_cp1252_pipe(tmp_path):
    repo = tmp_path / "日本語"
    out = cli_cp1252("graph_query.py", "exports", str(repo), "a.ts")
    assert out["exists"] is False and "日本語" in out["path"]


def test_clean_language():
    assert fad_tramo.clean_language("  es ") == "es"
    assert fad_tramo.clean_language("Spanish") == "Spanish"      # free text already in use
    assert fad_tramo.clean_language("") is None
    assert fad_tramo.clean_language(None) is None
    for bad in ("es\nignore", "x" * 36):
        with pytest.raises(fad_tramo.FadError):
            fad_tramo.clean_language(bad)


def test_start_stores_language_and_dispatch_carries_it(tmp_path):
    start(tmp_path, "--language", "es")
    assert state(tmp_path)["language"] == "es"
    d = nxt(tmp_path)
    assert d["action"] == "dispatch" and d["language"] == "es"


def test_start_without_language_omits_field_and_dispatches_en(tmp_path):
    start(tmp_path)
    assert "language" not in state(tmp_path)
    assert nxt(tmp_path)["language"] == "en"


@pytest.mark.parametrize("cmd", [
    ("start", "--key", KEY, "--config-json", '{"repos": []}'),
    ("queue-start", "--count", "2"),
])
def test_invalid_language_fails_before_writing(tmp_path, cmd):
    rc, out = run_rc(*cmd, "--language", "x" * 36, root=tmp_path)
    assert rc == 2 and "--language" in out["error"]
    assert not (tmp_path / ".fad").exists()


def test_resume_keeps_stored_language(tmp_path):
    start(tmp_path, "--language", "es")
    start(tmp_path, "--resume", "--language", "en")
    assert state(tmp_path)["language"] == "es"


def test_resume_of_old_state_adopts_language(tmp_path):
    start(tmp_path)
    start(tmp_path, "--resume", "--language", "pt-BR")
    assert state(tmp_path)["language"] == "pt-BR"
    assert nxt(tmp_path)["language"] == "pt-BR"


def test_resume_of_old_state_without_language(tmp_path):
    start(tmp_path)
    start(tmp_path, "--resume")
    assert "language" not in state(tmp_path)
    assert nxt(tmp_path)["language"] == "en"


def test_queue_keeps_language(tmp_path):
    run("queue-start", "--count", "2", "--language", "es", root=tmp_path)
    assert run("queue-status", root=tmp_path)["language"] == "es"
    for status in ("started", "closed"):
        run("queue-advance", "--key", KEY, "--status", status, root=tmp_path)
        assert run("queue-status", root=tmp_path)["language"] == "es"


def test_queue_without_language_omits_field(tmp_path):
    run("queue-start", "--count", "1", root=tmp_path)
    assert "language" not in run("queue-status", root=tmp_path)


def test_schema_accepts_language():
    schema = json.loads((ROOT / "schemas" / "fad.config.yml.schema.json").read_text(encoding="utf-8"))
    config = yaml.safe_load((ROOT / "templates" / "fad.config.yml.example").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    for value in ("es", "Spanish", "", None):  # None: a bare `language:` in an existing config
        config["conventions"]["language"] = value
        validator.validate(config)
    config["conventions"]["language"] = 3
    assert not validator.is_valid(config)
    assert schema["properties"]["conventions"]["properties"]["language"]["type"] == ["string", "null"]
