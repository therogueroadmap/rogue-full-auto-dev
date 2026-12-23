import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import fad_unattended as fu  # noqa: E402

H = Path("D:/x/.fad/unattended/h.json")


def _state(**kw):
    s = {
        "ticket_key": "K-1", "current_phase": "tramo-level-api-0", "runs": [{"status": "active"}],
        "checkpoints": {"spec": None, "plan": None, "diff": None}, "pending_decision": None,
        "repos": [{"id": "api", "path": "D:/r/api"}, {"id": "web", "path": "D:/r/web"}],
        "repo_worktrees": {"web": "D:/wt/web"}, "active_repos": ["api", "web"],
        "tramos": {"spec": {"status": "done", "attempts": []},
                   "level-api-0": {"status": "pending", "attempts": []}},
        "last_error": None, "pr_url": None,
    }
    s.update(kw)
    return s


def _handle(mode="full", auto=True):
    return {"id": "ticket-K-1-x", "kind": "ticket", "ref": "K-1", "mode": mode, "auto": auto}


def _step(state, **hk):
    return fu.ticket_step(state, _handle(**hk), H, Path("D:/x"))


def test_find_driver_reads_installed_plugins(tmp_path):
    inst = tmp_path / "inst"
    (inst / "scripts").mkdir(parents=True)
    ps1 = inst / "scripts" / "plan-session-driver.ps1"
    ps1.write_text("x")
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"plugins": {fu.DRIVER_KEY: [{"scope": "user", "installPath": str(inst), "version": "0.3.1"}]}}))
    assert fu.find_driver(tmp_path) == (ps1, "0.3.1")
    assert fu.find_driver(tmp_path / "nothing") == (None, None)


def _install(tmp_path, version):
    inst = tmp_path / "inst"
    (inst / "scripts").mkdir(parents=True, exist_ok=True)
    (inst / "scripts" / "plan-session-driver.ps1").write_text("x")
    (tmp_path / "plugins").mkdir(exist_ok=True)
    (tmp_path / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"plugins": {fu.DRIVER_KEY: [{"scope": "user", "installPath": str(inst), "version": version}]}}))


def test_check_prereqs_reasons(tmp_path, monkeypatch):
    monkeypatch.setattr(fu.shutil, "which", lambda n: None)
    assert fu.check_prereqs(tmp_path)["reason"] == "pwsh not found"
    monkeypatch.setattr(fu.shutil, "which", lambda n: "C:/pwsh.exe")
    r = fu.check_prereqs(tmp_path)
    assert r["ok"] is False and r["reason"] == "multisession-dev-plugin not installed"
    _install(tmp_path, "0.2.2")
    assert fu.check_prereqs(tmp_path)["reason"] == "driver 0.3.0 or later required"
    _install(tmp_path, "0.3.1")
    r = fu.check_prereqs(tmp_path)
    assert r["ok"] is True and r["pwsh"] == "C:/pwsh.exe" and r["driver_version"] == "0.3.1"
    assert r["reason"] is None


def test_new_handle_and_read(tmp_path):
    p = fu.new_handle(tmp_path, "ticket", "PROJ-1", "until_cp3", True)
    assert p.parent == tmp_path / ".fad" / "unattended"
    assert p.name.startswith("ticket-PROJ-1-") and p.suffix == ".json"
    h = fu.read_handle(p)
    assert h["kind"] == "ticket" and h["ref"] == "PROJ-1" and h["mode"] == "until_cp3"
    assert h["auto"] is True and h["count_total"] is None and h["id"] == p.stem
    assert fu.handle_workdir(p) == p.with_suffix("")
    try:
        fu.read_handle(tmp_path / "nope.json")
        assert False
    except ValueError as e:
        assert "nope.json" in str(e)


def test_ticket_step_launch_prompt_and_dirs(tmp_path):
    r = _step(_state())
    assert r["action"] == "launch" and r["effort"] == "medium"
    assert r["prompt"] == '/rogue-full-auto-dev:fad-next-ticket --ticket K-1 --resume --unattended "%s" --auto' % H
    assert r["add_dirs"] == ["D:/r/api", "D:/wt/web"]
    assert any(p.endswith("state.json") for p in r["watch_paths"])
    assert any(p.endswith("run.log") for p in r["watch_paths"])
    assert any(p.endswith(".controller-state.json") for p in r["watch_paths"])
    assert r["progress"] == {"label": "K-1 · tramo-level-api-0", "done": 1, "total": 2}
    assert len(r["fingerprint"]) == 64


