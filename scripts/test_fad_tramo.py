import argparse
import inspect
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_fs  # noqa: E402
import fad_tramo  # noqa: E402

WEB = "D:\\My Projects\\p\\web"
API = "D:\\My Projects\\p\\api"
CFG = {"repos": [{"id": "web", "path": WEB, "role": "frontend"},
                 {"id": "api", "path": API, "role": "backend"}],
       "tramos": {"level": {"model": "haiku", "effort": "low"}}, "verify_retry": 2}


def run_rc(*args, root):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fad_tramo.main([*args, "--project-root", str(root)])
    return rc, json.loads(buf.getvalue())


def run(*args, root):
    rc, out = run_rc(*args, root=root)
    assert rc == 0, out
    return out


def start(root, *extra, key="K-1"):
    return run("start", "--key", key, "--config-json", json.dumps(CFG), *extra, root=root)


def folder(root, key="K-1"):
    return Path(root) / ".fad" / "runs" / key


def load(root, key="K-1"):
    return json.loads((folder(root, key) / "state.json").read_text(encoding="utf-8"))


def test_start_creates_run_and_state(tmp_path):
    out = run("start", "--key", "K-1", "--config-json", json.dumps(CFG), root=tmp_path)
    assert re.fullmatch(r"\d{8}T\d{6}Z-1", out["run_id"]) and out["resumed"] is False
    s = load(tmp_path, "K-1")
    assert s["tramos_config"]["level"] == {"model": "haiku", "effort": "low"}
    assert s["tramos_config"]["spec"] == {"model": "opus", "effort": "medium"}
    assert s["tramos_config"]["parent_context_limit"] is None
    assert "phase_tokens" not in s and "adapter_done" not in s and s["task_commits"] == {}
    assert s["wall_seconds"] == 0
    assert s["repos"][0]["path"] == WEB
    assert s["runs"][0]["status"] == "active"
    rd = fad_tramo.run_dir(folder(tmp_path), out["run_id"])
    assert all((rd / d).is_dir() for d in ("marks", "reports", "feedback"))
    assert (tmp_path / ".fad" / "parent-session.json").exists()


def test_new_run_archives_previous_artifacts(tmp_path):
    r1 = start(tmp_path)["run_id"]
    (folder(tmp_path) / "spec.md").write_text("old spec", encoding="utf-8")
    out = start(tmp_path, "--restart")
    assert out["run_id"].endswith("-2") and out["resumed"] is False
    assert (folder(tmp_path) / "spec.md").exists()
    arch = folder(tmp_path) / "runs" / r1 / "artifacts" / "spec.md"
    assert arch.read_text(encoding="utf-8") == "old spec"
    s = load(tmp_path)
    assert [r["status"] for r in s["runs"]] == ["superseded", "active"]
    assert s["run_id"] == out["run_id"]


def test_new_run_over_legacy_state_archives_to_legacy_dir(tmp_path):
    f = folder(tmp_path)
    f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"ticket_key": "K-1"}), encoding="utf-8")
    (f / "plan.md").write_text("p", encoding="utf-8")
    start(tmp_path, "--restart")
    legacy = [d for d in (f / "runs").iterdir() if d.name.startswith("legacy-")]
    assert len(legacy) == 1 and (legacy[0] / "artifacts" / "plan.md").exists()


def test_start_over_active_run_is_refused_without_writing(tmp_path):
    r1 = start(tmp_path)["run_id"]
    before = (folder(tmp_path) / "state.json").read_bytes()
    ps = (tmp_path / ".fad" / "parent-session.json").read_bytes()
    rc, out = run_rc("start", "--key", "K-1", "--config-json", json.dumps(CFG), root=tmp_path)
    assert rc == 2 and out["code"] == "run_active" and out["run_id"] == r1
    assert "current_phase" in out and "sprint_context_file" in out
    assert (folder(tmp_path) / "state.json").read_bytes() == before
    assert (tmp_path / ".fad" / "parent-session.json").read_bytes() == ps


def test_restart_archives_active_run(tmp_path):
    r1 = start(tmp_path)["run_id"]
    (folder(tmp_path) / "spec.md").write_text("old spec", encoding="utf-8")
    out = start(tmp_path, "--restart")
    assert out["run_id"].endswith("-2") and out["resumed"] is False
    arch = folder(tmp_path) / "runs" / r1 / "artifacts" / "spec.md"
    assert arch.read_text(encoding="utf-8") == "old spec"
    assert [r["status"] for r in load(tmp_path)["runs"]] == ["superseded", "active"]


def test_restart_with_resume_is_error(tmp_path):
    start(tmp_path)
    rc, out = run_rc("start", "--key", "K-1", "--config-json", json.dumps(CFG),
                     "--restart", "--resume", root=tmp_path)
    assert rc == 2 and "mutually exclusive" in out["error"]


