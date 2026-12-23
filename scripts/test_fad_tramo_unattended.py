"""Unattended handoff, driver steps and queue subcommands of fad_tramo.py."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_closure  # noqa: E402
import fad_tramo  # noqa: E402
from test_fad_closure import closure, commit, git, push  # noqa: E402
from test_fad_tramo_next import (  # noqa: E402,F401
    ANY_STR, KEY, TRANSCRIPTS, Ticket, finish_plan, finish_spec, make_plan, run, run_rc)


@pytest.fixture(autouse=True)
def _claude_home(monkeypatch):
    monkeypatch.setenv("FAD_CLAUDE_HOME", str(TRANSCRIPTS))


def mk(root, *flags, auto=False, dry_run=False):
    """Ticket started with extra `start` flags (Ticket cannot pass them)."""
    t = object.__new__(Ticket)
    t.root = Path(root)
    t.api, t.web = str(t.root / "api"), str(t.root / "web")
    Path(t.api).mkdir(exist_ok=True)
    Path(t.web).mkdir(exist_ok=True)
    t.cfg = {"repos": [{"id": "web", "path": t.web, "role": "frontend"},
                       {"id": "api", "path": t.api, "role": "backend"}],
             "tramos": None, "verify_retry": 2}
    extra = list(flags)
    if auto:
        extra.append("--auto")
    if dry_run:
        extra.append("--dry-run")
    t.rid = run("start", "--key", KEY, "--config-json", json.dumps(t.cfg), *extra,
                root=t.root)["run_id"]
    t.auto = auto
    t.warnings = []
    t.folder = t.root / ".fad" / "runs" / KEY
    t.rd = fad_tramo.run_dir(t.folder, t.rid)
    return t


def to_after_cp2(t, plan_text=None):
    """Spec and plan done, CP1/CP2 approved; the next `next` is what is under test."""
    finish_spec(t)
    if not t.auto:
        assert t.nxt() == {"action": "checkpoint", "cp": "CP1"}
        t.cp("CP1", "approved")
    d = t.nxt()
    assert d["tramo"] == "plan", d
    if plan_text is None:
        finish_plan(t)
    else:
        t.write("plan.md", plan_text)
        t.write("plan-deps.md", "---DEPS---\nok\n---END---\n")
        t.finish("plan", "DONE")
    t.cli("plan-tramos")
    if not t.auto:
        assert t.nxt() == {"action": "checkpoint", "cp": "CP2"}
        t.cp("CP2", "approved")


def two_level_plan(t):
    return make_plan(t.api, t.web).split("### Task 3")[0]


def test_no_handoff_without_unattended_ok(tmp_path):
    t = mk(tmp_path)
    to_after_cp2(t)
    assert t.nxt()["action"] == "branches"


def test_handoff_interactive_until_cp3(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    to_after_cp2(t)
    out = t.nxt()
    assert out == {"action": "handoff", "mode": "until_cp3", "handle": ANY_STR}
    assert Path(out["handle"]).is_file()
    assert t.state()["unattended"]["mode"] == "until_cp3"
    assert t.state()["unattended"]["handle"] == out["handle"]


def test_handoff_auto_full(tmp_path):
    t = mk(tmp_path, "--unattended-ok", auto=True)
    to_after_cp2(t)
    out = t.nxt()
    assert out["action"] == "handoff" and out["mode"] == "full"


def test_no_handoff_at_or_below_threshold(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    to_after_cp2(t, two_level_plan(t))
    assert t.nxt()["action"] == "branches"


def test_threshold_config_lowers_limit(tmp_path):
    t = mk(tmp_path, "--unattended-ok", "--threshold-json",
           json.dumps({"enabled": True, "level_threshold": 1, "jira_mcp": "X"}))
    to_after_cp2(t, two_level_plan(t))
    assert t.nxt()["action"] == "handoff"
    assert t.state()["unattended_cfg"]["jira_mcp"] == "X"


@pytest.mark.parametrize("case", ["disabled", "dry_run", "sprint"])
def test_no_handoff_when_disabled_or_dry_run_or_sprint(tmp_path, case):
    flags, kw = ["--unattended-ok"], {}
    if case == "disabled":
        flags += ["--threshold-json", json.dumps({"enabled": False})]
    elif case == "dry_run":
        kw["dry_run"] = True
    else:
        flags += ["--sprint-context-file", str(tmp_path / "sprint.json")]
    t = mk(tmp_path, *flags, **kw)
    to_after_cp2(t)
    assert t.nxt()["action"] != "handoff"


def _handoff_ticket(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    to_after_cp2(t)
    return t, t.nxt()["handle"]


def test_no_handoff_when_already_unattended(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    to_after_cp2(t)
    h = t.nxt()["handle"]
    out = run("start", "--key", KEY, "--resume", "--unattended", h,
              "--config-json", json.dumps(t.cfg), root=tmp_path)
    assert out["resumed"] is True
    assert t.state()["unattended"]["handle"] == h
    assert t.nxt()["action"] == "branches"


def _driver_status(handle, beat):
    wd = Path(handle[:-len(".json")])
    wd.mkdir(parents=True, exist_ok=True)
    (wd / ".driver-status.json").write_text(json.dumps(
        {"globalStatus": "RUNNING", "driver": {"heartbeatAt": beat}}), encoding="utf-8")
    return wd


def _iso(delta):
    return (datetime.now(timezone.utc) - delta).strftime("%Y-%m-%dT%H:%M:%S.123Z")


def test_resume_refuses_with_live_driver(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    wd = _driver_status(h, _iso(timedelta(seconds=30)))
    rc, out = run_rc("start", "--key", KEY, "--resume", "--config-json", json.dumps(t.cfg),
                     root=tmp_path)
    assert rc == 2
    assert str(wd) in out["error"]
    assert "unattended" in t.state()
    _driver_status(h, _iso(timedelta(minutes=10)))
    out = run("start", "--key", KEY, "--resume", "--config-json", json.dumps(t.cfg),
              root=tmp_path)
    assert out["resumed"] is True
    assert "unattended" not in t.state()


def _age_handle(h, seconds):
    d = json.loads(Path(h).read_text(encoding="utf-8"))
    d["created_at"] = (datetime.now(timezone.utc) - timedelta(seconds=seconds)
                       ).strftime("%Y-%m-%dT%H:%M:%SZ")
    Path(h).write_text(json.dumps(d), encoding="utf-8")


def _count_handle(tmp_path):
    run("queue-start", "--count", "2", "--auto", root=tmp_path)
    h = run("unattended-handoff", "--kind", "count", "--ref", "queue", "--auto",
            root=tmp_path)["handle"]
    return h


def test_queue_refused_while_driver_starting(tmp_path):
    h = _count_handle(tmp_path)          # created_at = now, no .driver-status.json
    rc, out = run_rc("queue-start", "--count", "1", root=tmp_path)
    assert rc == 2 and "starting" in out["error"]
    assert str(Path(h[:-len(".json")])) in out["error"]


def test_queue_allowed_when_handle_old_without_status(tmp_path):
    h = _count_handle(tmp_path)
    _age_handle(h, 301)
    rc, _ = run_rc("queue-clear", root=tmp_path)
    assert rc == 0
    assert run("queue-start", "--count", "1", root=tmp_path)["remaining"] == 1


def test_queue_allowed_after_abort(tmp_path):
    h = _count_handle(tmp_path)
    Path(h).unlink()                     # unattended-abort removes the handle
    assert run("queue-clear", root=tmp_path) == {"ok": True}
    assert run("queue-start", "--count", "1", root=tmp_path)["remaining"] == 1


def test_resume_without_status_file_clears_unattended(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    _age_handle(h, 301)
    run("start", "--key", KEY, "--resume", "--config-json", json.dumps(t.cfg), root=tmp_path)
    assert "unattended" not in t.state()


def test_unattended_step_ticket_launch_then_cp3_await(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "launch"
    t.edit_state(current_phase="checkpoint-diff")
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "await" and step["reason"] == "cp3"


def test_unattended_step_missing_state(tmp_path):
    handle = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
                 root=tmp_path)["handle"]
    step = run("unattended-step", "--handle", handle, root=tmp_path)
    assert step["action"] == "failed"
    assert step["reason"].startswith("state not readable")
    from fad_unattended import new_handle
    hp = new_handle(tmp_path, "ticket", "NOPE-1", "until_cp3", False)
    step = run("unattended-step", "--handle", str(hp), root=tmp_path)
    assert step["action"] == "failed" and step["reason"].startswith("state not readable")


def test_unattended_handoff_requires_auto(tmp_path):
    rc, out = run_rc("unattended-handoff", "--kind", "sprint", "--ref", "S1", root=tmp_path)
    assert rc == 2 and "--auto" in out["error"]


def test_unattended_handoff_count_and_step(tmp_path):
    run("queue-start", "--count", "2", "--auto", root=tmp_path)
    h = run("unattended-handoff", "--kind", "count", "--ref", "queue", "--auto",
            root=tmp_path)["handle"]
    data = json.loads(Path(h).read_text(encoding="utf-8"))
    assert data["kind"] == "count" and data["count_total"] == 2 and data["mode"] == "full"
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "launch"
    _age_handle(h, 301)                  # past the start window: manual advance allowed
    run("queue-advance", "--key", "K-9", "--status", "started", root=tmp_path)
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "failed" and step["reason"].startswith("K-9: state not readable") \
        or step["action"] == "failed"


def test_pending_decision_roundtrip(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    t.cli("pending-decision", "--question", "which db?", "--options-json", '["a","b"]')
    pd = t.state()["pending_decision"]
    assert pd["question"] == "which db?" and pd["options"] == ["a", "b"] and pd["at"]
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "await" and step["reason"].startswith("decision: ")
    t.cli("pending-decision", "--clear")
    assert "pending_decision" not in t.state() or t.state()["pending_decision"] is None
    assert run("unattended-step", "--handle", h, root=tmp_path)["action"] == "launch"


def test_unattended_abort(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    assert t.cli("unattended-abort") == {"ok": True}
    assert "unattended" not in t.state()
    assert not Path(h).exists()


def test_no_second_handoff_after_abort(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    t.cli("unattended-abort")
    assert t.nxt()["action"] == "branches"


def test_no_second_handoff_after_manual_resume(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    _age_handle(h, 301)
    out = run("start", "--key", KEY, "--resume", "--config-json", json.dumps(t.cfg),
              root=tmp_path)
    assert out["resumed"] is True
    assert "unattended" not in t.state()
    assert t.nxt()["action"] != "handoff"


def test_queue_commands(tmp_path):
    out = run("queue-start", "--count", "2", root=tmp_path)
    assert out["remaining"] == 2
    out = run("queue-advance", "--key", "K-1", "--status", "started", "--project-root",
              str(tmp_path), root=tmp_path) if False else \
        run("queue-advance", "--key", "K-1", "--status", "started", root=tmp_path)
    assert out["current"] == "K-1"
    out = run("queue-advance", "--key", "K-1", "--status", "closed", root=tmp_path)
    assert out["done"] == ["K-1"] and out["remaining"] == 1
    assert run("queue-status", root=tmp_path)["remaining"] == 1
    rc, out = run_rc("queue-start", "--count", "3", root=tmp_path)
    assert rc == 2


def test_close_clears_unattended(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    _mark(t, "commit")
    t.cli("close", "--status", "completed")
    assert "unattended" not in t.state()


def test_unattended_check_shape(tmp_path):
    out = run("unattended-check", root=tmp_path)
    assert {"ok", "pwsh", "driver", "driver_version", "reason"} <= set(out)


def test_no_handoff_with_root_sprint_context(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    (tmp_path / "sprint-context.yml").write_text("base_branch: sprint/s1\n", encoding="utf-8")
    to_after_cp2(t)
    assert t.nxt()["action"] != "handoff"


def test_handoff_counts_only_pending_levels(tmp_path):
    t = mk(tmp_path, "--unattended-ok")
    to_after_cp2(t)
    levels = [q for q in t.state()["tramo_queue"] if q["kind"] == "level"]
    assert len(levels) == 3
    tramos = dict(t.state().get("tramos") or {})
    for q in levels[:2]:
        entry = fad_tramo._new_tramo(q["kind"], q.get("repo_id"), q.get("level"))
        entry["status"] = "done"
        tramos[q["tramo"]] = entry
    t.edit_state(tramos=tramos)
    assert t.nxt()["action"] != "handoff"


@pytest.mark.parametrize("pass_handle", [False, True])
def test_new_run_refuses_with_live_driver(tmp_path, pass_handle):
    t, h = _handoff_ticket(tmp_path)
    run_id = t.state()["run_id"]
    _driver_status(h, _iso(timedelta(seconds=30)))
    args = ["start", "--key", KEY, "--config-json", json.dumps(t.cfg), "--restart"]
    if pass_handle:
        args.extend(["--unattended", str(h)])
    rc, out = run_rc(*args, root=tmp_path)
    assert rc == 2 and "still running" in out["error"]
    assert t.state()["run_id"] == run_id
    _driver_status(h, _iso(timedelta(minutes=10)))
    out = run(*args, root=tmp_path)
    assert out["resumed"] is False and out["run_id"] != run_id


def test_refused_resume_keeps_parent_session(tmp_path):
    t, h = _handoff_ticket(tmp_path)
    _driver_status(h, _iso(timedelta(seconds=30)))
    ps = tmp_path / ".fad" / "parent-session.json"
    ps.write_text(json.dumps({"started_at": "x", "dispatches": 7, "session_id": "s"}),
                  encoding="utf-8")
    rc, _ = run_rc("start", "--key", KEY, "--resume", "--config-json", json.dumps(t.cfg),
                   root=tmp_path)
    assert rc == 2
    assert json.loads(ps.read_text(encoding="utf-8"))["dispatches"] == 7


def _fake_launch(monkeypatch, result=4242):
    import fad_unattended
    calls = []
    monkeypatch.setattr(fad_tramo, "DASHBOARD_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(fad_unattended, "check_prereqs", lambda home: {
        "ok": True, "pwsh": "pwsh", "driver": "C:/d/plan-session-driver.ps1",
        "driver_version": "0.3.0", "reason": None})

    def launch(argv, wait=fad_unattended.LAUNCH_WAIT_SECONDS):
        calls.append(argv)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(fad_unattended, "launch_driver", launch)
    return calls


def test_unattended_launch_validates_jira_mcp(tmp_path, monkeypatch):
    calls = _fake_launch(monkeypatch)
    h = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
            root=tmp_path)["handle"]
    out = run("unattended-launch", "--handle", h, root=tmp_path)
    assert out["launched"] is True and out["pid"] == 4242
    assert calls[-1][calls[-1].index("-AllowMcp") + 1] == "Atlassian"
    (tmp_path / "fad.config.yml").write_text(
        "version: 2\nunattended:\n  enabled: true\n  jira_mcp: OtherJira  # x\n", encoding="utf-8")
    rc, out = run_rc("unattended-launch", "--handle", h, root=tmp_path)
    assert rc == 2 and "'OtherJira' is not allowed" in out["error"]
    assert len(calls) == 1
    (tmp_path / "t").mkdir()
    t = mk(tmp_path / "t", "--unattended-ok", "--threshold-json",
           json.dumps({"jira_mcp": "Nope"}))
    to_after_cp2(t)
    th = t.nxt()["handle"]
    rc, out = run_rc("unattended-launch", "--handle", th, root=tmp_path / "t")
    assert rc == 2 and "'Nope' is not allowed" in out["error"]


def test_unattended_launch_failed_driver_is_error(tmp_path, monkeypatch):
    import fad_unattended
    _fake_launch(monkeypatch, fad_unattended.DriverLaunchError("exit code 3"))
    h = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
            root=tmp_path)["handle"]
    rc, out = run_rc("unattended-launch", "--handle", h, root=tmp_path)
    assert rc == 2 and "launch failed" in out["error"] and "exit code 3" in out["error"]


def test_unreadable_step_has_full_shape(tmp_path):
    import fad_unattended
    h = run("unattended-handoff", "--kind", "sprint", "--ref", "S9", "--auto",
            root=tmp_path)["handle"]
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert set(step) == set(fad_unattended._resp("failed", None))
    assert step["action"] == "failed" and step["fingerprint"] is None


def test_queue_clear(tmp_path):
    run("queue-start", "--count", "2", root=tmp_path)
    rc, _ = run_rc("queue-start", "--count", "3", root=tmp_path)
    assert rc == 2
    assert run("queue-clear", root=tmp_path) == {"ok": True}
    assert run("queue-status", root=tmp_path)["remaining"] == 0
    assert run("queue-start", "--count", "3", root=tmp_path)["remaining"] == 3
    assert run("queue-clear", root=tmp_path) == {"ok": True}
    assert run("queue-clear", root=tmp_path) == {"ok": True}  # idempotent


def test_queue_clear_reports_filesystem_error(tmp_path):
    (tmp_path / ".fad" / "queue.json").mkdir(parents=True)
    rc, out = run_rc("queue-clear", root=tmp_path)
    assert rc == 2 and "cannot clear queue" in out["error"]


def _count_handoff(tmp_path, n=2):
    run("queue-start", "--count", str(n), "--auto", root=tmp_path)
    return run("unattended-handoff", "--kind", "count", "--ref", "queue", "--auto",
               root=tmp_path)["handle"]


def test_count_handle_bound_to_queue(tmp_path):  # re-review 1
    h = _count_handoff(tmp_path)
    qid = run("queue-status", root=tmp_path)["queue_id"]
    assert json.loads(Path(h).read_text(encoding="utf-8"))["queue_id"] == qid
    out = run("queue-advance", "--key", "K-1", "--status", "closed", "--handle", h,
              root=tmp_path)
    assert out["done"] == ["K-1"]
    _age_handle(h, 301)
    run("queue-clear", root=tmp_path)
    run("queue-start", "--count", "3", "--auto", root=tmp_path)
    rc, out = run_rc("queue-advance", "--key", "K-2", "--status", "closed", "--handle", h,
                     root=tmp_path)
    assert rc == 2 and "was replaced" in out["error"]
    assert run("queue-status", root=tmp_path)["done"] == []
    step = run("unattended-step", "--handle", h, root=tmp_path)
    assert step["action"] == "failed" and "was replaced" in step["reason"]


def test_queue_clear_and_start_refuse_with_live_driver(tmp_path):  # re-review 1
    h = _count_handoff(tmp_path)
    wd = _driver_status(h, _iso(timedelta(seconds=30)))
    rc, out = run_rc("queue-clear", root=tmp_path)
    assert rc == 2 and str(wd) in out["error"]
    assert run("queue-status", root=tmp_path)["remaining"] == 2
    run("queue-advance", "--key", "K-1", "--status", "closed", "--handle", h, root=tmp_path)
    run("queue-advance", "--key", "K-2", "--status", "closed", "--handle", h, root=tmp_path)
    rc, out = run_rc("queue-start", "--count", "1", root=tmp_path)
    assert rc == 2 and str(wd) in out["error"]
    _driver_status(h, _iso(timedelta(minutes=10)))
    assert run("queue-clear", root=tmp_path) == {"ok": True}
    assert run("queue-start", "--count", "1", root=tmp_path)["remaining"] == 1


@pytest.mark.parametrize("cfg", [
    "unattended: {enabled: true, jira_mcp: OtherJira}\n",
    "unattended: { jira_mcp: 'OtherJira' , enabled: true }  # x\n",
    "unattended:\n  enabled: true\n  jira_mcp: \"OtherJira\"\n",
])
@pytest.mark.parametrize("kind", ["sprint", "count"])
def test_launch_reads_jira_mcp_forms(tmp_path, monkeypatch, cfg, kind):  # re-review 4
    calls = _fake_launch(monkeypatch)
    if kind == "count":
        h = _count_handoff(tmp_path)
    else:
        h = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
                root=tmp_path)["handle"]
    (tmp_path / "fad.config.yml").write_text("version: 2\n" + cfg, encoding="utf-8")
    rc, out = run_rc("unattended-launch", "--handle", h, root=tmp_path)
    assert rc == 2 and "'OtherJira' is not allowed" in out["error"]
    assert calls == []


def test_launch_jira_mcp_flag_wins(tmp_path, monkeypatch):  # re-review 4
    calls = _fake_launch(monkeypatch)
    h = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
            root=tmp_path)["handle"]
    (tmp_path / "fad.config.yml").write_text(
        "version: 2\nunattended: {jira_mcp: OtherJira}\n", encoding="utf-8")
    out = run("unattended-launch", "--handle", h, "--jira-mcp", "Atlassian", root=tmp_path)
    assert out["launched"] is True
    assert calls[-1][calls[-1].index("-AllowMcp") + 1] == "Atlassian"
    rc, out = run_rc("unattended-launch", "--handle", h, "--jira-mcp", "Nope", root=tmp_path)
    assert rc == 2 and "'Nope' is not allowed" in out["error"]


def test_queue_advance_without_handle_refuses_with_live_driver(tmp_path):  # re-review A
    h = _count_handoff(tmp_path)
    wd = _driver_status(h, _iso(timedelta(seconds=30)))
    rc, out = run_rc("queue-advance", "--key", "K-1", "--status", "started", root=tmp_path)
    assert rc == 2 and str(wd) in out["error"]
    assert run("queue-status", root=tmp_path)["current"] is None
    out = run("queue-advance", "--key", "K-1", "--status", "started", "--handle", h,
              root=tmp_path)
    assert out["current"] == "K-1"


def test_failed_count_launch_removes_handle_so_queue_advance_is_not_blocked(tmp_path, monkeypatch):
    import fad_unattended
    _fake_launch(monkeypatch, fad_unattended.DriverLaunchError("exit code 3"))
    run("queue-start", "--count", "2", "--auto", root=tmp_path)
    h = run("unattended-handoff", "--kind", "count", "--ref", "queue", "--auto",
            root=tmp_path)["handle"]
    rc, out = run_rc("unattended-launch", "--handle", h, root=tmp_path)
    assert rc == 2 and "launch failed" in out["error"]
    assert not Path(h).exists()
    rc, _ = run_rc("queue-advance", "--key", "K-9", "--status", "started", root=tmp_path)
    assert rc == 0


def test_dashboard_url_reads_port(tmp_path):
    (tmp_path / ".driver-dashboard.json").write_text('{"port": 8787, "pid": 1}')
    assert fad_tramo._dashboard_url(tmp_path, timeout=0.1) == "http://localhost:8787/"


def test_dashboard_url_none_when_absent(tmp_path):
    assert fad_tramo._dashboard_url(tmp_path, timeout=0.1, poll=0.05) is None


def test_dashboard_url_late_file_during_wait(tmp_path, monkeypatch):
    sleeps = []

    def fake_sleep(seconds):  # the driver writes the file while the poll waits
        sleeps.append(seconds)
        if len(sleeps) == 2:
            (tmp_path / ".driver-dashboard.json").write_text('{"port": 8790, "pid": 1}')

    monkeypatch.setattr(fad_tramo.time, "sleep", fake_sleep)
    assert fad_tramo._dashboard_url(tmp_path, timeout=5, poll=0.05) == "http://localhost:8790/"
    assert len(sleeps) == 2


def test_dashboard_url_unreadable_json_counts_as_absent(tmp_path):
    (tmp_path / ".driver-dashboard.json").write_text("{not json")
    assert fad_tramo._dashboard_url(tmp_path, timeout=0.1, poll=0.05) is None


def test_unattended_launch_outputs_dashboard_url(tmp_path, monkeypatch):
    import fad_unattended
    _fake_launch(monkeypatch)
    wd = tmp_path / "wd"
    wd.mkdir()
    monkeypatch.setattr(fad_unattended, "handle_workdir", lambda path: wd)
    h = run("unattended-handoff", "--kind", "sprint", "--ref", "S1", "--auto",
            root=tmp_path)["handle"]
    out = run("unattended-launch", "--handle", h, root=tmp_path)
    assert out["launched"] is True and out["dashboard_url"] is None
    (wd / ".driver-dashboard.json").write_text('{"port": 8787, "pid": 1}')
    out = run("unattended-launch", "--handle", h, root=tmp_path)
    assert out["launched"] is True and out["dashboard_url"] == "http://localhost:8787/"


def _global_state(root, runs):
    p = root / ".fad" / "state.global.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"runs": runs}), encoding="utf-8")
    return p


def test_close_completes_global_entry_pr_urls(tmp_path):
    t = Ticket(tmp_path)
    t.nxt()
    s = t.state()
    t.edit_state(active_repos=["api", "web"], pr_urls={"web": "u2", "api": "u1"})
    _mark(t, "commit")
    gp = _global_state(tmp_path, [
        {"ticket_key": KEY, "started_at": "old", "pr_url": None},
        {"ticket_key": KEY, "started_at": s["started_at"], "pr_url": None, "pr_urls": None},
        {"ticket_key": "OTHER", "started_at": s["started_at"], "pr_url": None}])
    t.cli("close", "--status", "completed")
    runs = json.loads(gp.read_text(encoding="utf-8"))["runs"]
    assert runs[1]["pr_urls"] == {"web": "u2", "api": "u1"} and runs[1]["pr_url"] == "u1"
    assert runs[0]["pr_url"] is None and "pr_urls" not in runs[0]
    assert runs[2]["pr_url"] is None and "pr_urls" not in runs[2]


def test_close_without_global_entry_logs_and_creates_nothing(tmp_path):
    t = Ticket(tmp_path)
    t.nxt()
    t.edit_state(active_repos=["api", "web"], pr_urls={"web": "u2", "api": "u1"})
    _mark(t, "commit")
    gp = _global_state(tmp_path, [])
    t.cli("close", "--status", "completed")
    assert json.loads(gp.read_text(encoding="utf-8"))["runs"] == []
    assert "global_entry_missing" in (t.folder / "run.log").read_text(encoding="utf-8")


def test_close_with_corrupt_global_state_logs_and_closes(tmp_path):
    t = Ticket(tmp_path)
    t.nxt()
    t.edit_state(active_repos=["api", "web"], pr_urls={"web": "u2", "api": "u1"})
    _mark(t, "commit")
    gp = _global_state(tmp_path, [])
    gp.write_text("{not json", encoding="utf-8")
    out = t.cli("close", "--status", "completed")
    assert out["ok"] is True and out["status"] == "completed"
    assert t.state()["runs"][-1]["status"] == "completed"
    assert gp.read_text(encoding="utf-8") == "{not json"
    assert "global_entry_unreadable" in (t.folder / "run.log").read_text(encoding="utf-8")


# ---------------------------------------------------------- phase marks / close guard

CLOSE_NEXT_BOTH = "invoke the fad-commit skill, then the fad-create-pr skill, then call close again"


def _mark(t, phase):
    extra = ["--jira-status-before", "En curso"] if phase == "commit" else []
    return t.cli("phase-done", "--phase", phase, *extra)


def _pushed(t):
    t.edit_state(active_repos=["api"], push_status={"api": "pushed"})


def test_phase_done_writes_mark(tmp_path):
    t = mk(tmp_path, auto=True)
    assert _mark(t, "commit") == {"ok": True, "phase": "commit", "verified": True}
    mark = json.loads((t.rd / "marks" / "phase-commit.json").read_text(encoding="utf-8"))
    assert mark["phase"] == "commit" and mark["ts"]
    assert mark["verified"] is True and "unverified" not in mark
    assert mark["jira_status_before"] == "En curso"


def P(repo, code):
    return {"repo": repo, "code": code, "detail": "d"}


def fake(monkeypatch, commit=None, pr=None):
    """Replace both fad_closure checks; returns the arguments each one received."""
    calls = {"commit": [], "pr": []}

    def double(kind, answers):
        def check(*args):
            calls[kind].append(args)
            return (answers or {}).get(args[0], ([], []))
        return check

    monkeypatch.setattr(fad_closure, "check_commit", double("commit", commit))
    monkeypatch.setattr(fad_closure, "check_pr", double("pr", pr))
    return calls


def test_phase_done_rejects_missing_fact(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    fake(monkeypatch, commit={"api": ([P("api", "closure_commit_missing")], [])})
    out = _mark(t, "commit")
    assert out["ok"] is False and out["reason"] == "phase_unverified" and out["phase"] == "commit"
    assert out["problems"] == [P("api", "closure_commit_missing")]
    assert out["next"] == ("fix the listed problems with the remaining steps of the fad-commit skill, "
                           "then call phase-done again once; if it is still rejected, continue to close")
    assert not (t.rd / "marks" / "phase-commit.json").exists()
    assert "phase_unverified" in (t.folder / "run.log").read_text(encoding="utf-8")
    assert t.cli("close", "--status", "completed")["missing"] == ["commit", "pr"]


def test_phase_done_rejection_keeps_earlier_mark(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    fake(monkeypatch)
    _mark(t, "commit")
    mark = t.rd / "marks" / "phase-commit.json"
    before = mark.read_text(encoding="utf-8")
    fake(monkeypatch, commit={"api": ([P("api", "closure_commit_missing")], [])})
    assert _mark(t, "commit")["ok"] is False
    assert mark.read_text(encoding="utf-8") == before


def test_phase_done_accepts_unverified(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    fake(monkeypatch, commit={"api": ([], [P("api", "remote_unavailable")])})
    out = _mark(t, "commit")
    assert out["ok"] is True and out["verified"] is False
    assert out["warnings"][0]["code"] == "phase_not_verified"
    assert out["warnings"][0]["tramo"] is None and "remote_unavailable" in out["warnings"][0]["message"]
    mark = json.loads((t.rd / "marks" / "phase-commit.json").read_text(encoding="utf-8"))
    assert mark["verified"] is False and mark["unverified"][0]["code"] == "remote_unavailable"
    assert mark["jira_status_before"] == "En curso"
    assert "phase_not_verified" in (t.folder / "run.log").read_text(encoding="utf-8")


def test_missing_fact_wins_over_unverified(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api", "web"], push_status={"api": "pushed", "web": "pushed"})
    fake(monkeypatch, commit={"api": ([], [P("api", "remote_unavailable")]),
                              "web": ([P("web", "closure_commit_missing")], [])})
    assert _mark(t, "commit")["problems"] == [P("web", "closure_commit_missing")]


@pytest.mark.parametrize("status,flags,pushed", [
    ("pushed", {}, True), ("already_pushed", {}, True), ("deferred_sprint", {}, False),
    (None, {"auto_push_disabled": True}, False), ("pushed", {"auto_push_disabled": True}, False)])
def test_phase_commit_checks_remote_only_when_pushed(tmp_path, monkeypatch, status, flags, pushed):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api"], push_status={"api": status} if status else {},
                 branches={"api": "fix/K"}, effective_base={"api": "develop"}, **flags)
    calls = fake(monkeypatch)
    _mark(t, "commit")
    assert calls["commit"] == [("api", t.api, KEY, "fix/K", "develop", pushed)]


@pytest.mark.parametrize("extra", [[], ["--jira-status-before", "  "]])
def test_phase_commit_requires_jira_status(tmp_path, monkeypatch, extra):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api"])
    fake(monkeypatch, commit={"api": ([P("api", "closure_commit_missing")], [])})
    out = t.cli("phase-done", "--phase", "commit", *extra)
    assert out["ok"] is False
    assert [(p["repo"], p["code"]) for p in out["problems"]] == [
        (None, "jira_status_missing"), ("api", "closure_commit_missing")]


def test_phase_pr_checks_each_repo_url(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    t.edit_state(branches={"api": "fix/K"}, effective_base={"api": "develop"}, pr_urls={"api": "u1"})
    calls = fake(monkeypatch, pr={"api": ([P("api", "pr_missing")], [])})
    out = _mark(t, "pr")
    assert calls["pr"] == [("api", t.api, "fix/K", "develop", "u1")]
    assert out["ok"] is False and "fad-create-pr" in out["next"]


@pytest.mark.parametrize("flag", ["auto_pr_disabled", "auto_push_disabled", "sprint_skip_pr"])
def test_phase_pr_not_checked_when_no_pr_expected(tmp_path, monkeypatch, flag):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    t.edit_state(**{flag: True})
    calls = fake(monkeypatch)
    assert _mark(t, "pr") == {"ok": True, "phase": "pr", "verified": True} and calls["pr"] == []


def test_phase_done_dry_run_checks_nothing(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True, dry_run=True)
    t.edit_state(active_repos=["api"])
    calls = fake(monkeypatch)
    assert t.cli("phase-done", "--phase", "commit") == {"ok": True, "phase": "commit", "verified": True}
    assert calls["commit"] == []
    mark = json.loads((t.rd / "marks" / "phase-commit.json").read_text(encoding="utf-8"))
    assert "jira_status_before" not in mark


def test_close_without_commit_mark_is_rejected_then_closes_incomplete(tmp_path):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    out = t.cli("close", "--status", "completed")
    assert out == {"ok": False, "reason": "missing_phase", "missing": ["commit", "pr"],
                   "attempt": 1, "next": CLOSE_NEXT_BOTH}
    assert t.state()["runs"][-1]["status"] == "active"
    assert t.cli("close", "--status", "completed")["attempt"] == 2
    out = t.cli("close", "--status", "completed")
    assert out["ok"] is True and out["closure_incomplete"] == ["commit", "pr"]
    st = t.state()
    assert st["runs"][-1]["status"] == "completed"
    assert st["closure_incomplete"] == ["commit", "pr"]
    log = (t.folder / "run.log").read_text(encoding="utf-8")
    assert "close_rejected_missing_phase" in log and "closure_incomplete" in log


def test_close_missing_only_pr_names_create_pr(tmp_path):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    _mark(t, "commit")
    out = t.cli("close", "--status", "completed")
    assert out["missing"] == ["pr"]
    assert out["next"] == "invoke the fad-create-pr skill, then call close again"


def test_close_expects_pr_when_push_status_already_pushed(tmp_path):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api"], push_status={"api": "already_pushed"})
    _mark(t, "commit")
    out = t.cli("close", "--status", "completed")
    assert out["missing"] == ["pr"]


def test_close_with_both_marks_closes_first_time(tmp_path):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    _mark(t, "commit")
    _mark(t, "pr")
    out = t.cli("close", "--status", "completed")
    assert out == {"ok": True, "status": "completed"}
    assert "closure_incomplete" not in t.state()


def test_close_does_not_expect_pr_without_auto(tmp_path):
    t = mk(tmp_path)
    _pushed(t)
    out = t.cli("close", "--status", "completed")
    assert out["missing"] == ["commit"]
    assert out["next"] == "invoke the fad-commit skill, then call close again"
    _mark(t, "commit")
    assert t.cli("close", "--status", "completed")["ok"] is True


@pytest.mark.parametrize("flag", ["auto_pr_disabled", "auto_push_disabled", "sprint_skip_pr"])
def test_close_does_not_expect_pr_when_disabled_or_skipped(tmp_path, flag):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    t.edit_state(**{flag: True})
    assert t.cli("close", "--status", "completed")["missing"] == ["commit"]
    _mark(t, "commit")
    assert t.cli("close", "--status", "completed")["ok"] is True


def test_close_does_not_expect_pr_with_sprint_skip_pr(tmp_path):
    t = mk(tmp_path, auto=True)
    _pushed(t)
    t.edit_state(sprint_skip_pr=True)
    _mark(t, "commit")
    assert t.cli("close", "--status", "completed") == {"ok": True, "status": "completed"}


def test_close_dry_run_is_not_checked(tmp_path):
    t = mk(tmp_path, auto=True, dry_run=True)
    assert t.cli("close", "--status", "completed")["ok"] is True


def test_close_aborted_is_not_checked(tmp_path):
    t = mk(tmp_path, auto=True)
    assert t.cli("close", "--status", "aborted")["ok"] is True


def test_close_incomplete_copied_to_global_entry(tmp_path):
    t = mk(tmp_path, auto=True)
    s = t.state()
    gp = _global_state(tmp_path, [{"ticket_key": KEY, "started_at": s["started_at"],
                                   "pr_url": None, "pr_urls": None}])
    for _ in range(2):
        t.cli("close", "--status", "completed")
    assert t.cli("close", "--status", "completed")["closure_incomplete"] == ["commit"]
    entry = json.loads(gp.read_text(encoding="utf-8"))["runs"][0]
    assert entry["closure_incomplete"] == ["commit"]


def test_partial_approval_checks_only_approved_repos(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api", "web"], approved_repos=["api"],
                 push_status={"api": "pushed"})
    calls = fake(monkeypatch)
    _mark(t, "commit")
    _mark(t, "pr")
    assert [c[0] for c in calls["commit"]] == ["api"]
    assert [c[0] for c in calls["pr"]] == ["api"]
    assert t.cli("close", "--status", "completed") == {"ok": True, "status": "completed"}


def test_repo_without_push_status_still_expects_pr(tmp_path, monkeypatch):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api", "web"], push_status={"api": "pushed"})
    calls = fake(monkeypatch)
    _mark(t, "commit")
    assert t.cli("close", "--status", "completed")["missing"] == ["pr"]
    _mark(t, "pr")
    assert [c[0] for c in calls["pr"]] == ["api", "web"]


@pytest.mark.parametrize("auto,flags,on_remote", [
    (True, {}, True), (True, {"sprint_deferred_push": True}, False), (False, {}, False)])
def test_missing_push_status_checks_remote_only_in_auto(tmp_path, monkeypatch, auto, flags,
                                                        on_remote):
    t = mk(tmp_path, auto=auto)
    t.edit_state(active_repos=["api"], push_status={}, **flags)
    calls = fake(monkeypatch)
    _mark(t, "commit")
    assert [c[-1] for c in calls["commit"]] == [on_remote]
    _mark(t, "pr")
    assert len(calls["pr"]) == (1 if on_remote else 0)


@pytest.mark.parametrize("status", ["failed", "diverged"])
def test_failed_push_status_expects_no_pr_and_checks_the_remote(tmp_path, monkeypatch, status):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api", "web"], push_status={"api": status})
    calls = fake(monkeypatch)
    # Confirmed on the remote after the failure (pushed by hand): accepted.
    assert _mark(t, "commit") == {"ok": True, "phase": "commit", "verified": True}
    assert [(c[0], c[-1]) for c in calls["commit"]] == [("api", True), ("web", True)]
    assert _mark(t, "pr")["ok"] is True and calls["pr"] == []
    assert t.cli("close", "--status", "completed") == {"ok": True, "status": "completed"}


@pytest.mark.parametrize("status", ["failed", "diverged"])
def test_failed_push_that_cannot_be_confirmed_is_a_problem(tmp_path, monkeypatch, status):
    t = mk(tmp_path, auto=True)
    t.edit_state(active_repos=["api"], push_status={"api": status})
    fake(monkeypatch, commit={"api": ([], [P("api", "remote_sha_unknown")])})
    out = _mark(t, "commit")
    assert out["ok"] is False and out["problems"] == [P("api", "remote_sha_unknown")]
    assert not (t.rd / "marks" / "phase-commit.json").exists()
    assert t.cli("close", "--status", "completed")["missing"] == ["commit"]


def test_unpushed_branch_without_push_status_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    t = mk(tmp_path, auto=True)
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(work, "checkout", "-q", "-b", "develop")
    commit(str(work), "base.txt")
    git(work, "push", "-q", "origin", "develop")
    git(work, "checkout", "-q", "-b", "fix/K-1")
    commit(str(work), "task.txt")
    closure(work, KEY)
    t.edit_state(active_repos=["api"], repo_worktrees={"api": str(work)},
                 branches={"api": "fix/K-1"}, effective_base={"api": "develop"})
    out = _mark(t, "commit")
    assert out["ok"] is False and [p["code"] for p in out["problems"]] == ["branch_not_on_remote"]
    push(work)
    assert _mark(t, "commit") == {"ok": True, "phase": "commit", "verified": True}


def test_queue_advance_closed_refuses_unclosed_run(tmp_path):
    t = mk(tmp_path)
    run("queue-start", "--count", "2", root=tmp_path)
    run("queue-advance", "--key", KEY, "--status", "started", root=tmp_path)
    rc, out = run_rc("queue-advance", "--key", KEY, "--status", "closed", root=tmp_path)
    assert rc == 2 and f"ticket {KEY} was not closed: call close first" in out["error"]
    t.cli("close", "--status", "aborted")
    assert run("queue-advance", "--key", KEY, "--status", "closed", root=tmp_path)["done"] == [KEY]


def test_queue_advance_closed_allows_ticket_without_state(tmp_path):
    run("queue-start", "--count", "2", root=tmp_path)
    out = run("queue-advance", "--key", "K-1", "--status", "closed", root=tmp_path)
    assert out["done"] == ["K-1"]