def test_prompt_keeps_quotes_with_spaces_in_path():
    H2 = Path("C:/a b/handle.json")
    prompt = fu.ticket_step(_state(), _handle(), H2, Path("D:/x"))["prompt"]
    assert prompt.startswith("/rogue-full-auto-dev:fad-next-ticket ")
    assert '--unattended "%s"' % H2 in prompt


def test_ticket_step_progress_counts_queue_without_duplicates():
    s = _state(tramos={"spec": {"status": "done"}, "plan": {"status": "done"}},
               tramo_queue=[{"tramo": "level-api-0"}, {"tramo": "level-api-1"},
                            {"tramo": "repo-review-api"}, {"tramo": "closure"}])
    assert _step(s)["progress"]["total"] == 6 and _step(s)["progress"]["done"] == 2
    s["tramos"]["level-api-0"] = {"status": "dispatched"}
    p = _step(s)["progress"]
    assert p["total"] == 6 and p["label"] == "K-1 \u00b7 level-api-0"


def test_ticket_step_progress_label_first_dispatched_in_queue_order():
    s = _state(tramos={"level-api-1": {"status": "dispatched"}, "level-api-0": {"status": "dispatched"}},
               tramo_queue=[{"tramo": "level-api-0"}, {"tramo": "level-api-1"}])
    assert _step(s)["progress"]["label"] == "K-1 \u00b7 level-api-0"
    s = _state(tramos={"extra": {"status": "dispatched"}, "level-api-1": {"status": "dispatched"}},
               tramo_queue=[{"tramo": "level-api-0"}, {"tramo": "level-api-1"}])
    assert _step(s)["progress"]["label"] == "K-1 \u00b7 level-api-1"


def test_ticket_step_progress_without_queue():
    for extra in ({}, {"tramo_queue": None}):
        s = _state(**extra)
        p = _step(s)["progress"]
        assert p["total"] == len(s["tramos"]) and p["label"] == "K-1 \u00b7 tramo-level-api-0"


def test_ticket_step_summary_with_jira_status():
    done = [{"status": "completed"}]
    r = _step(_state(runs=done, pr_url="http://pr/1", jira_status="EN REVISION"))
    assert r["summary"] == "PR http://pr/1 \u00b7 Jira EN REVISION"
    assert _step(_state(runs=done, pr_url="http://pr/1"))["summary"] == "PR http://pr/1"
    assert _step(_state(runs=done, jira_status="EN REVISION"))["summary"] == "Jira EN REVISION"
    assert _step(_state(runs=done))["summary"] is None


def test_repo_dirs_only_active_repos():
    assert _step(_state(active_repos=["api"]))["add_dirs"] == ["D:/r/api"]
    assert _step(_state(active_repos=[]))["add_dirs"] == ["D:/r/api", "D:/wt/web"]
    s = _state()
    del s["active_repos"]
    assert _step(s)["add_dirs"] == ["D:/r/api", "D:/wt/web"]


def test_ticket_step_cp3_until_cp3_awaits():
    r = _step(_state(current_phase="checkpoint-diff"), mode="until_cp3")
    assert r["action"] == "await" and r["reason"] == "cp3"
    assert r["resume_command"] == "/rogue-full-auto-dev:fad-next-ticket --ticket K-1 --resume --auto"
    r = _step(_state(current_phase="checkpoint-diff"), mode="until_cp3", auto=False)
    assert r["resume_command"] == "/rogue-full-auto-dev:fad-next-ticket --ticket K-1 --resume"


def test_ticket_step_cp3_full_launches():
    assert _step(_state(current_phase="checkpoint-diff"), mode="full")["action"] == "launch"


def test_ticket_step_cp3_already_approved_launches():
    s = _state(current_phase="checkpoint-diff")
    s["checkpoints"]["diff"] = {"result": "approved"}
    assert _step(s, mode="until_cp3")["action"] == "launch"