def test_start_after_completed_dry_run_creates_new_run(tmp_path):
    start(tmp_path)
    s = load(tmp_path)
    s["runs"][-1]["status"] = "completed_dry_run"
    (folder(tmp_path) / "state.json").write_text(json.dumps(s), encoding="utf-8")
    out = start(tmp_path)
    assert out["resumed"] is False and out["run_id"].endswith("-2")


def test_start_over_legacy_incomplete_state_is_run_active(tmp_path):
    f = folder(tmp_path)
    f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"ticket_key": "K-1"}), encoding="utf-8")
    rc, out = run_rc("start", "--key", "K-1", "--config-json", json.dumps(CFG), root=tmp_path)
    assert rc == 2 and out["code"] == "run_active"
    start(tmp_path, "--restart")
    assert [d for d in (f / "runs").iterdir() if d.name.startswith("legacy-")]


def test_superseded_run_keeps_cost(tmp_path):
    start(tmp_path)
    s = load(tmp_path)
    s["cost_usd"] = 1.5
    s["cost_source"] = "transcript"
    (folder(tmp_path) / "state.json").write_text(json.dumps(s), encoding="utf-8")
    start(tmp_path, "--restart")
    r0 = load(tmp_path)["runs"][0]
    assert r0["cost_usd"] == 1.5 and r0["cost_source"] == "transcript"


def test_resume_returns_active_run(tmp_path):
    r1 = start(tmp_path)["run_id"]
    (tmp_path / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 7, "session_id": "s"}), encoding="utf-8")
    out = start(tmp_path, "--resume")
    assert out == {"run_id": r1, "resumed": True}
    ps = json.loads((tmp_path / ".fad" / "parent-session.json").read_text(encoding="utf-8"))
    assert ps["dispatches"] == 0


def test_resume_on_legacy_state_blocks(tmp_path):
    f = folder(tmp_path)
    f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"ticket_key": "K-1"}), encoding="utf-8")
    out = start(tmp_path, "--resume")
    assert out == {"action": "stop", "status": "BLOCKED",
                   "reason": "state from previous FAD version; rerun without --resume"}


def test_session_reset(tmp_path):
    assert run("session-reset", root=tmp_path) == {"ok": True}
    ps = json.loads((tmp_path / ".fad" / "parent-session.json").read_text(encoding="utf-8"))
    assert ps["dispatches"] == 0


def test_windows_paths_survive_start(tmp_path):
    wt = {"web": "D:\\My Projects\\p\\web-wt"}
    start(tmp_path, "--repo-worktrees-json", json.dumps(wt))
    s = load(tmp_path)
    assert s["repo_worktrees"] == wt and s["repos"][1]["path"] == API


def test_finish_is_atomic_and_complete(tmp_path):
    rid = start(tmp_path)["run_id"]
    run("finish", "--key", "K-1", "--run", rid, "--tramo", "level-api-0", "--status", "DONE",
        "--verify", "green", "--verify-retries", "1", "--task-commits", "a1,b2", root=tmp_path)
    rd = fad_tramo.run_dir(folder(tmp_path), rid)
    m = fad_tramo.read_mark(rd, "level-api-0")
    assert m["status"] == "DONE" and m["verify"] == "green" and m["verify_retries"] == 1
    assert m["task_commits"] == ["a1", "b2"] and m["forced"] is False
    assert not list(folder(tmp_path).rglob("*.tmp"))


def test_progress_writes_marker(tmp_path):
    rid = start(tmp_path)["run_id"]
    run("progress", "--key", "K-1", "--run", rid, "--tramo", "repo-review-api",
        "--step", "review-done", root=tmp_path)
    rd = fad_tramo.run_dir(folder(tmp_path), rid)
    assert (rd / "marks" / "repo-review-api.progress.json").exists()


def test_ack_branches(tmp_path):
    rid = start(tmp_path)["run_id"]
    run("ack", "--key", "K-1", "--run", rid, "--step", "branches", root=tmp_path)
    assert load(tmp_path)["steps"]["branches"] is True


def test_checkpoint_rejected_sets_feedback_without_retry_cost(tmp_path):
    rid = start(tmp_path)["run_id"]
    fb = tmp_path / "fb.md"
    fb.write_text("fix it", encoding="utf-8")
    run("checkpoint", "--key", "K-1", "--run", rid, "--cp", "CP1", "--result", "rejected",
        "--feedback-file", str(fb), root=tmp_path)
    s = load(tmp_path)
    assert s["phase_attempts"]["spec"] == 1
    assert s["tramos"]["spec"]["status"] == "pending"
    assert s["tramos"]["spec"]["failed"] == 0 and s["tramos"]["spec"]["no_progress"] == 0
    fbf = folder(tmp_path) / "runs" / rid / "feedback" / "CP1-1.md"
    assert fbf.read_text(encoding="utf-8") == "fix it"
    assert s["tramos"]["spec"]["feedback_file"] == str(fbf)
    assert s["checkpoints"]["spec"]["result"] == "rejected"
    assert s["checkpoints"]["spec"]["auto"] is False


