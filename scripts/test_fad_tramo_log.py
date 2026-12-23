import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_tramo  # noqa: E402
from test_fad_tramo_next import run, run_rc  # noqa: E402


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / ".fad" / "runs" / "K-1"
    path.mkdir(parents=True)
    return path


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_log_stamps_engine_time_and_ticket(tmp_path, folder, monkeypatch):
    monkeypatch.setattr(fad_tramo, "now_iso", lambda: "2026-12-22T10:00:00Z")
    out = run("log", "--key", "K-1", "--event-json",
              '{"ts":"1999-01-01T00:00:00Z","phase":"pull","event":"start"}', root=tmp_path)
    assert out == {"ok": True, "ts": "2026-12-22T10:00:00Z"}
    (entry,) = lines(folder / "run.log")
    assert entry == {"ts": "2026-12-22T10:00:00Z", "ticket": "K-1", "phase": "pull", "event": "start"}
    assert list(entry) == ["ts", "ticket", "phase", "event"]


def test_log_keeps_the_ticket_of_the_event(tmp_path, folder):
    run("log", "--key", "K-1", "--event-json", '{"phase":"x","ticket":"K-2"}', root=tmp_path)
    assert lines(folder / "run.log")[0]["ticket"] == "K-2"


def test_log_repairs_missing_newline(tmp_path, folder):
    (folder / "run.log").write_text('{"a": 1}', encoding="utf-8")
    run("log", "--key", "K-1", "--event-json", '{"phase":"x","event":"y"}', root=tmp_path)
    assert len(lines(folder / "run.log")) == 2


def test_log_sprint(tmp_path):
    p = tmp_path / ".fad" / "sprints" / "s1" / "sprint.log"
    p.parent.mkdir(parents=True)
    run("log", "--sprint-log", str(p), "--event-json", '{"phase":"MERGE","key":"K-1"}', root=tmp_path)
    (entry,) = lines(p)
    assert entry["ts"] and entry["key"] == "K-1" and "ticket" not in entry


def test_log_sprint_relative_to_project_root(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (tmp_path / ".fad" / "sprints" / "s1").mkdir(parents=True)
    monkeypatch.chdir(other)
    run("log", "--sprint-log", ".fad/sprints/s1/sprint.log", "--event-json", '{"phase":"x"}', root=tmp_path)
    assert lines(tmp_path / ".fad" / "sprints" / "s1" / "sprint.log")[0]["phase"] == "x"
    assert not (other / ".fad").exists()


def stdin_bytes(monkeypatch, raw):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="cp1252"))


def test_log_reads_stdin(tmp_path, folder, monkeypatch):
    raw = '{"phase":"x","event":"failed","detail":"no se pudo: \'año\' \\"q\\""}'.encode("utf-8")
    stdin_bytes(monkeypatch, raw)
    run("log", "--key", "K-1", "--event-json", "-", root=tmp_path)
    assert lines(folder / "run.log")[0]["detail"] == "no se pudo: 'año' \"q\""


def test_log_reads_stdin_with_utf8_bom(tmp_path, folder, monkeypatch):
    # Windows PowerShell 5.1 with UTF-8 output prepends a BOM to the piped bytes.
    raw = b"\xef\xbb\xbf" + '{"phase":"x","event":"failed","detail":"año"}'.encode("utf-8")
    stdin_bytes(monkeypatch, raw)
    run("log", "--key", "K-1", "--event-json", "-", root=tmp_path)
    assert lines(folder / "run.log")[0]["detail"] == "año"


def test_log_rejects_non_utf8_stdin(tmp_path, folder, monkeypatch):
    stdin_bytes(monkeypatch, '{"detail":"año"}'.encode("cp1252"))
    rc, out = run_rc("log", "--key", "K-1", "--event-json", "-", root=tmp_path)
    assert rc == 2 and "error" in out and not (folder / "run.log").exists()


@pytest.mark.parametrize("bad", ["{", "[]", '"x"'])
def test_log_rejects_invalid_json(tmp_path, folder, bad):
    rc, out = run_rc("log", "--key", "K-1", "--event-json", bad, root=tmp_path)
    assert rc == 2 and "error" in out and not (folder / "run.log").exists()


def test_log_rejects_unknown_targets(tmp_path):
    ev = '{"phase":"x"}'
    assert run_rc("log", "--key", "K-9", "--event-json", ev, root=tmp_path)[0] == 2
    assert not (tmp_path / ".fad" / "runs" / "K-9").exists()
    for bad in (tmp_path / "other.txt", tmp_path / "missing" / "sprint.log"):
        rc, out = run_rc("log", "--sprint-log", str(bad), "--event-json", ev, root=tmp_path)
        # The message tells a rejected path apart from an unknown subcommand.
        assert rc == 2 and "sprint.log" in out["error"] and not bad.exists()


@pytest.mark.parametrize("targets", [[], ["--key", "K-1", "--sprint-log", "sprint.log"]])
def test_log_needs_exactly_one_target(tmp_path, folder, targets):
    rc, out = run_rc("log", *targets, "--event-json", '{"phase":"x"}', root=tmp_path)
    assert rc == 2 and "--sprint-log" in out["error"] and not (folder / "run.log").exists()


@pytest.mark.parametrize("key", ["", "  ", ".", "..", "../runs", "a\\b"])
def test_log_rejects_a_key_that_is_not_a_folder_name(tmp_path, folder, key):
    rc, out = run_rc("log", "--key", key, "--event-json", '{"phase":"x"}', root=tmp_path)
    assert rc == 2 and "--key" in out["error"]
    assert not list(tmp_path.rglob("run.log"))


def test_log_lone_surrogate_is_an_error_and_writes_nothing(tmp_path, folder):
    rc, out = run_rc("log", "--key", "K-1", "--event-json", '{"detail":"\\ud800"}', root=tmp_path)
    assert rc == 2 and "error" in out and not (folder / "run.log").exists()


def test_log_unwritable_file_is_an_error(tmp_path, folder):
    (folder / "run.log").mkdir()
    rc, out = run_rc("log", "--key", "K-1", "--event-json", '{"phase":"x"}', root=tmp_path)
    assert rc == 2 and "run.log" in out["error"]