def test_ticket_step_pending_decision_awaits():
    r = _step(_state(pending_decision={"question": "retry?"}))
    assert r["action"] == "await" and r["reason"] == "decision: retry?"


def test_ticket_step_done_and_failed():
    r = _step(_state(runs=[{"status": "completed"}], pr_url="http://pr/1"))
    assert r["action"] == "done" and r["summary"] == "PR http://pr/1"
    assert _step(_state(current_phase="completed_dry_run"))["action"] == "done"
    r = _step(_state(current_phase="rejected_at_cp3"))
    assert r["action"] == "failed" and r["reason"] == "rejected_at_cp3"
    r = _step(_state(runs=[{"status": "aborted"}], last_error="boom"))
    assert r["action"] == "failed" and r["reason"] == "boom"


def test_fingerprint_changes_with_progress():
    a, b = _state(), _state()
    assert fu.ticket_fingerprint(a) == fu.ticket_fingerprint(b)
    b["tramos"]["level-api-0"]["attempts"].append({})
    assert fu.ticket_fingerprint(a) != fu.ticket_fingerprint(b)
    c = _state()
    c["checkpoints"]["diff"] = {"result": "approved"}
    assert fu.ticket_fingerprint(a) != fu.ticket_fingerprint(c)


def test_sprint_step_phases():
    h = dict(_handle(), kind="sprint", ref="S1")
    f = lambda s: fu.sprint_step(s, h, H, Path("D:/x"))  # noqa: E731
    assert f({"current_phase": "sprint_completed"})["action"] == "done"
    r = f({"current_phase": "paused_parent_context"})
    assert r["action"] == "launch"
    assert r["prompt"] == '/rogue-full-auto-dev:fad-sprint --resume --auto --unattended "%s"' % H
    assert f({"current_phase": "paused_token_budget"})["action"] == "await"
    assert f({"current_phase": "paused_token_budget"})["resume_command"] == "/rogue-full-auto-dev:fad-sprint --resume"
    assert f({"current_phase": "x", "pending_decision": {"question": "q"}})["action"] == "await"


def test_count_step():
    h = dict(_handle(), kind="count", ref="3", count_total=3)
    f = lambda q, s: fu.count_step(q, s, h, H, Path("D:/x"))  # noqa: E731
    r = f({"remaining": 0, "done": ["K-0"], "current": "K-1"}, _state(runs=[{"status": "completed"}]))
    assert r["action"] == "done" and "K-0" in r["summary"] and "K-1" in r["summary"]
    assert f({"remaining": 0, "done": [], "current": None}, None)["action"] == "done"
    r = f({"remaining": 2, "done": [], "current": "K-1"}, _state(current_phase="failed"))
    assert r["action"] == "failed" and r["reason"].startswith("K-1")
    r = f({"remaining": 2, "done": [], "current": "K-1"}, _state(pending_decision={"question": "q"}))
    assert r["action"] == "await"
    r = f({"remaining": 2, "done": [], "current": None}, None)
    assert r["action"] == "launch"
    assert r["prompt"] == '/rogue-full-auto-dev:fad-next-ticket --count 2 --resume --unattended "%s" --auto' % H


def test_driver_argv_quotes_paths_with_spaces(tmp_path):
    pre = {"pwsh": "pwsh", "driver": "C:/d/plan-session-driver.ps1"}
    argv = fu.driver_argv(pre, Path("D:/x y/Example Project"), Path("D:/x y/Example Project/.fad/unattended/h.json"),
                          Path("D:/p/full.json"), "Atlassian")
    assert argv[:3] == ["pwsh", "-NoProfile", "-File"]
    cmd = argv[argv.index("-StepCommand") + 1]
    assert '--project-root "%s"' % str(Path("D:/x y/Example Project")) in cmd
    assert cmd.startswith('python "')
    assert argv[argv.index("-AllowMcp") + 1] == "Atlassian"
    assert argv[argv.index("-StepWorkDir") + 1].endswith("h")