def test_checkpoint_approved_cp3(tmp_path):
    rid = start(tmp_path)["run_id"]
    run("checkpoint", "--key", "K-1", "--run", rid, "--cp", "CP3", "--result", "approved",
        root=tmp_path)
    s = load(tmp_path)
    assert s["checkpoints"]["diff"]["result"] == "approved"
    assert s["phase_attempts"] == {"spec": 0, "plan": 0}


PLAN = """# Plan

### Task 1: Web A

**Depends on:** none
**Level:** 0
**Files:**
- Create: `D:/My Projects/p/web/a.ts`

### Task 2: Api B

**Depends on:** none
**Level:** 0
**Files:**
- Create: `D:/My Projects/p/api/b.java`

### Task 3: Api C

**Depends on:** Task 2
**Level:** 1
**Files:**
- Create: `D:/My Projects/p/api/c.java`
"""


def test_plan_tramos_backend_first_and_written_once(tmp_path):
    rid = start(tmp_path)["run_id"]
    (folder(tmp_path) / "plan.md").write_text(PLAN, encoding="utf-8")
    q = run("plan-tramos", "--key", "K-1", "--run", rid, root=tmp_path)
    assert [t["tramo"] for t in q["tramo_queue"]] == [
        "level-api-0", "level-api-1", "repo-review-api", "level-web-0",
        "repo-review-web", "closure"]
    assert q["active_repos"] == ["api", "web"]
    s = load(tmp_path)
    assert s["tier_progress"]["backend"]["pending"] == ["api"]
    assert s["tier_progress"]["frontend"]["pending"] == ["web"]
    (folder(tmp_path) / "plan.md").write_text(PLAN.replace("Task 3", "Task 9"), encoding="utf-8")
    q2 = run("plan-tramos", "--key", "K-1", "--run", rid, root=tmp_path)
    assert q2 == q


def test_plan_tramos_skips_repo_without_tasks(tmp_path):
    rid = start(tmp_path)["run_id"]
    only_api = PLAN.split("### Task 1")[0] + "### Task 2" + PLAN.split("### Task 2")[1]
    (folder(tmp_path) / "plan.md").write_text(only_api, encoding="utf-8")
    q = run("plan-tramos", "--key", "K-1", "--run", rid, root=tmp_path)
    assert q["active_repos"] == ["api"]


def test_plan_tramos_cross_repo_task_exits_2(tmp_path):
    rid = start(tmp_path)["run_id"]
    bad = PLAN.replace("- Create: `D:/My Projects/p/api/b.java`",
                       "- Create: `D:/My Projects/p/api/b.java`\n"
                       "- Create: `D:/My Projects/p/web/b.ts`")
    (folder(tmp_path) / "plan.md").write_text(bad, encoding="utf-8")
    rc, out = run_rc("plan-tramos", "--key", "K-1", "--run", rid, root=tmp_path)
    assert rc == 2 and "error" in out
    assert "tramo_queue" not in load(tmp_path)


def test_override_force_and_retry(tmp_path):
    rid = start(tmp_path)["run_id"]
    rd = fad_tramo.run_dir(folder(tmp_path), rid)
    run("override", "--key", "K-1", "--run", rid, "--tramo", "level-api-0",
        "--action", "force", "--reason", "human", root=tmp_path)
    m = fad_tramo.read_mark(rd, "level-api-0")
    assert m["status"] == "DONE" and m["forced"] is True
    s = load(tmp_path)
    s["tramos"] = {"level-api-0": {"kind": "level", "repo_id": "api", "level": 0,
                                   "status": "FAILED", "dispatched_at": None, "attempt": 2,
                                   "no_progress": 1, "failed": 1, "feedback_file": None,
                                   "attempts": []}}
    fad_tramo.save_state(folder(tmp_path), s)
    run("override", "--key", "K-1", "--run", rid, "--tramo", "level-api-0",
        "--action", "retry", "--reason", "again", root=tmp_path)
    assert fad_tramo.read_mark(rd, "level-api-0") is None
    assert (rd / "marks" / "level-api-0.attempt-1.json").exists()
    s = load(tmp_path)
    t = s["tramos"]["level-api-0"]
    assert t["status"] == "pending" and t["no_progress"] == 0 and t["failed"] == 0
    assert s["budget_bonus"] == 2  # 1 + retries_no_progress (1)