def test_ticket_step_blocked_or_failed_tramo_is_failed():
    for st in ("blocked", "failed"):
        s = _state()
        s["tramos"]["level-api-0"] = {"status": st, "reason": "verify_red", "attempts": []}
        r = _step(s)
        assert r["action"] == "failed", st
        assert r["reason"] == "level-api-0: verify_red"
    s = _state(pending_decision={"question": "retry?"})
    s["tramos"]["level-api-0"] = {"status": "blocked", "reason": "x", "attempts": []}
    assert _step(s)["action"] == "await"  # a recorded decision comes first


def test_count_step_blocked_current_ticket_fails():
    h = dict(_handle(), kind="count", ref="3", count_total=3)
    s = _state()
    s["tramos"]["level-api-0"] = {"status": "blocked", "reason": "review_missing", "attempts": []}
    r = fu.count_step({"remaining": 2, "done": [], "current": "K-1"}, s, h, H, Path("D:/x"))
    assert r["action"] == "failed" and r["reason"] == "K-1: level-api-0: review_missing"


def test_sprint_step_watches_state_log_and_current_level_runs():
    h = dict(_handle(), kind="sprint", ref="S1")
    root = Path("D:/x")
    sprint = {"current_phase": "EXECUTE_LEVELS",
              "levels": {"0": {"tickets": ["A-1"], "status": "completed"},
                         "1": {"tickets": ["B-1", "B-2"], "status": "in_progress"},
                         "2": {"tickets": ["C-1"], "status": "pending"}}}
    r = fu.sprint_step(sprint, h, H, root)
    sdir = root / ".fad" / "sprints" / "S1"
    runs = root / ".fad" / "runs"
    assert r["watch_paths"] == [str(sdir / "sprint-state.json"), str(sdir / "sprint.log"),
                                str(runs / "B-1" / "state.json"), str(runs / "B-2" / "state.json")]
    sprint["levels"]["1"]["status"] = "pending"  # nothing in progress: first not completed
    assert str(runs / "B-1" / "state.json") in fu.sprint_step(sprint, h, H, root)["watch_paths"]


# On Windows run the launched python without a console so pytest pops no windows.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else None


def test_launch_driver_exit_inside_window_raises():
    import pytest
    with pytest.raises(fu.DriverLaunchError, match="exit code 3"):
        fu.launch_driver([sys.executable, "-c", "import sys; sys.exit(3)"], wait=30,
                         creationflags=_NO_WINDOW)


def test_launch_driver_still_running_returns_pid():
    import os
    import signal
    pid = fu.launch_driver([sys.executable, "-c", "import time; time.sleep(30)"], wait=0.5,
                           creationflags=_NO_WINDOW)
    try:
        assert isinstance(pid, int) and pid > 0
    finally:
        os.kill(pid, signal.SIGTERM)


def test_count_step_label_includes_sub_step_when_ticket_in_progress():
    h = dict(_handle(), kind="count", ref="3", count_total=3)
    q = {"remaining": 2, "done": ["K-0"], "current": "K-1"}
    r = fu.count_step(q, _state(), h, H, Path("D:/x"))
    sub = fu.ticket_step(_state(), h, H, Path("D:/x"))
    assert sub["progress"]["label"]
    assert r["progress"]["label"] == "count · 1/3 · " + sub["progress"]["label"]
    assert r["progress"]["done"] == 1 and r["progress"]["total"] == 3


def test_count_step_label_without_sub_step_is_unchanged():
    h = dict(_handle(), kind="count", ref="3", count_total=3)
    r = fu.count_step({"remaining": 2, "done": ["K-0"], "current": None}, None, h, H, Path("D:/x"))
    assert r["progress"]["label"] == "count · 1/3"


def test_summary_uses_pr_urls_in_active_repo_order():
    s = _state(runs=[{"status": "completed"}], active_repos=["api", "web"],
               pr_urls={"web": "http://pr/2", "api": "http://pr/1"}, jira_status="EN REVISION")
    assert _step(s)["summary"] == "PR http://pr/1, http://pr/2 · Jira EN REVISION"


def test_summary_falls_back_to_pr_url():
    s = _state(runs=[{"status": "completed"}], pr_url="http://pr/1")
    assert _step(s)["summary"] == "PR http://pr/1"


def test_step_extras_title_branch_cost_bases():
    s = _state(branch_name="fix/PROJ-1", ticket_key="PROJ-1", active_repos=["api"],
               repos=[{"id": "api", "path": "D:\\r\\api"}], effective_base={"api": "release"},
               tramos={"spec": {"status": "done", "attempts": [{"cost_usd": 1.5}, {"cost_usd": None}]},
                       "plan": {"status": "done", "attempts": [{"cost_usd": 2.25}]}})
    r = _step(s, mode="until_cp3")
    assert r["title"] == "FAD · PROJ-1 · until CP3"
    assert r["branch"] == "fix/PROJ-1"
    assert r["cost_usd"] == 3.75
    assert r["git_bases"] == {"D:\\r\\api": "release"}
    assert set(r["git_bases"]) == set(r["add_dirs"])


def test_step_extras_omits_cost_without_costs():
    assert "cost_usd" not in _step(_state(tramos={"spec": {"status": "dispatched"}}))


def test_count_step_between_tickets_has_only_title():
    h = dict(_handle(), kind="count", ref="3", count_total=2)
    q = {"remaining": 1, "done": ["K-0"], "current": None}
    r = fu.count_step(q, None, h, H, Path("D:/x"))
    assert r["title"].startswith("FAD · queue 1/2")
    assert not {"branch", "cost_usd", "git_bases"} & set(r)


def test_count_step_in_progress_ticket_extras_with_queue_title():
    h = dict(_handle(), kind="count", ref="3", count_total=2)
    q = {"remaining": 1, "done": ["K-0"], "current": "K-1"}
    r = fu.count_step(q, _state(branch_name="b/1"), h, H, Path("D:/x"))
    assert r["title"] == "FAD · queue 1/2 · K-1"
    assert r["branch"] == "b/1"


def test_sprint_step_title():
    h = dict(_handle(), kind="sprint", ref="S-9")
    r = fu.sprint_step({"current_phase": "x", "levels": {}}, h, H, Path("D:/x"))
    assert r["title"] == "FAD · sprint S-9"


def test_count_step_mid_queue_sends_active_repo_dirs_and_bases(tmp_path):
    h = dict(_handle(), kind="count", ref="3", count_total=3)
    q = {"remaining": 2, "done": [], "current": "K-1"}
    s = _state(active_repos=["api"], repos=[{"id": "api", "path": "D:/r/api"}, {"id": "web", "path": "D:/r/web"}],
               repo_worktrees={}, effective_base={"api": "develop"})
    out = fu.count_step(q, s, h, H, tmp_path)
    assert out["add_dirs"] == ["D:/r/api"]
    assert out["git_bases"] == {"D:/r/api": "develop"}


def test_count_step_without_current_ticket_sends_no_dirs(tmp_path):
    h = dict(_handle(), kind="count", ref="3", count_total=2)
    out = fu.count_step({"done": [], "current": None, "remaining": 2}, None, h, H, tmp_path)
    assert out["add_dirs"] == [] and "git_bases" not in out


def test_ticket_step_done_summary_shows_incomplete_closure():
    s = _state(runs=[{"status": "completed"}], pr_urls={"api": "https://x/pull/1"},
               jira_status="EN REVISION", closure_incomplete=["pr"])
    assert _step(s)["summary"] == "PR https://x/pull/1 · Jira EN REVISION · incomplete closure: pr"


def test_count_step_done_summary_lists_incomplete_tickets(tmp_path):
    h = dict(_handle(), kind="count", ref="3", count_total=2)
    run = tmp_path / ".fad" / "runs" / "K-2"
    run.mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"closure_incomplete": ["commit", "pr"]}), encoding="utf-8")
    (tmp_path / ".fad" / "runs" / "K-1").mkdir()
    (tmp_path / ".fad" / "runs" / "K-1" / "state.json").write_text("{not json", encoding="utf-8")
    out = fu.count_step({"done": ["K-1", "K-2", "K-3"], "current": None, "remaining": 0}, None, h, H, tmp_path)
    assert out["summary"] == "closed: K-1, K-2, K-3 · incomplete closure: K-2 (commit, pr)"