def test_wrong_run_exits_2(tmp_path):
    start(tmp_path)
    rc, out = run_rc("ack", "--key", "K-1", "--run", "nope", "--step", "branches", root=tmp_path)
    assert rc == 2 and "error" in out


def run_here(*args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fad_tramo.main(list(args))
    return rc, json.loads(buf.getvalue())


def test_config_check_cli(tmp_path):
    (tmp_path / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    assert run("config-check", root=tmp_path) == \
        {"ok": True, "schema_version": 2, "project_root": str(tmp_path.resolve())}
    (tmp_path / "fad.config.yml").write_text("version: 2\n", encoding="utf-8")
    assert run("config-check", root=tmp_path)["code"] == "version_key_misnamed"


def test_config_check_unreadable_exits_2(tmp_path):
    (tmp_path / "fad.config.yml").mkdir()
    rc, out = run_rc("config-check", root=tmp_path)
    assert rc == 2 and "error" in out


def test_project_root_walks_up(tmp_path, monkeypatch):
    (tmp_path / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    cwd = tmp_path / ".fad" / "runs" / "K-1"
    cwd.mkdir(parents=True)
    monkeypatch.chdir(cwd)
    rc, out = run_here("start", "--key", "K-1", "--config-json", json.dumps(CFG))
    assert rc == 0 and (tmp_path / ".fad" / "runs" / "K-1" / "state.json").exists()
    assert not (cwd / ".fad").exists()
    assert run_here("config-check")[1]["project_root"] == str(tmp_path.resolve())


def test_project_root_nearest_wins(tmp_path, monkeypatch):
    (tmp_path / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    sub = tmp_path / "sub"
    (sub / "deep").mkdir(parents=True)
    (sub / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    monkeypatch.chdir(sub / "deep")
    assert run_here("config-check")[1]["project_root"] == str(sub)


def test_project_root_missing_exits_2(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fad_tramo.fad_config_gate, "find_project_root", lambda start: None)
    rc, out = run_here("session-reset")
    assert rc == 2 and out == {"error": f"fad.config.yml not found in {os.getcwd()} "
                                        "or its parents; pass --project-root"}


def test_every_root_read_goes_through_helper():
    src = inspect.getsource(fad_tramo)
    helper = inspect.getsource(fad_tramo._project_root)
    assert src.count("args.project_root") == helper.count("args.project_root") >= 1


def test_cost_and_branch_name_need_no_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fad_tramo.fad_config_gate, "find_project_root", lambda start: None)
    p = tmp_path / "ticket.json"
    p.write_text(json.dumps({"key": "PROJ-311", "issue_type": "Error", "labels": []}),
                 encoding="utf-8")
    assert run_here("branch-name", "--ticket", str(p)) == (0, {
        "branch_name": "fix/PROJ-311", "prefix": "fix/", "rule": "bug-like issue_type or label"})
    assert run_here("cost", "--agent-id", "nope")[0] == 0


def test_branch_name_bad_input_exits_2(tmp_path):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"issue_type": "Bug"}), encoding="utf-8")
    assert run_rc("branch-name", "--ticket", str(p), root=tmp_path)[0] == 2
    assert run_rc("branch-name", "--ticket", str(tmp_path / "missing.json"), root=tmp_path)[0] == 2


def test_project_root_relative_is_absolute(tmp_path, monkeypatch):
    (tmp_path / "fad.config.yml").write_text("schema_version: 2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    root = fad_tramo._project_root(argparse.Namespace(project_root="."))
    assert root.is_absolute() and root == tmp_path.resolve()
    rc, out = run_here("start", "--key", "K-1", "--config-json", json.dumps(CFG),
                       "--project-root", ".")
    assert rc == 0
    rc, d = run_here("next", "--key", "K-1", "--run", out["run_id"], "--project-root", ".")
    assert rc == 0 and Path(d["run_folder"]).is_absolute()
    assert Path(d["run_folder"]) == folder(tmp_path)
    assert run_here("config-check", "--project-root", ".")[1]["project_root"] == str(tmp_path.resolve())

@pytest.mark.parametrize("res", [
    {"ok": True, "schema_version": 2, "project_root": "X",
     "role_backfilled": [{"repo": "api", "role": "backend"}]},
    {"ok": False, "code": "role_missing",
     "message": "repo api has no role in fad.config.yml nor fad-repos.yml: add it by hand"},
])
def test_config_check_passes_gate_output_through(tmp_path, monkeypatch, res):
    monkeypatch.setattr(fad_tramo.fad_config_gate, "config_check", lambda root: dict(res))
    assert run_rc("config-check", root=tmp_path) == (0, res)


def test_atomic_write_is_shared_helper():
    assert fad_tramo._atomic_write is fad_fs.atomic_write
