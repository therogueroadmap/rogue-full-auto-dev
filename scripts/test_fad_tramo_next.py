import io
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fad_git  # noqa: E402
import fad_tramo  # noqa: E402
from transcript_fixtures import write_parent  # noqa: E402

TRANSCRIPTS = Path(__file__).parent / "fixtures" / "transcripts"
KEY = "K-1"
# Fixed Windows-style paths (with spaces and backslashes) for the cases that
# only look at the dispatch JSON; they never touch the disk.
FIXED_API = r"D:\My Projects\p\api"
FIXED_WEB = r"D:\My Projects\p\web"
FIXED_WT_API = r"D:\My Projects\wt\K-1\api"


class AnyStr:
    def __eq__(self, other):
        return isinstance(other, str) and bool(other)

    def __repr__(self):
        return "ANY_STR"


ANY_STR = AnyStr()


@pytest.fixture(autouse=True)
def _claude_home(monkeypatch):
    monkeypatch.setenv("FAD_CLAUDE_HOME", str(TRANSCRIPTS))


def make_plan(api, web):
    api, web = str(api).replace("\\", "/"), str(web).replace("\\", "/")
    return f"""# Plan

### Task 1: Web A

**Depends on:** none
**Level:** 0
**Files:**
- Create: `{web}/a.ts`

### Task 2: Api B

**Depends on:** none
**Level:** 0
**Files:**
- Create: `{api}/b.java`

### Task 3: Api C

**Depends on:** Task 2
**Level:** 1
**Files:**
- Create: `{api}/c.java`
"""


def run_rc(*args, root):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fad_tramo.main([*args, "--project-root", str(root)])
    return rc, json.loads(buf.getvalue())


def run(*args, root):
    rc, out = run_rc(*args, root=root)
    assert rc == 0, out
    return out


class Ticket:
    """One FAD run driven through the CLI, like the parent orchestrator does."""

    def __init__(self, root, auto=False, dry_run=False, fixed=False, worktrees=None,
                 tramos=None, base_branch=None):
        self.root = Path(root)
        if fixed:
            self.api, self.web = FIXED_API, FIXED_WEB
        else:
            self.api, self.web = str(self.root / "api"), str(self.root / "web")
            Path(self.api).mkdir()
            Path(self.web).mkdir()
        cfg = {"repos": [{"id": "web", "path": self.web, "role": "frontend"},
                         {"id": "api", "path": self.api, "role": "backend"}],
               "tramos": tramos, "verify_retry": 2}
        if base_branch:
            for r in cfg["repos"]:
                r["base_branch"] = base_branch
        self.cfg = cfg
        extra = [f for f, on in (("--auto", auto), ("--dry-run", dry_run)) if on]
        if worktrees:
            extra += ["--repo-worktrees-json", json.dumps(worktrees)]
        self.rid = run("start", "--key", KEY, "--config-json", json.dumps(cfg), *extra,
                       root=self.root)["run_id"]
        self.auto = auto
        self.warnings = []
        self.folder = self.root / ".fad" / "runs" / KEY
        self.rd = fad_tramo.run_dir(self.folder, self.rid)

    def cli(self, sub, *args):
        return run(sub, "--key", KEY, "--run", self.rid, *args, root=self.root)

    def nxt(self):
        out = self.cli("next")
        self.warnings += out.pop("warnings", [])
        return out

    def nxt_raw(self):
        return self.cli("next")

    def state(self):
        return json.loads((self.folder / "state.json").read_text(encoding="utf-8"))

    def edit_state(self, **kw):
        s = self.state()
        s.update(kw)
        (self.folder / "state.json").write_text(json.dumps(s), encoding="utf-8")

    def finish(self, tramo, status, **mark):
        args = ["--tramo", tramo, "--status", status]
        for k, v in mark.items():
            args += ["--" + k.replace("_", "-"), str(v)]
        return self.cli("finish", *args)

    def cp(self, cp, result, feedback=None):
        args = ["--cp", cp, "--result", result]
        if feedback:
            args += ["--feedback-file", str(feedback)]
        return self.cli("checkpoint", *args)

    def override(self, tramo, action):
        return self.cli("override", "--tramo", tramo, "--action", action, "--reason", "test")

    def write(self, name, text="x", old=False):
        p = self.folder / name
        p.write_text(text, encoding="utf-8")
        if old:
            age(p)
        return p

    def controller(self, repo, plan, levels):
        """Write rogue-workflow's checkpoint of a repo."""
        path = Path(repo) / "docs" / "superpowers" / "plans" / ".controller-state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"plan": plan, "completed_levels": levels}), encoding="utf-8")


def age(path):
    old = time.time() - 1000
    os.utime(path, (old, old))


def ticket(tmp_path, auto=False, dry_run=False, **kw):
    return Ticket(tmp_path, auto=auto, dry_run=dry_run, **kw)


def dispatch_and_finish(t, tramo, status, **mark):
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == tramo, d
    t.finish(tramo, status, **mark)
    return d


def finish_spec(t, status="DONE"):
    d = t.nxt()
    assert d["tramo"] == "spec", d
    t.write("spec.md")
    t.finish("spec", status)


def to_plan_dispatch(t):
    finish_spec(t)
    if not t.auto:
        assert t.nxt() == {"action": "checkpoint", "cp": "CP1"}
        t.cp("CP1", "approved")
    d = t.nxt()
    assert d["tramo"] == "plan", d
    return d


def finish_plan(t, deps=True):
    t.write("plan.md", make_plan(t.api, t.web))
    t.write("plan-deps.md", "---DEPS---\nok\n---END---\n" if deps else "no marker\n")
    t.finish("plan", "DONE")


def to_branches(t):
    to_plan_dispatch(t)
    finish_plan(t)
    t.cli("plan-tramos")
    if not t.auto:
        assert t.nxt() == {"action": "checkpoint", "cp": "CP2"}
        t.cp("CP2", "approved")
    d = t.nxt()
    assert d["action"] == "branches", d
    return d


def to_queue(t):
    to_branches(t)
    t.cli("ack", "--step", "branches")


def force_through(t, last):
    """Force every tramo of the queue before `last` (None = all of them)."""
    for q in t.state()["tramo_queue"]:
        if q["tramo"] == last:
            break
        t.override(q["tramo"], "force")


def close_api_levels(t):
    plan = f"plan-{KEY}-api.md"
    dispatch_and_finish(t, "level-api-0", "DONE")
    t.controller(t.api, plan, [0])
    dispatch_and_finish(t, "level-api-1", "DONE")
    t.controller(t.api, plan, [0, 1])


# ---------------------------------------------------------------- scenarios
# Each one builds its state with the helpers and returns what `next` answers.

def sc_fresh(tp):
    return ticket(tp).nxt()


def sc_spec_done_interactive(tp):
    t = ticket(tp)
    finish_spec(t)
    return t.nxt()


def sc_spec_done_auto(tp):
    t = ticket(tp, auto=True)
    finish_spec(t)
    out = t.nxt()
    assert t.state()["checkpoints"]["spec"]["auto"] is True
    return out


def sc_cp1_rejected_feedback(tp):
    t = ticket(tp)
    finish_spec(t)
    assert t.nxt()["action"] == "checkpoint"
    fb = tp / "fb.md"
    fb.write_text("more detail", encoding="utf-8")
    t.cp("CP1", "rejected", feedback=fb)
    return t.nxt()


def sc_spec_no_mark_old(tp):
    t = ticket(tp)
    t.nxt()
    t.write("spec.md", old=True)
    return t.nxt()


def sc_spec_no_progress_twice(tp):
    t = ticket(tp)
    t.nxt()
    assert t.nxt()["attempt"] == 2
    return t.nxt()


def sc_spec_no_mark_fresh(tp):
    t = ticket(tp)
    t.nxt()
    t.write("spec.md")
    return t.nxt()


def sc_spec_done_reused(tp):
    t = ticket(tp)
    t.write("spec.md", old=True)
    t.nxt()
    t.finish("spec", "DONE")
    return t.nxt()


def sc_plan_done_no_deps(tp):
    t = ticket(tp)
    to_plan_dispatch(t)
    finish_plan(t, deps=False)
    return t.nxt()


def sc_cp2_approved(tp):
    return ticket_branches(tp)


def ticket_branches(tp):
    t = ticket(tp)
    return to_branches(t)


def sc_branches_acked(tp):
    t = ticket(tp)
    to_queue(t)
    return t.nxt()


def queued(tp, **kw):
    t = ticket(tp, **kw)
    to_queue(t)
    return t


def sc_level_done_closed(tp):
    t = queued(tp)
    dispatch_and_finish(t, "level-api-0", "DONE")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    return t.nxt()


def sc_level_done_stale_plan(tp):
    t = queued(tp)
    dispatch_and_finish(t, "level-api-0", "DONE")
    t.controller(t.api, "docs/superpowers/plans/plan-OTHER-1-api.md", [0])
    return t.nxt()


def sc_level_no_mark_closed(tp):
    t = queued(tp)
    t.nxt()
    t.controller(t.api, f"C:\\x y\\plan-{KEY}-api.md", [0])
    return t.nxt()


def to_review(tp, **kw):
    t = queued(tp, **kw)
    close_api_levels(t)
    return t


def sc_review_done_not_green(tp):
    t = to_review(tp)
    dispatch_and_finish(t, "repo-review-api", "DONE")
    return t.nxt()


def sc_review_retry_progress(tp):
    t = to_review(tp)
    t.nxt()
    t.cli("progress", "--tramo", "repo-review-api", "--step", "review-done")
    t.finish("repo-review-api", "FAILED", reason="crashed")
    return t.nxt()


def sc_backend_review_dispatch(tp):
    return to_review(tp).nxt()


def review_blocked(tp):
    t = to_review(tp)
    dispatch_and_finish(t, "repo-review-api", "BLOCKED", reason="verify red", verify="red")
    return t


def sc_review_blocked(tp):
    return review_blocked(tp).nxt()


def sc_review_blocked_force(tp):
    t = review_blocked(tp)
    assert t.nxt()["status"] == "BLOCKED"
    t.override("repo-review-api", "force")
    return t.nxt()


def failed_twice(tp):
    t = queued(tp)
    dispatch_and_finish(t, "level-api-0", "FAILED", reason="boom")
    dispatch_and_finish(t, "level-api-0", "FAILED", reason="boom")
    return t


def sc_failed_twice(tp):
    return failed_twice(tp).nxt()


def sc_blocked_next_again(tp):
    t = review_blocked(tp)
    first = t.nxt()
    count = t.state()["dispatch_count"]
    out = t.nxt()
    assert out == first and t.state()["dispatch_count"] == count
    return out


def sc_failed_override_retry(tp):
    t = failed_twice(tp)
    assert t.nxt()["status"] == "FAILED"
    t.override("level-api-0", "retry")
    return t.nxt()


def at_closure(tp, auto=False, **kw):
    t = ticket(tp, auto=auto, **kw)
    to_queue(t)
    force_through(t, "closure")
    return t


def sc_closure_worktrees(tp):
    wt = {"api": FIXED_WT_API}
    return at_closure(tp, fixed=True, worktrees=wt).nxt()


def after_closure(tp, auto=True):
    t = at_closure(tp, auto=auto)
    dispatch_and_finish(t, "closure", "DONE")
    t.write("diff.patch", "diff --git a b\n")
    t.write("ac-review.md", "# AC review\n")
    return t


def sc_closure_done_auto(tp):
    return after_closure(tp).nxt()


def sc_cp3_approved(tp):
    t = after_closure(tp)
    assert t.nxt()["cp"] == "CP3"
    t.cp("CP3", "approved")
    return t.nxt()


def sc_cp3_rejected(tp):
    t = after_closure(tp)
    t.nxt()
    t.cp("CP3", "rejected")
    return t.nxt()


def sc_dry_run(tp):
    t = ticket(tp, dry_run=True)
    to_plan_dispatch(t)
    finish_plan(t)
    t.cli("plan-tramos")
    assert t.nxt()["cp"] == "CP2"
    t.cp("CP2", "approved")
    return t.nxt()


def sc_budget(tp):
    t = queued(tp)
    t.edit_state(dispatch_count=100)
    return t.nxt()


def sc_parent_cut(tp):
    t = ticket(tp, tramos={"parent_context_limit": 40000})
    (tp / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 1, "session_id": "sess-1"}),
        encoding="utf-8")
    return t.nxt()


def sc_legacy(tp):
    f = tp / ".fad" / "runs" / KEY
    f.mkdir(parents=True)
    (f / "state.json").write_text(json.dumps({"ticket_key": KEY}), encoding="utf-8")
    return run("next", "--key", KEY, "--run", "whatever", root=tp)


def sc_worktree_repo_path(tp):
    t = queued(tp, fixed=True, worktrees={"api": FIXED_WT_API})
    return t.nxt()


CASES = [
    ("fresh", sc_fresh, {"action": "dispatch", "tramo": "spec", "model": "opus", "effort": "medium"}),
    ("spec DONE, interactive", sc_spec_done_interactive, {"action": "checkpoint", "cp": "CP1"}),
    ("spec DONE, auto", sc_spec_done_auto, {"action": "dispatch", "tramo": "plan"}),
    ("CP1 rejected with feedback", sc_cp1_rejected_feedback,
     {"action": "dispatch", "tramo": "spec", "feedback_file": ANY_STR}),
    ("spec no mark, old spec.md only", sc_spec_no_mark_old,
     {"action": "dispatch", "tramo": "spec", "attempt": 2}),
    ("spec no mark, no progress x2", sc_spec_no_progress_twice,
     {"action": "stop", "status": "FAILED"}),
    ("spec no mark, fresh spec.md", sc_spec_no_mark_fresh, {"action": "checkpoint", "cp": "CP1"}),
    ("spec DONE, reused old spec.md", sc_spec_done_reused, {"action": "checkpoint", "cp": "CP1"}),
    ("plan DONE without ---DEPS---", sc_plan_done_no_deps,
     {"action": "dispatch", "tramo": "plan", "attempt": 2}),
    ("CP2 approved", sc_cp2_approved, {"action": "branches", "repos": ["api", "web"]}),
    ("branches acked", sc_branches_acked,
     {"action": "dispatch", "tramo": "level-api-0", "model": "sonnet"}),
    ("level DONE, level closed", sc_level_done_closed,
     {"action": "dispatch", "tramo": "level-api-1"}),
    ("level DONE, stale checkpoint plan", sc_level_done_stale_plan,
     {"action": "dispatch", "tramo": "level-api-0", "attempt": 2}),
    ("level no mark, level closed", sc_level_no_mark_closed,
     {"action": "dispatch", "tramo": "level-api-1"}),
    ("review DONE without verify green", sc_review_done_not_green,
     {"action": "dispatch", "tramo": "repo-review-api", "attempt": 2}),
    ("review retry after progress mark", sc_review_retry_progress,
     {"action": "dispatch", "tramo": "repo-review-api", "skip_review": True}),
    ("backend review dispatch", sc_backend_review_dispatch,
     {"action": "dispatch", "tramo": "repo-review-api"}),
    ("review BLOCKED verify red", sc_review_blocked, {"action": "stop", "status": "BLOCKED"}),
    ("review BLOCKED then override force", sc_review_blocked_force,
     {"action": "dispatch", "tramo": "level-web-0"}),
    ("FAILED twice", sc_failed_twice, {"action": "stop", "status": "FAILED"}),
    ("blocked tramo, next again", sc_blocked_next_again, {"action": "stop", "status": "BLOCKED"}),
    ("failed tramo after override retry", sc_failed_override_retry,
     {"action": "dispatch", "attempt": 3}),
    ("closure dispatch with worktrees", sc_closure_worktrees,
     {"action": "dispatch", "tramo": "closure",
      "repo_paths": {"api": FIXED_WT_API, "web": FIXED_WEB}}),
    ("closure DONE, auto", sc_closure_done_auto, {"action": "checkpoint", "cp": "CP3"}),
    ("CP3 approved", sc_cp3_approved, {"action": "stop", "status": "COMPLETE"}),
    ("CP3 rejected", sc_cp3_rejected,
     {"action": "stop", "status": "BLOCKED", "reason": "rejected_at_cp3"}),
    ("dry-run after CP2", sc_dry_run,
     {"action": "stop", "status": "COMPLETE", "reason": "completed_dry_run"}),
    ("budget exhausted", sc_budget, {"action": "stop", "status": "FAILED", "reason": "budget"}),
    ("parent context over limit", sc_parent_cut,
     {"action": "cut", "reason": "parent context"}),
    ("legacy state without run_id", sc_legacy, {"action": "stop", "status": "BLOCKED"}),
    ("worktree repo path", sc_worktree_repo_path,
     {"action": "dispatch", "repo_path": FIXED_WT_API}),
]


@pytest.mark.parametrize("name,scenario,expected", CASES, ids=[c[0] for c in CASES])
def test_next_table(tmp_path, name, scenario, expected):
    out = scenario(tmp_path)
    got = {k: out.get(k) for k in expected}
    assert got == expected, out


# ------------------------------------------------------------ extra checks

def test_terminal_states_written(tmp_path):
    t = review_blocked(tmp_path)
    t.nxt()
    s = t.state()
    assert s["current_phase"] == "blocked" and s["runs"][-1]["status"] == "blocked"
    assert s["wall_seconds"] >= 0 and s["last_error"] == "verify red" and s["completed_at"]

    d = tmp_path / "dry"
    d.mkdir()
    t2 = sc_dry_run_ticket(d)
    s2 = t2.state()
    assert s2["current_phase"] == "completed_dry_run"
    assert s2["runs"][-1]["status"] == "completed_dry_run" and s2["wall_seconds"] >= 0
    assert "DRY-RUN" in (t2.folder / "diff.patch").read_text(encoding="utf-8")


def sc_dry_run_ticket(tp):
    t = ticket(tp, dry_run=True)
    to_plan_dispatch(t)
    finish_plan(t)
    t.cli("plan-tramos")
    t.nxt()
    t.cp("CP2", "approved")
    t.nxt()
    return t


def test_terminal_failed_and_cp3_phases(tmp_path):
    t = failed_twice(tmp_path)
    t.nxt()
    s = t.state()
    assert s["current_phase"] == "failed" and s["runs"][-1]["status"] == "failed"
    d = tmp_path / "cp3"
    d.mkdir()
    t3 = after_closure(d)
    t3.nxt()
    t3.cp("CP3", "rejected")
    t3.nxt()
    assert t3.state()["current_phase"] == "rejected_at_cp3"


def test_feedback_redispatch_does_not_consume_budget(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.write("spec.md")
    t.finish("spec", "DONE")
    before = t.state()["dispatch_count"]
    assert t.nxt()["action"] == "checkpoint"
    fb = tmp_path / "fb.md"
    fb.write_text("redo", encoding="utf-8")
    t.cp("CP1", "rejected", feedback=fb)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec" and d["attempt"] == 2
    assert t.state()["dispatch_count"] == before


def test_rejected_cp1_ignores_stale_done_mark(tmp_path):
    t = ticket(tmp_path)
    finish_spec(t)
    t.nxt()
    fb = tmp_path / "fb.md"
    fb.write_text("redo", encoding="utf-8")
    t.cp("CP1", "rejected", feedback=fb)
    t.nxt()  # re-dispatch; spec.md of the old attempt is still there
    age(t.folder / "spec.md")
    out = t.nxt()  # the old DONE mark must not close the new attempt
    assert out["action"] == "dispatch" and out["tramo"] == "spec" and out["attempt"] == 3
    assert (t.rd / "marks" / "spec.attempt-1.json").exists()


def test_review_accept_moves_tier(tmp_path):
    t = to_review(tmp_path)
    assert "pre_step" not in t.nxt()
    t.finish("repo-review-api", "DONE", verify="green", verify_retries=1, task_commits="a1,b2")
    d = t.nxt()
    assert d["tramo"] == "level-web-0" and "pre_step" not in d
    s = t.state()
    assert s["task_commits"]["api"] == ["a1", "b2"] and s["verify_retries"]["api"] == 1
    assert s["tier_progress"]["backend"] == {"completed": ["api"], "pending": []}
    assert "pre_step_done" not in s


def test_old_state_with_pre_step_done_is_ignored(tmp_path):
    t = to_review(tmp_path)
    t.edit_state(pre_step_done=True)
    assert "pre_step" not in t.nxt()


PO_ROW = "| [po-choice] \u00bfBackend o apps? | Yes | backend / apps |\n"


def po_spec(row=PO_ROW, prose=""):
    return ("# Spec\n\n" + prose + "\n## Open Questions\n\n"
            "| # | Question | Tag | Blocks implementation |\n|---|---|---|---|\n"
            "| 1 | Which DB? | [engineering] | No |\n" + row + "\n## Next\n\ntext\n")


def test_po_choice_auto_stops_awaiting_at_cp1(tmp_path):
    t = ticket(tmp_path, auto=True)
    assert t.nxt()["tramo"] == "spec"
    t.write("spec.md", po_spec())
    t.finish("spec", "DONE")
    out = t.nxt()
    assert out["action"] == "stop" and out["status"] == "AWAITING", out
    assert out["reason"].startswith("decision: ")
    s = t.state()
    pd = s["pending_decision"]
    assert pd["options"] == ["backend", "apps"] and pd["source"] == "po-choice" and pd["at"]
    assert "Backend o apps" in pd["question"] and "[po-choice]" not in pd["question"]
    assert not (s["checkpoints"].get("spec") or {}).get("result")


def test_po_choice_interactive_returns_cp1(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.write("spec.md", po_spec())
    t.finish("spec", "DONE")
    out = t.nxt()
    assert out["action"] == "checkpoint" and out["cp"] == "CP1", out


def test_po_choice_word_outside_table_auto_approves(tmp_path):
    t = ticket(tmp_path, auto=True)
    t.nxt()
    t.write("spec.md", po_spec(row="", prose="We mention po-choice in prose.\n"))
    t.finish("spec", "DONE")
    out = t.nxt()
    assert out.get("action") != "stop" and out.get("cp") != "CP1", out
    assert t.state()["checkpoints"]["spec"]["result"] == "approved"


def test_po_choices_parser(tmp_path):
    sp = tmp_path / "spec.md"
    assert fad_tramo._po_choices(sp) == []
    sp.write_text(po_spec(), encoding="utf-8")
    assert fad_tramo._po_choices(sp) == [{"question": "\u00bfBackend o apps?",
                                          "options": ["backend", "apps"]}]
    sp.write_text("## Other\n\n" + PO_ROW, encoding="utf-8")
    assert fad_tramo._po_choices(sp) == []


def test_po_choices_parser_tag_in_tag_column(tmp_path):
    sp = tmp_path / "spec.md"
    sp.write_text(po_spec(row="| 2 | ¿Backend o apps? | [po-choice] | Yes |\n"),
                  encoding="utf-8")
    assert fad_tramo._po_choices(sp) == [{"question": "¿Backend o apps?", "options": []}]


def test_po_choices_parser_single_cell_row(tmp_path):
    sp = tmp_path / "spec.md"
    sp.write_text(po_spec(row="| [po-choice] ¿X? |\n"), encoding="utf-8")
    assert fad_tramo._po_choices(sp) == [{"question": "¿X?", "options": []}]


def test_po_choices_parser_last_cell_without_slash(tmp_path):
    sp = tmp_path / "spec.md"
    sp.write_text(po_spec(row="| [po-choice] q | Yes |\n"), encoding="utf-8")
    assert fad_tramo._po_choices(sp) == [{"question": "q", "options": []}]


def test_po_choice_in_tag_column_auto_stops_awaiting(tmp_path):
    t = ticket(tmp_path, auto=True)
    t.nxt()
    t.write("spec.md", po_spec(row="| 2 | ¿Backend o apps? | [po-choice] | Yes |\n"))
    t.finish("spec", "DONE")
    out = t.nxt()
    assert out["action"] == "stop" and out["status"] == "AWAITING", out
    assert t.state()["pending_decision"]["question"] == "¿Backend o apps?"


def test_next_run_mismatch_exits_2(tmp_path):
    t = ticket(tmp_path)
    rc, out = run_rc("next", "--key", KEY, "--run", "nope", root=tmp_path)
    assert rc == 2 and "error" in out
    assert t.nxt()["action"] == "dispatch"


def test_empty_queue_blocks(tmp_path):
    t = ticket(tmp_path, auto=True)
    finish_spec(t)
    t.nxt()
    t.write("plan.md", "# Plan\n")
    t.write("plan-deps.md", "---DEPS---\n")
    t.finish("plan", "DONE")
    out = t.nxt()
    assert out == {"action": "stop", "status": "BLOCKED",
                   "reason": "plan has no repo-attributable tasks"}


def test_record_uses_transcript_and_is_idempotent(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "999")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "999")
    s = t.state()
    atts = s["tramos"]["spec"]["attempts"]
    assert len(atts) == 1
    a = atts[0]
    assert a["tokens"] == 999 and a["cost_source"] == "transcript" and a["peak_context"] == 13000
    assert a["model"] == "opus" and a["effort"] == "medium" and a["session_id"] == "sess-1"
    assert s["tokens_consumed"] == 999 and s["peak_context"] == 13000 and s["cost_usd"] > 0
    ps = json.loads((tmp_path / ".fad" / "parent-session.json").read_text(encoding="utf-8"))
    assert ps["session_id"] == "sess-1"

    t.cli("record", "--tramo", "spec", "--agent-id", "i1", "--tokens", "1")
    s = t.state()
    atts = s["tramos"]["spec"]["attempts"]
    assert len(atts) == 2 and atts[0] == a
    assert s["tokens_consumed"] == 1000
    tel = json.loads((t.rd / "telemetry.json").read_text(encoding="utf-8"))
    assert tel["totals"]["tokens_consumed"] == 1000 and tel["run_id"] == t.rid
    assert tel["tramos"]["spec"]["attempts"] == atts


def test_record_without_tokens_uses_transcript(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1")
    a = t.state()["tramos"]["spec"]["attempts"][0]
    assert a["tokens"] is not None and a["tokens"] > 0 and a["cost_source"] == "transcript"


def test_record_without_transcript_estimates(tmp_path):
    t = ticket(tmp_path)
    t.write("plan.md", make_plan(t.api, t.web))
    t.cli("plan-tramos")
    t.cli("record", "--tramo", "level-api-0", "--agent-id", "nope", "--tokens", "100000", "--late")
    a = t.state()["tramos"]["level-api-0"]["attempts"][0]
    assert a["cost_usd"] == pytest.approx(0.2) and a["cost_source"] == "estimate"
    assert a["model"] == "sonnet"


def test_record_unknown_agent_without_tokens_is_unavailable(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "nope")
    s = t.state()
    a = s["tramos"]["spec"]["attempts"][0]
    assert a["cost_source"] == "unavailable" and a["cost_usd"] is None
    assert s["cost_usd"] is None and s["tokens_consumed"] == 0


def crash_level0(tp, agent=None):
    t = queued(tp)
    assert t.nxt()["tramo"] == "level-api-0"
    if agent:
        t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", agent)
    t.finish("level-api-0", "DONE")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    return t


def codes(out):
    return [w["code"] for w in out.get("warnings", [])]


def test_next_without_record_after_crash(tmp_path):
    t = crash_level0(tmp_path, agent="r1")
    assert t.nxt()["tramo"] == "level-api-1"
    t.nxt()                                       # idempotent: no second attempt
    atts = t.state()["tramos"]["level-api-0"]["attempts"]
    assert len(atts) == 1
    a = atts[0]
    assert (a["agent_id"], a["recorded_by"], a["attempt"]) == ("r1", "next", 1)
    assert a["cost_source"] == "transcript" and a["tokens_source"] == "transcript"
    assert a["tokens_notice"] is None and a["peak_context"] == 13000
    tel = json.loads((t.rd / "telemetry.json").read_text(encoding="utf-8"))
    assert tel["tramos"]["level-api-0"]["attempts"] == atts


def test_crash_without_dispatched_warns(tmp_path):
    t = crash_level0(tmp_path)
    out = t.nxt_raw()
    assert out["tramo"] == "level-api-1"
    w = next(w for w in out["warnings"] if w["code"] == "accepted_without_attempt")
    assert w == {"code": "accepted_without_attempt", "tramo": "level-api-0",
                 "message": "tramo level-api-0 accepted without attempt: "
                            "run record --late --tramo level-api-0 --agent-id <id>"}
    assert t.state()["tramos"]["level-api-0"]["attempts"] == []
    lines = [json.loads(l) for l in (t.folder / "run.log").read_text(encoding="utf-8").splitlines()]
    assert any(l["event"] == "accepted_without_attempt" and l["phase"] == "engine"
               and l["tramo"] == "level-api-0" and l["ticket"] == KEY for l in lines)
    t.cli("record", "--tramo", "level-api-0", "--agent-id", "r1", "--late")
    a = t.state()["tramos"]["level-api-0"]["attempts"][0]
    assert a["late"] is True and a["recorded_by"] == "record-late"


def test_no_warnings_key_when_clean(tmp_path):
    assert "warnings" not in ticket(tmp_path).nxt_raw()


def test_record_after_next_upserts(tmp_path):
    t = crash_level0(tmp_path, agent="r1"); t.nxt()
    out = t.cli("record", "--tramo", "level-api-0", "--agent-id", "r1", "--tokens", "78290")
    assert out["duplicate"] is True and out["updated"] is True
    a = t.state()["tramos"]["level-api-0"]["attempts"][0]
    assert a["tokens_source"] == "notice" and a["tokens"] == 78290 and a["recorded_by"] == "next"
    assert t.cli("record", "--tramo", "level-api-0", "--agent-id", "r1",
                 "--tokens", "100")["updated"] is False


def test_requeue_no_progress_creates_attempt(tmp_path):
    t = queued(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "r1")
    d = t.nxt()                                   # no mark, no progress: requeue
    assert d["tramo"] == "level-api-0" and d["attempt"] == 2
    a = t.state()["tramos"]["level-api-0"]["attempts"][0]
    assert (a["agent_id"], a["attempt"], a["recorded_by"]) == ("r1", 1, "next")


def test_blocked_creates_attempt(tmp_path):
    t = ticket(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    t.finish("spec", "BLOCKED", reason="x")
    assert t.nxt()["status"] == "BLOCKED"
    assert t.state()["tramos"]["spec"]["attempts"][0]["agent_id"] == "r1"


def test_close_lists_tramos_without_attempt(tmp_path):
    t = ticket(tmp_path); finish_spec(t); t.nxt()
    out = t.cli("close", "--status", "aborted")
    assert out["tramos_without_attempt"] == ["spec"] and "tramos_without_attempt" in codes(out)
    assert '"event": "tramos_without_attempt"' in (t.folder / "run.log").read_text(encoding="utf-8")
    t2 = ticket(tmp_path / "b") if (tmp_path / "b").mkdir() is None else None
    t2.nxt(); t2.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    t2.write("spec.md"); t2.finish("spec", "DONE"); t2.nxt()
    out2 = t2.cli("close", "--status", "aborted")
    assert "tramos_without_attempt" not in out2 and "warnings" not in out2


def test_engine_log_appends_after_unterminated_line(tmp_path):
    t = crash_level0(tmp_path)
    (t.folder / "run.log").write_text('{"phase":"plan","event":"x"}', encoding="utf-8")
    t.nxt()
    lines = (t.folder / "run.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 2 and all(json.loads(l) for l in lines)


def test_cost_command(tmp_path):
    out = run("cost", "--agent-id", "r1", root=tmp_path)
    assert out["cost_source"] == "transcript" and out["peak_context"] == 13000
    out = run("cost", "--agent-id", "nope", "--model", "sonnet", "--tokens", "100000",
              root=tmp_path)
    assert out["cost_source"] == "estimate" and out["cost_usd"] == pytest.approx(0.2)


def test_close_sets_status_and_telemetry(tmp_path):
    t = ticket(tmp_path)
    t.nxt()
    t.cli("phase-done", "--phase", "commit", "--jira-status-before", "En curso")
    t.cli("close", "--status", "completed")
    s = t.state()
    assert s["runs"][-1]["status"] == "completed" and s["runs"][-1]["ended_at"]
    tel = json.loads((t.rd / "telemetry.json").read_text(encoding="utf-8"))
    assert tel["totals"]["dispatches"] == 1


def test_sprint_budget(tmp_path):
    for key, tokens in (("K-1", 400), ("K-2", 500)):
        f = tmp_path / ".fad" / "runs" / key
        f.mkdir(parents=True)
        (f / "state.json").write_text(json.dumps({"tokens_consumed": tokens}), encoding="utf-8")
    sp = tmp_path / ".fad" / "sprints" / "s1" / "sprint-state.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({"token_budget": 1000, "tokens_consumed": 0, "levels": {
        "0": {"tickets": ["K-1"], "status": "done"},
        "1": {"tickets": ["K-2", "K-3"], "status": "pending"}}}), encoding="utf-8")
    out = run("sprint-budget", "--sprint-state", str(sp), root=tmp_path)
    assert out == {"tokens_consumed": 900, "token_budget": 1000, "over_90": True,
                   "tokens_by_source": {"notice": 0, "transcript": 0, "legacy": 900}}
    assert json.loads(sp.read_text(encoding="utf-8"))["tokens_consumed"] == 900

    data = json.loads(sp.read_text(encoding="utf-8"))
    data["token_budget"] = None
    sp.write_text(json.dumps(data), encoding="utf-8")
    assert run("sprint-budget", "--sprint-state", str(sp), root=tmp_path)["over_90"] is False


# ------------------------------------------- retry followed by cut (Task 10 fix)

def _set_parent(tp, over):
    (tp / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 1,
                    "session_id": "sess-1" if over else None}), encoding="utf-8")


def test_failed_retry_then_cut_counts_failure_once(tmp_path):
    t = ticket(tmp_path, tramos={"parent_context_limit": 40000})
    assert t.nxt()["attempt"] == 1
    t.finish("spec", "FAILED", reason="boom")
    _set_parent(tmp_path, True)
    cut = t.nxt()
    assert (cut["action"], cut["reason"]) == ("cut", "parent context")
    assert t.state()["tramos"]["spec"]["failed"] == 1
    _set_parent(tmp_path, False)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec" and d["attempt"] == 2, d
    s = t.state()["tramos"]["spec"]
    assert s["failed"] == 1 and s["status"] == "dispatched"
    assert (t.rd / "marks" / "spec.attempt-1.json").exists()
    assert not (t.rd / "marks" / "spec.json").exists()


def test_no_progress_retry_then_cut_counts_once(tmp_path):
    t = ticket(tmp_path, tramos={"parent_context_limit": 40000})
    assert t.nxt()["attempt"] == 1  # no mark, no spec.md: no progress
    _set_parent(tmp_path, True)
    cut = t.nxt()
    assert (cut["action"], cut["reason"]) == ("cut", "parent context")
    assert t.state()["tramos"]["spec"]["no_progress"] == 1
    _set_parent(tmp_path, False)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec" and d["attempt"] == 2, d
    assert t.state()["tramos"]["spec"]["no_progress"] == 1


def test_cp1_rejection_survives_cut(tmp_path):
    t = ticket(tmp_path, tramos={"parent_context_limit": 40000})
    finish_spec(t)
    assert t.nxt()["action"] == "checkpoint"
    fb = tmp_path / "fb.md"
    fb.write_text("redo", encoding="utf-8")
    t.cp("CP1", "rejected", feedback=fb)
    before = t.state()["dispatch_count"]
    _set_parent(tmp_path, True)
    cut = t.nxt()
    assert (cut["action"], cut["reason"]) == ("cut", "parent context")
    assert t.state()["checkpoints"]["spec"]["result"] == "rejected"
    _set_parent(tmp_path, False)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec" and d["feedback_file"], d
    assert t.state()["dispatch_count"] == before


# ----------------------------------------------------- resume, cost and override cases

def test_resume_after_cut_dispatches_again(tmp_path):
    t = ticket(tmp_path, tramos={"parent_context_limit": 40000})
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--late")  # session sess-1: 44000 > limit
    cut = t.nxt()
    assert (cut["action"], cut["reason"]) == ("cut", "parent context")
    st = t.state()  # the clear happens later than the recorded attempt
    st["tramos"]["spec"]["attempts"][0]["recorded_at"] = "2020-01-01T00:00:00Z"
    t.edit_state(tramos=st["tramos"])
    run("session-reset", root=tmp_path)
    ps = json.loads((tmp_path / ".fad" / "parent-session.json").read_text(encoding="utf-8"))
    assert ps["session_id"] is None
    out = run("start", "--key", KEY, "--resume", "--config-json", json.dumps({"repos": []}),
              root=tmp_path)
    assert out["resumed"] is True
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec", d


def test_resume_clears_branches_step(tmp_path):
    t = ticket(tmp_path)
    to_queue(t)
    assert t.state()["steps"]["branches"] is True
    run("start", "--key", KEY, "--resume", "--config-json", json.dumps({"repos": []}),
        root=tmp_path)
    d = t.nxt()
    assert d["action"] == "branches", d


def test_checkpoint_records_auto_flag(tmp_path):
    t = ticket(tmp_path, auto=True)
    t.cp("CP1", "approved")
    assert t.state()["checkpoints"]["spec"]["auto"] is True


def test_spec_after_rejection_needs_fresh_spec(tmp_path):
    t = ticket(tmp_path, auto=False)
    finish_spec(t)
    assert t.nxt()["action"] == "checkpoint"
    fb = tmp_path / "fb.md"
    fb.write_text("redo", encoding="utf-8")
    t.cp("CP1", "rejected", feedback=fb)
    assert t.nxt()["tramo"] == "spec"
    age(t.folder / "spec.md")  # the redo only left the old spec.md
    t.finish("spec", "DONE")
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "spec" and d["attempt"] == 3, d


def test_derive_cost_source(tmp_path):
    t = ticket(tmp_path)
    t.cli("record", "--tramo", "spec", "--agent-id", "nope", "--late")
    assert t.state()["cost_source"] == "unavailable"
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--late")
    assert t.state()["cost_source"] == "estimate"  # one unavailable attempt + one transcript
    t2 = ticket(tmp_path / "b") if (tmp_path / "b").mkdir() is None else None
    t2.cli("record", "--tramo", "spec", "--agent-id", "r1", "--late")
    assert t2.state()["cost_source"] == "transcript"


def test_force_keeps_task_commits_and_retries(tmp_path):
    t = to_review(tmp_path)
    dispatch_and_finish(t, "repo-review-api", "BLOCKED", reason="x", verify="red",
                        task_commits="a1,b2", verify_retries=2)
    t.override("repo-review-api", "force")
    t.nxt()
    s = t.state()
    assert s["task_commits"]["api"] == ["a1", "b2"] and s["verify_retries"]["api"] == 2


def test_retry_override_reactivates_run(tmp_path):
    t = failed_twice(tmp_path)
    assert t.nxt()["status"] == "FAILED"
    s = t.state()
    assert s["last_error"] and s["runs"][-1]["status"] == "failed"
    t.override("level-api-0", "retry")
    s = t.state()
    assert s["last_error"] is None and "completed_at" not in s
    assert s["runs"][-1]["status"] == "active"


# ------------------------------------------- dispatched and record

PENDING = {"ok": True, "pending": True, "tramo": "spec",
           "reason": "no mark yet: interim notification, wait for the final one"}


def rc_cli(t, sub, *args):
    return run_rc(sub, "--key", KEY, "--run", t.rid, *args, root=t.root)


def test_dispatched_persists_agent_id(tmp_path):
    t = ticket(tmp_path); t.nxt()
    assert t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1") == \
        {"ok": True, "tramo": "spec", "agent_id": "r1"}
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")       # idempotent
    s = t.state()["tramos"]["spec"]
    assert s["agent_id"] == "r1" and s["agent_ids"] == [{"agent_id": "r1", "attempt": 1}]


def test_dispatched_replaces_other_id(tmp_path):
    t = ticket(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    out = t.cli("dispatched", "--tramo", "spec", "--agent-id", "i1")
    assert out["replaced"] == "r1" and out["agent_id"] == "i1"
    s = t.state()["tramos"]["spec"]
    assert s["agent_id"] == "i1" and [e["agent_id"] for e in s["agent_ids"]] == ["r1", "i1"]


def test_dispatched_on_not_dispatched_exits_2(tmp_path):
    t = ticket(tmp_path)
    rc, out = rc_cli(t, "dispatched", "--tramo", "plan", "--agent-id", "x")
    assert rc == 2 and out == {"error": "tramo plan is not dispatched"}


def test_new_dispatch_clears_agent_id(tmp_path):
    t = ticket(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    t.finish("spec", "FAILED", reason="boom")
    assert t.nxt()["attempt"] == 2
    s = t.state()["tramos"]["spec"]
    assert s["agent_id"] is None and s["agent_ids"] == [{"agent_id": "r1", "attempt": 1}]


def test_record_without_mark_is_pending(tmp_path):
    t = ticket(tmp_path); t.nxt()
    before = (t.folder / "state.json").read_bytes()
    assert t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "5") == PENDING
    assert (t.folder / "state.json").read_bytes() == before


def test_record_requires_agent_id_without_late(tmp_path):
    t = ticket(tmp_path); t.nxt(); t.finish("spec", "DONE")
    rc, out = rc_cli(t, "record", "--tramo", "spec")
    assert rc == 2 and "error" in out


def test_record_late_any_status_and_persisted_id(tmp_path):
    t = ticket(tmp_path)
    t.write("plan.md", make_plan(t.api, t.web)); t.cli("plan-tramos")
    t.cli("record", "--tramo", "level-api-0", "--agent-id", "r1", "--late")
    a = t.state()["tramos"]["level-api-0"]["attempts"][0]
    assert a["late"] is True and a["recorded_by"] == "record-late" and a["agent_id"] == "r1"
    t.nxt(); t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    t.cli("record", "--tramo", "spec", "--late")
    assert t.state()["tramos"]["spec"]["attempts"][0]["agent_id"] == "r1"


def test_record_late_without_any_id_exits_2(tmp_path):
    t = ticket(tmp_path); t.nxt()
    rc, out = rc_cli(t, "record", "--tramo", "spec", "--late")
    assert rc == 2 and out == {"error": "no agent id for tramo spec"}


def test_record_fields_notice_vs_transcript(tmp_path):
    t = ticket(tmp_path); t.nxt(); t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "999")
    a = t.state()["tramos"]["spec"]["attempts"][0]
    assert (a["tokens_notice"], a["tokens"], a["tokens_source"]) == (999, 999, "notice")
    assert a["tokens_transcript"] == 14720 and a["recorded_by"] == "record" and a["late"] is False


def test_record_upsert_and_q3(tmp_path):
    t = ticket(tmp_path); t.nxt(); t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1")
    a = t.state()["tramos"]["spec"]["attempts"][0]
    assert (a["tokens"], a["tokens_source"], a["tokens_notice"]) == (14720, "transcript", None)
    out = t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "78290")
    assert out["duplicate"] is True and out["updated"] is True
    assert t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "100")["updated"] is False
    assert t.cli("record", "--tramo", "spec", "--agent-id", "r1")["updated"] is False
    atts = t.state()["tramos"]["spec"]["attempts"]
    assert len(atts) == 1
    a = atts[0]
    assert (a["tokens_notice"], a["tokens"], a["tokens_source"]) == (78290, 78290, "notice")
    assert a["tokens_transcript"] == 14720 and a["cost_source"] == "transcript"


def test_record_agent_id_mismatch(tmp_path):
    t = ticket(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1"); t.finish("spec", "DONE")
    out = t.cli("record", "--tramo", "spec", "--agent-id", "i1")
    assert out["agent_id_mismatch"] == "r1"
    assert t.state()["tramos"]["spec"]["attempts"][0]["agent_id"] == "i1"


def test_record_attempt_number_from_dispatch(tmp_path):
    t = ticket(tmp_path); t.nxt()
    t.cli("dispatched", "--tramo", "spec", "--agent-id", "r1")
    t.finish("spec", "FAILED", reason="boom")
    assert t.nxt()["attempt"] == 2
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--late")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--late")
    mine = [a for a in t.state()["tramos"]["spec"]["attempts"] if a["agent_id"] == "r1"]
    assert len(mine) == 1 and mine[0]["attempt"] == 1


def test_tokens_by_source_with_legacy():
    st = {"tramos": {"a": {"attempts": [
        {"tokens": 100, "tokens_source": "notice", "cost_usd": 1.0, "cost_source": "transcript"},
        {"tokens": 50, "tokens_source": "transcript", "cost_usd": 1.0, "cost_source": "transcript"},
        {"tokens": 7, "cost_usd": 1.0, "cost_source": "transcript"}]}}}
    fad_tramo._derive(st)
    assert st["tokens_by_source"] == {"notice": 100, "transcript": 50, "legacy": 7}
    assert st["tokens_consumed"] == 157


def test_telemetry_totals_has_tokens_by_source(tmp_path):
    t = ticket(tmp_path); t.nxt(); t.finish("spec", "DONE")
    t.cli("record", "--tramo", "spec", "--agent-id", "r1", "--tokens", "999")
    tel = json.loads((t.rd / "telemetry.json").read_text(encoding="utf-8"))
    assert tel["totals"]["tokens_by_source"] == {"notice": 999, "transcript": 0, "legacy": 0}


def test_sprint_budget_by_source(tmp_path):
    for key, st in (("K-1", {"tokens_consumed": 400, "tokens_by_source":
                             {"notice": 300, "transcript": 100, "legacy": 0}}),
                    ("K-2", {"tokens_consumed": 500})):
        f = tmp_path / ".fad" / "runs" / key; f.mkdir(parents=True)
        (f / "state.json").write_text(json.dumps(st), encoding="utf-8")
    sp = tmp_path / ".fad" / "sprints" / "s1" / "sprint-state.json"; sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({"token_budget": 10000, "levels": {"0": {"tickets": ["K-1", "K-2"]}}}),
                  encoding="utf-8")
    out = run("sprint-budget", "--sprint-state", str(sp), root=tmp_path)
    exp = {"notice": 300, "transcript": 100, "legacy": 500}
    assert out["tokens_by_source"] == exp and out["tokens_consumed"] == 900
    assert json.loads(sp.read_text(encoding="utf-8"))["tokens_by_source"] == exp


def test_level_task_commits_merge_and_review_overwrites(tmp_path):
    t = queued(tmp_path); plan = f"plan-{KEY}-api.md"
    dispatch_and_finish(t, "level-api-0", "DONE", task_commits="a,b")
    t.controller(t.api, plan, [0])
    dispatch_and_finish(t, "level-api-1", "DONE", task_commits="b,c")
    t.controller(t.api, plan, [0, 1])
    d = t.nxt()
    assert d["tramo"] == "repo-review-api"
    assert t.state()["task_commits"]["api"] == ["a", "b", "c"]
    t.finish("repo-review-api", "DONE", verify="green", task_commits="x,y")
    t.nxt()
    assert t.state()["task_commits"]["api"] == ["x", "y"]


def test_level_without_task_commits_is_noop(tmp_path):
    t = queued(tmp_path); plan = f"plan-{KEY}-api.md"
    dispatch_and_finish(t, "level-api-0", "DONE", task_commits="a")
    t.controller(t.api, plan, [0])
    dispatch_and_finish(t, "level-api-1", "DONE")
    t.controller(t.api, plan, [0, 1])
    t.nxt()
    assert t.state()["task_commits"]["api"] == ["a"]


def test_ended_at_on_terminals(tmp_path):
    for name, build in (("dry", sc_dry_run_ticket), ("blk", review_blocked),
                        ("fail", failed_twice), ("cp3", None)):
        d = tmp_path / name; d.mkdir()
        if build is None:
            t = after_closure(d); t.nxt(); t.cp("CP3", "rejected"); t.nxt()
        else:
            t = build(d); t.nxt()
        assert t.state()["runs"][-1]["ended_at"], name


def test_close_keeps_ended_at(tmp_path):
    t = review_blocked(tmp_path); t.nxt()
    st = t.state(); st["runs"][-1]["ended_at"] = "2020-01-01T00:00:00Z"
    t.edit_state(runs=st["runs"])
    t.cli("close", "--status", "aborted")
    assert t.state()["runs"][-1]["ended_at"] == "2020-01-01T00:00:00Z"


def test_close_copies_cost_to_last_run(tmp_path):
    t = review_blocked(tmp_path); t.nxt()
    t.edit_state(cost_usd=2.5, cost_source="transcript")
    t.cli("phase-done", "--phase", "commit", "--jira-status-before", "En curso")
    t.cli("close", "--status", "completed")
    r = t.state()["runs"][-1]
    assert r["cost_usd"] == 2.5 and r["cost_source"] == "transcript"


def test_terminal_copies_cost_to_last_run(tmp_path):
    t = review_blocked(tmp_path)
    t.edit_state(cost_usd=3.0, cost_source="transcript")
    assert t.nxt()["status"] == "BLOCKED"
    r = t.state()["runs"][-1]
    assert r["cost_usd"] == 3.0 and r["cost_source"] == "transcript"


def test_close_without_cost_writes_no_key(tmp_path):
    t = review_blocked(tmp_path); t.nxt()
    t.cli("close", "--status", "aborted")
    r = t.state()["runs"][-1]
    assert "cost_usd" not in r and "cost_source" not in r


def test_override_retry_clears_ended_at(tmp_path):
    t = failed_twice(tmp_path); t.nxt()
    t.override("level-api-0", "retry")
    assert t.state()["runs"][-1]["ended_at"] is None


def test_override_force_reactivates_run(tmp_path):
    t = review_blocked(tmp_path)
    assert t.nxt()["status"] == "BLOCKED"
    t.override("repo-review-api", "force")
    s = t.state()
    assert s["runs"][-1]["status"] == "active" and s["runs"][-1]["ended_at"] is None
    assert s["last_error"] is None and "completed_at" not in s


# ------------------------------------------------------- review per task

from transcript_fixtures import write_agent  # noqa: E402


def review_tree(tp, monkeypatch, impl, rev, finished=True, root="lv1"):
    home = tp / "home"
    write_agent(home, root, agent_type="rogue-full-auto-dev:ticket-runner", finished=finished)
    for n in range(impl):
        write_agent(home, f"{root}-i{n}", parent=root, agent_type="rogue-workflow:implementer")
    for n in range(rev):
        write_agent(home, f"{root}-r{n}", parent=root, agent_type="rogue-workflow:reviewer")
    monkeypatch.setenv("FAD_CLAUDE_HOME", str(home))


def level0_done(tp, agent="lv1", controller=True, mark=True):
    t = queued(tp)
    assert t.nxt()["tramo"] == "level-api-0"
    if agent:
        t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", agent)
    if mark:
        t.finish("level-api-0", "DONE")
    if controller:
        t.controller(t.api, f"plan-{KEY}-api.md", [0])
    return t


def test_review_missing_blocks_when_finished(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=True)
    t = level0_done(tmp_path)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["attempt"] == 2
    assert d["feedback_file"]
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")  # no transcript
    t.finish("level-api-0", "DONE")
    assert t.nxt() == {"action": "stop", "status": "BLOCKED", "reason": "review_missing"}
    s = t.state()["tramos"]["level-api-0"]
    assert s["status"] == "blocked" and s["reason"] == "review_missing"
    assert s["review_counts"] == {"implementer": 1, "reviewer": 0, "need": 1}
    assert s["attempts"][0]["agent_id"] == "lv1"


def test_review_pending_waits_while_alive(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=False)
    t = level0_done(tmp_path)
    before = t.state()["dispatch_count"]
    wait = {"action": "wait", "tramo": "level-api-0", "reason": "review pending"}
    assert t.nxt() == wait and t.nxt() == wait
    s = t.state()
    assert s["tramos"]["level-api-0"]["status"] == "dispatched"
    assert s["tramos"]["level-api-0"]["attempts"] == [] and s["dispatch_count"] == before
    assert "review_counts" not in s["tramos"]["level-api-0"]


def test_review_meta_without_finished_remediates(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=None)
    t = level0_done(tmp_path)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["feedback_file"]


def test_review_complete_accepts(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 2, 2, finished=True)
    t = level0_done(tmp_path)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-1"


def test_review_counts_tasks_not_redispatched_implementers(tmp_path, monkeypatch):
    # level-api-0 has 1 task; rogue-workflow re-dispatched its implementer once.
    review_tree(tmp_path, monkeypatch, 2, 1, finished=True)
    t = level0_done(tmp_path)
    assert t.state()["tramos"]["level-api-0"]["tasks"] == 1
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-1"
    assert t.state()["tramos"]["level-api-0"]["status"] == "done"


def test_review_legacy_entry_without_tasks_keeps_implementer_rule(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 2, 1, finished=True)
    t = level0_done(tmp_path)
    st = t.state()
    del st["tramos"]["level-api-0"]["tasks"]
    t.edit_state(tramos=st["tramos"])
    assert t.nxt()["action"] == "dispatch"
    assert t.state()["tramos"]["level-api-0"]["review_counts"] == {
        "implementer": 2, "reviewer": 1, "need": 2}


def test_review_not_checked_outside_completed_levels(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=True)
    t = level0_done(tmp_path, controller=False)
    d = t.nxt()                                   # DONE without artifacts: retry, no check
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["attempt"] == 2
    assert "review_counts" not in t.state()["tramos"]["level-api-0"]


def test_review_check_applies_to_progress_acceptance(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=True)
    t = level0_done(tmp_path, mark=False)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["feedback_file"]


def test_review_without_evidence_accepts_with_warning(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0)
    for name, agent in (("ghost", "ghost"), ("noid", None)):
        d = tmp_path / name
        d.mkdir()
        t = level0_done(d, agent=agent)
        out = t.nxt_raw()
        assert out["tramo"] == "level-api-1"
        assert any(w["code"] == "review_evidence_unavailable" and w["tramo"] == "level-api-0"
                   for w in out["warnings"]), name


def test_override_force_after_review_missing(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, finished=True)
    t = level0_done(tmp_path)
    assert t.nxt()["action"] == "dispatch"
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    assert t.nxt()["reason"] == "review_missing"
    t.override("level-api-0", "force")
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-1"
    s = t.state()
    assert s["tramos"]["level-api-0"]["status"] == "done" and s["runs"][-1]["status"] == "active"


def test_review_counts_current_attempt_after_retry(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 1, root="lv1")
    review_tree(tmp_path, monkeypatch, 1, 1, root="lv2")
    t = level0_done(tmp_path, agent="lv1", controller=False, mark=False)
    d = t.nxt()                                   # no mark, no progress: retry
    assert d["tramo"] == "level-api-0" and d["attempt"] == 2
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    assert t.nxt()["tramo"] == "level-api-1"
    s = t.state()["tramos"]["level-api-0"]
    assert s["status"] == "done"
    assert s["review_counts"] == {"implementer": 2, "reviewer": 1, "need": 1}
    assert not s.get("review_remediated") and s["feedback_file"] is None


def test_review_remediation_redispatches_once(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, root="lv1")
    review_tree(tmp_path, monkeypatch, 0, 1, root="lv2")
    t = level0_done(tmp_path)
    before = t.state()["dispatch_count"]
    d = t.nxt()
    fb = t.rd / "feedback" / "review-level-api-0-1.md"
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["attempt"] == 2
    assert d["feedback_file"] == str(fb)
    text = fb.read_text(encoding="utf-8")
    assert "implementer: 1" in text and "reviewer: 0" in text and "need: 1" in text
    assert "Resume the level; do not re-implement; complete the pending reviews." in text
    s = t.state()
    lv = s["tramos"]["level-api-0"]
    assert lv["review_remediated"] is True and lv["no_progress"] == 0
    assert lv["review_counts"] == {"implementer": 1, "reviewer": 0, "need": 1}
    assert lv["attempts"][0]["agent_id"] == "lv1" and s["dispatch_count"] == before + 1
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    assert t.nxt()["tramo"] == "level-api-1"
    lv = t.state()["tramos"]["level-api-0"]
    assert lv["status"] == "done" and lv["feedback_file"] is None
    assert lv["review_counts"] == {"implementer": 1, "reviewer": 1, "need": 1}


def test_remediation_only_once_across_resume(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 0, root="lv1")
    t = level0_done(tmp_path)
    (tmp_path / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 100, "session_id": None}),
        encoding="utf-8")                         # substitute 620000 > limit: cut
    assert t.nxt()["action"] == "cut"
    lv = t.state()["tramos"]["level-api-0"]
    assert lv["review_remediated"] is True and lv["status"] == "pending"
    fb = lv["feedback_file"]
    run("session-reset", root=tmp_path)
    run("start", "--key", KEY, "--resume", "--config-json", json.dumps({"repos": []}),
        root=tmp_path)
    assert t.nxt()["action"] == "branches"
    t.cli("ack", "--step", "branches")
    d = t.nxt()
    assert d["tramo"] == "level-api-0" and d["attempt"] == 2 and d["feedback_file"] == fb
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")  # no transcript
    t.finish("level-api-0", "DONE")
    assert t.nxt() == {"action": "stop", "status": "BLOCKED", "reason": "review_missing"}
    lv = t.state()["tramos"]["level-api-0"]
    assert lv["review_counts"] == {"implementer": 1, "reviewer": 0, "need": 1}
    assert len(list((t.rd / "feedback").glob("review-level-api-0-*.md"))) == 1


def test_no_implementers_warns_and_accepts(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 0, 0)
    t = level0_done(tmp_path)
    out = t.nxt_raw()
    assert out["tramo"] == "level-api-1"
    assert any(w["code"] == "no_implementers" and w["tramo"] == "level-api-0"
               for w in out["warnings"])
    s = t.state()["tramos"]["level-api-0"]
    assert s["status"] == "done" and s["review_counts"] == {"implementer": 0, "reviewer": 0, "need": 0}
    lines = (t.folder / "run.log").read_text(encoding="utf-8")
    assert '"no_implementers"' in lines


# ------------------------------------------------------------ parent context limit

def parent_at(t, tp, monkeypatch, model, context):
    home = tp / "home"
    write_parent(home, "sess-p", model, context)
    monkeypatch.setenv("FAD_CLAUDE_HOME", str(home))
    (tp / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 1, "session_id": "sess-p"}), encoding="utf-8")


def test_default_tramos_values():
    d = fad_tramo.DEFAULT_TRAMOS
    assert d["parent_context_limit"] is None and d["parent_context_fraction"] == 0.75
    assert d["context_window"] is None


def test_cut_default_window(tmp_path, monkeypatch):
    t = ticket(tmp_path); parent_at(t, tmp_path, monkeypatch, "claude-haiku-5-5", 160000)
    assert t.nxt() == {"action": "cut", "reason": "parent context", "context": 160000,
                       "limit": 150000, "model": "claude-haiku-5-5", "window": 200000,
                       "source": "transcript",
                       "window_source": "default"}


def test_no_cut_with_model_window(tmp_path, monkeypatch):
    t = ticket(tmp_path); parent_at(t, tmp_path, monkeypatch, "claude-opus-5-5", 160000)
    assert t.nxt()["action"] == "dispatch"


def test_no_cut_with_1m_suffix(tmp_path, monkeypatch):
    t = ticket(tmp_path); parent_at(t, tmp_path, monkeypatch, "claude-opus-5-5[1m]", 160000)
    assert t.nxt()["action"] == "dispatch"


def test_config_window_wins(tmp_path, monkeypatch):
    t = ticket(tmp_path, tramos={"context_window": 1000000})
    parent_at(t, tmp_path, monkeypatch, "claude-opus-5-5", 160000)
    assert t.nxt()["action"] == "dispatch"
    d = tmp_path / "b"; d.mkdir()
    t2 = ticket(d, tramos={"context_window": 300000})
    parent_at(t2, d, monkeypatch, "claude-opus-5-5[1m]", 260000)
    cut = t2.nxt()
    assert (cut["action"], cut["window"], cut["limit"]) == ("cut", 300000, 225000)
    assert cut["window_source"] == "config"


def test_absolute_limit_wins(tmp_path, monkeypatch):
    t = ticket(tmp_path, tramos={"parent_context_limit": 150000, "context_window": 1000000})
    parent_at(t, tmp_path, monkeypatch, "claude-opus-5-5", 160000)
    cut = t.nxt()
    assert (cut["action"], cut["limit"], cut["window"]) == ("cut", 150000, 1000000)
    assert cut["window_source"] == "config"


def test_cut_window_source_suffix(tmp_path, monkeypatch):
    t = ticket(tmp_path); parent_at(t, tmp_path, monkeypatch, "claude-haiku-5-5[1m]", 800000)
    cut = t.nxt()
    assert (cut["action"], cut["window"], cut["limit"], cut["window_source"]) ==         ("cut", 1000000, 750000, "suffix")


def test_fraction_from_config(tmp_path, monkeypatch):
    t = ticket(tmp_path, tramos={"parent_context_fraction": 0.5})
    parent_at(t, tmp_path, monkeypatch, "claude-haiku-5-5", 120000)
    cut = t.nxt()
    assert (cut["action"], cut["limit"]) == ("cut", 100000)


def test_substitute_without_transcript(tmp_path):
    t = ticket(tmp_path)
    (tmp_path / ".fad" / "parent-session.json").write_text(
        json.dumps({"started_at": "x", "dispatches": 22, "session_id": None}), encoding="utf-8")
    assert t.nxt() == {"action": "cut", "reason": "parent context", "context": 152000,
                       "limit": 150000, "model": None, "window": 200000, "source": "substitute",
                       "window_source": "default"}


def test_legacy_state_keeps_absolute_limit(tmp_path, monkeypatch):
    t = ticket(tmp_path)
    tc = t.state()["tramos_config"]
    tc["parent_context_limit"] = 150000
    tc.pop("parent_context_fraction"); tc.pop("context_window")   # 0.15.x shape
    t.edit_state(tramos_config=tc)
    parent_at(t, tmp_path, monkeypatch, "claude-opus-5-5[1m]", 160000)
    cut = t.nxt()
    assert (cut["action"], cut["limit"]) == ("cut", 150000)


# ------------------------------------------------------------ reason cleanup

def test_retry_override_clears_reason(tmp_path):
    t = failed_twice(tmp_path)
    assert t.nxt()["status"] == "FAILED"
    assert t.state()["tramos"]["level-api-0"]["reason"] == "boom"
    t.override("level-api-0", "retry")
    assert "reason" not in t.state()["tramos"]["level-api-0"]

def test_force_accept_clears_reason(tmp_path):
    t = review_blocked(tmp_path)
    assert t.nxt()["status"] == "BLOCKED"
    t.override("repo-review-api", "force")
    t.nxt()
    s = t.state()["tramos"]["repo-review-api"]
    assert s["status"] == "done" and "reason" not in s

def test_requeue_clears_reason(tmp_path):
    rd = tmp_path / "rd"; (rd / "marks").mkdir(parents=True)
    t = {"status": "dispatched", "reason": "old"}
    fad_tramo._requeue(rd, "level-api-0", t)
    assert t == {"status": "pending"}

def test_attempt_archived_documented():
    assert "index of the archived mark" in fad_tramo.cmd_override.__doc__


# ------------------------------------------------------------ partial progress
GIT = ["git", "-c", "user.name=fad", "-c", "user.email=fad@example.invalid"]

def git_init(path, commit=True):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    subprocess.run([*GIT, "-C", str(path), "init", "-q"], check=True)
    if commit:
        git_commit(path, "init")

def git_commit(path, name):
    Path(path, name).write_text(name, encoding="utf-8")
    subprocess.run([*GIT, "-C", str(path), "add", name], check=True)
    subprocess.run([*GIT, "-C", str(path), "commit", "-q", "-m", name], check=True)

def git_head(path):
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()

def level0_git(tp, commit=True):
    """Queue ready, api is a git repo, level-api-0 dispatched to agent lv1."""
    t = queued(tp)
    git_init(t.api, commit=commit)
    d = t.nxt()
    assert d["tramo"] == "level-api-0" and d["attempt"] == 1, d
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv1")
    return t

def log_events(t):
    return [json.loads(l) for l in (t.folder / "run.log").read_text(encoding="utf-8").splitlines()]


def test_level_dispatch_stores_head_sha(tmp_path):
    t = level0_git(tmp_path)
    assert t.state()["tramos"]["level-api-0"]["head_sha"] == git_head(t.api)

def test_level_partial_progress_redispatches(tmp_path):
    t = level0_git(tmp_path)
    first = t.state()["tramos"]["level-api-0"]["head_sha"]
    count = t.state()["dispatch_count"]
    git_commit(t.api, "task1"); git_commit(t.api, "task2")
    d = t.nxt()                                     # no mark, level not closed
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["attempt"] == 2
    assert d["partial_progress"] == {"commits": 2}
    s = t.state()
    lv = s["tramos"]["level-api-0"]
    assert lv["no_progress"] == 0 and s["dispatch_count"] == count + 1
    assert lv["head_sha"] == git_head(t.api) != first
    a = lv["attempts"][0]
    assert (a["agent_id"], a["attempt"], a["head_sha"]) == ("lv1", 1, first)
    assert any(e["event"] == "partial_progress" and e["phase"] == "engine"
               and e["tramo"] == "level-api-0" and e["detail"] == {"commits": 2}
               for e in log_events(t))

def test_level_partial_then_no_commits_counts_no_progress(tmp_path):
    t = level0_git(tmp_path)
    git_commit(t.api, "task1")
    assert t.nxt()["partial_progress"] == {"commits": 1}
    d = t.nxt()                                     # attempt 2: no new commits
    assert d["attempt"] == 3 and "partial_progress" not in d
    assert t.state()["tramos"]["level-api-0"]["no_progress"] == 1
    assert t.nxt() == {"action": "stop", "status": "FAILED", "reason": "no progress"}

def test_level_done_mark_not_closed_with_commits_is_partial(tmp_path):
    t = level0_git(tmp_path)
    git_commit(t.api, "task1")
    t.finish("level-api-0", "DONE")                 # checkpoint never closed the level
    assert t.nxt()["partial_progress"] == {"commits": 1}

def test_level_closed_accepts_without_partial(tmp_path):
    t = level0_git(tmp_path)
    git_commit(t.api, "task1")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    d = t.nxt()
    assert d["tramo"] == "level-api-1" and "partial_progress" not in d

def test_level_no_head_sha_counts_no_progress(tmp_path):
    t = level0_git(tmp_path, commit=False)          # repo without commits: HEAD unborn
    assert t.state()["tramos"]["level-api-0"]["head_sha"] is None
    assert any(w["code"] == "git_unavailable" and w["tramo"] == "level-api-0"
               for w in t.warnings)
    git_commit(t.api, "task1")                      # commits after the dispatch do not count
    d = t.nxt()
    assert d["attempt"] == 2 and "partial_progress" not in d
    assert t.state()["tramos"]["level-api-0"]["no_progress"] == 1

def test_level_not_a_repo_warns_git_unavailable(tmp_path):
    t = queued(tmp_path)                            # api is a plain directory
    out = t.nxt_raw()
    assert out["tramo"] == "level-api-0"
    w = next(w for w in out["warnings"] if w["code"] == "git_unavailable")
    assert w["tramo"] == "level-api-0" and w["message"]
    assert any(e["event"] == "git_unavailable" for e in log_events(t))
    d = t.nxt()
    assert d["attempt"] == 2 and "partial_progress" not in d
    assert t.state()["tramos"]["level-api-0"]["no_progress"] == 1

def test_level_commits_since_unavailable_warns(tmp_path):
    t = level0_git(tmp_path)
    s = t.state(); s["tramos"]["level-api-0"]["head_sha"] = "0" * 40   # unknown sha
    t.edit_state(tramos=s["tramos"])
    git_commit(t.api, "task1")
    out = t.nxt_raw()
    assert out["attempt"] == 2 and "partial_progress" not in out
    assert any(w["code"] == "git_unavailable" for w in out["warnings"])
    assert t.state()["tramos"]["level-api-0"]["no_progress"] == 1

def test_legacy_level_without_head_sha_key(tmp_path):    # state from 0.16.x
    t = level0_git(tmp_path)
    s = t.state(); s["tramos"]["level-api-0"].pop("head_sha")
    t.edit_state(tramos=s["tramos"])
    git_commit(t.api, "task1")
    d = t.nxt()
    assert d["attempt"] == 2 and "partial_progress" not in d
    assert t.state()["tramos"]["level-api-0"]["no_progress"] == 1

def test_level_head_sha_uses_worktree(tmp_path):
    wt = tmp_path / "wt-api"; wt.mkdir()
    t = ticket(tmp_path, worktrees={"api": str(wt)})
    to_queue(t)
    git_init(wt)
    assert t.nxt()["repo_path"] == str(wt)
    assert t.state()["tramos"]["level-api-0"]["head_sha"] == git_head(wt)


def test_closure_stale_ac_review_not_accepted(tmp_path):
    t = at_closure(tmp_path, auto=True)
    t.write("ac-review.md", "# old\n", old=True)       # left by a previous attempt
    dispatch_and_finish(t, "closure", "DONE")
    t.write("diff.patch", "diff --git a b\n")
    d = t.nxt()
    assert d["tramo"] == "closure" and d["attempt"] == 2
    assert t.state()["tramos"]["closure"]["no_progress"] == 1
    t.write("ac-review.md", "# AC review\n")
    t.write("diff.patch", "diff --git a b\n")
    t.finish("closure", "DONE")
    assert t.nxt() == {"action": "checkpoint", "cp": "CP3"}


def test_closure_ac_review_under_run_dir_not_accepted(tmp_path):
    t = at_closure(tmp_path, auto=True)
    dispatch_and_finish(t, "closure", "DONE")
    t.write("diff.patch", "diff --git a b\n")
    (t.rd / "ac-review.md").write_text("# AC review\n", encoding="utf-8")
    d = t.nxt()
    assert d["tramo"] == "closure" and d["attempt"] == 2


def test_closure_dispatch_carries_repo_reviews(tmp_path):
    t = to_review(tmp_path)
    lv = t.nxt()
    assert lv["tramo"] == "repo-review-api" and lv["repo_reviews"] is None
    t.finish("repo-review-api", "DONE", verify="green", verify_retries=1)
    for q in t.state()["tramo_queue"]:
        if q["repo_id"] == "web":
            t.override(q["tramo"], "force")
    d = t.nxt()
    assert d["tramo"] == "closure"
    assert d["repo_reviews"] == [
        {"repo_id": "api", "verify": "green", "verify_retries": 1},
        {"repo_id": "web", "verify": None, "verify_retries": 0}]
    assert t.state()["verify"] == {"api": "green", "web": None}


def test_closure_repo_reviews_on_legacy_state(tmp_path):  # compat 0.16.x
    t = at_closure(tmp_path)
    st = t.state()
    st.pop("verify", None)
    (t.folder / "state.json").write_text(json.dumps(st), encoding="utf-8")
    d = t.nxt()
    assert d["tramo"] == "closure"
    assert [r["verify"] for r in d["repo_reviews"]] == [None, None]


# ------------------------------------------------------------ reusable plan
def make_git_repo(path, branch="main"):
    git_init(path, commit=False)
    subprocess.run([*GIT, "-C", str(path), "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
                   check=True)
    git_commit(path, "init")


def restart(t):
    t.rid = run("start", "--key", KEY, "--config-json", json.dumps(t.cfg),
                root=t.root)["run_id"]
    t.rd = fad_tramo.run_dir(t.folder, t.rid)


def reusable_setup(tp):
    t = ticket(tp, dry_run=True, base_branch="main")
    make_git_repo(t.api); make_git_repo(t.web)
    to_plan_dispatch(t); finish_plan(t)
    assert t.nxt()["cp"] == "CP2"
    t.cp("CP2", "approved")
    assert t.nxt()["reason"] == "completed_dry_run"
    for f in ("spec.md", "plan.md", "plan-deps.md"):
        age(t.folder / f)
    restart(t)
    return t


def reused_plan_dispatch(t, rewrite_spec=False):
    d = t.nxt()
    assert d["tramo"] == "spec" and d["plan_reusable"] is None, d
    if rewrite_spec:
        t.write("spec.md")
    t.finish("spec", "DONE")
    assert t.nxt()["cp"] == "CP1"
    t.cp("CP1", "approved")
    return t.nxt()


def test_fresh_plan_records_base_sha(tmp_path):
    t = ticket(tmp_path, dry_run=True, base_branch="main")
    make_git_repo(t.api); make_git_repo(t.web)
    to_plan_dispatch(t); finish_plan(t)
    assert t.nxt()["cp"] == "CP2"
    s = t.state()
    assert s["base_sha"] == {"api": fad_git.ref_sha(t.api, "main"),
                             "web": fad_git.ref_sha(t.web, "main")}
    assert s["tramos"]["spec"]["reused"] is False


def test_start_inherits_base_sha_and_plan_reusable(tmp_path):  # start -> start
    t = reusable_setup(tmp_path)
    base = t.state()["base_sha"]
    assert set(base) == {"api", "web"}
    d = reused_plan_dispatch(t)
    assert d["tramo"] == "plan" and d["plan_reusable"] is True
    s = t.state()
    assert s["tramos"]["spec"]["reused"] is True and s["tramos"]["plan"]["plan_reusable"] is True
    t.finish("plan", "DONE")                     # plan files untouched (not fresh)
    assert t.nxt() == {"action": "checkpoint", "cp": "CP2"}
    assert t.state()["base_sha"] == base


def test_plan_not_reusable_when_base_ref_missing(tmp_path):
    t = reusable_setup(tmp_path)
    subprocess.run(["git", "-C", t.api, "branch", "-m", "main", "gone"], check=True)
    d = reused_plan_dispatch(t)
    assert d["tramo"] == "plan" and d["plan_reusable"] is False
    assert any(w["code"] == "git_unavailable" for w in t.warnings)
    t.finish("plan", "DONE")                     # stale files: must be regenerated
    d2 = t.nxt()
    assert d2["tramo"] == "plan" and d2["attempt"] == 2


def test_plan_not_reusable_when_base_moved(tmp_path):
    t = reusable_setup(tmp_path)
    git_commit(t.web, "base-moved")
    assert reused_plan_dispatch(t)["plan_reusable"] is False


def test_plan_not_reusable_when_spec_rewritten(tmp_path):
    t = reusable_setup(tmp_path)
    d = reused_plan_dispatch(t, rewrite_spec=True)
    assert t.state()["tramos"]["spec"]["reused"] is False and d["plan_reusable"] is False


def test_reused_plan_rechecks_base_on_accept(tmp_path):
    t = reusable_setup(tmp_path)
    assert reused_plan_dispatch(t)["plan_reusable"] is True
    git_commit(t.api, "base-moved")
    t.finish("plan", "DONE")
    d = t.nxt()
    assert d["tramo"] == "plan" and d["attempt"] == 2


def test_base_ref_resolution(tmp_path):
    rf = tmp_path / ".fad" / "runs" / KEY
    rf.mkdir(parents=True)
    (rf / "sprint-context.yml").write_text(
        "sprint_id: 7\nbase_branch: \"sprint/s1\"  # sprint\npr_target: develop\n",
        encoding="utf-8")
    repos = [{"id": "api", "path": "x", "base_branch": "develop"}, {"id": "web", "path": "y"}]
    st = {"sprint_context_file": f".fad/runs/{KEY}/sprint-context.yml", "repos": repos}
    assert fad_tramo._base_ref(st, rf, "api") == "sprint/s1"
    st["sprint_context_file"] = str(rf / "sprint-context.yml")
    assert fad_tramo._base_ref(st, rf, "api") == "sprint/s1"
    st["sprint_context_file"] = None
    assert fad_tramo._base_ref(st, rf, "api") == "develop"
    assert fad_tramo._base_ref(st, rf, "web") is None
    st["sprint_context_file"] = str(rf / "missing.yml")
    assert fad_tramo._base_ref(st, rf, "api") == "develop"
    # sprint-context.yml at the project root, no sprint_context_file
    (tmp_path / "sprint-context.yml").write_text("base_branch: sprint/root\n", encoding="utf-8")
    st["sprint_context_file"] = None
    assert fad_tramo._base_ref(st, rf, "api") == "sprint/root"
    st["sprint_context_file"] = str(rf / "missing.yml")
    assert fad_tramo._base_ref(st, rf, "api") == "sprint/root"


def test_record_base_sha_drops_stale_inherited_sha(tmp_path, monkeypatch):
    rf = tmp_path / ".fad" / "runs" / KEY
    rf.mkdir(parents=True)
    st = {"repos": [{"id": "api", "path": "x"}], "base_sha": {"api": "old"}}
    monkeypatch.setattr(fad_tramo, "_plan_repos", lambda state, r: ["api"])
    fad_tramo._record_base_sha(st, rf)               # no base_branch -> ref None
    assert "api" not in st["base_sha"]
    st["repos"][0]["base_branch"] = "gone"
    st["base_sha"]["api"] = "old"
    monkeypatch.setattr(fad_tramo.fad_git, "ref_sha", lambda p, r: None)
    fad_tramo._record_base_sha(st, rf)               # ref unresolvable
    assert "api" not in st["base_sha"]


def test_no_base_branch_never_reusable_without_warnings(tmp_path):  # compat
    t = ticket(tmp_path)                         # cfg without base_branch
    t.write("spec.md", old=True)
    t.nxt(); t.finish("spec", "DONE")
    assert t.nxt()["cp"] == "CP1"
    t.cp("CP1", "approved")
    t.write("plan.md", "x", old=True); t.write("plan-deps.md", "---DEPS---\n", old=True)
    out = t.nxt_raw()
    assert out["tramo"] == "plan" and out["plan_reusable"] is False
    assert "warnings" not in out


def _cut_attempt_tree(tmp_path, monkeypatch, rev2):
    # attempt 1 (lv1) cut mid-level with its commits and 1 reviewer
    review_tree(tmp_path, monkeypatch, 1, 1, finished=True, root="lv1")
    review_tree(tmp_path, monkeypatch, 0, rev2, finished=True, root="lv2")
    t = level0_git(tmp_path)
    git_commit(t.api, "task1")
    d = t.nxt()                                   # partial progress -> attempt 2
    assert d["attempt"] == 2 and d["partial_progress"] == {"commits": 1}
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    return t

def test_review_ignores_reviewers_of_cut_attempt(tmp_path, monkeypatch):
    t = _cut_attempt_tree(tmp_path, monkeypatch, 0)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["tramo"] == "level-api-0" and d["feedback_file"]
    assert t.state()["tramos"]["level-api-0"]["review_counts"] == {
        "implementer": 1, "reviewer": 0, "need": 1}

def test_review_counts_reviewers_of_current_attempt(tmp_path, monkeypatch):
    t = _cut_attempt_tree(tmp_path, monkeypatch, 1)
    t.nxt()
    assert t.state()["tramos"]["level-api-0"]["review_counts"] == {
        "implementer": 1, "reviewer": 1, "need": 1}

def test_review_legacy_agent_ids_without_attempt_sum_all(tmp_path, monkeypatch):
    review_tree(tmp_path, monkeypatch, 1, 1, finished=True, root="lv1")
    review_tree(tmp_path, monkeypatch, 0, 0, finished=True, root="lv2")
    t = {"tasks": 1, "attempt": 2, "agent_id": "lv2",
         "agent_ids": [{"agent_id": "lv1"}, {"agent_id": "lv2"}]}   # legacy: no "attempt"
    state = {}
    assert fad_tramo._review_gate(state, tmp_path, tmp_path, "level-api-0", t, 0.0) is None
    assert t["review_counts"] == {"implementer": 1, "reviewer": 1, "need": 1}


def _set_tasks(t, n):
    st = t.state()
    st["tramos"]["level-api-0"]["tasks"] = n
    t.edit_state(tramos=st["tramos"])


def test_review_remediation_adds_up_with_remediated_attempt(tmp_path, monkeypatch):
    # 2 tasks: attempt 1 has 2 implementers and 1 reviewer; the remediation adds 1
    review_tree(tmp_path, monkeypatch, 2, 1, root="lv1")
    review_tree(tmp_path, monkeypatch, 0, 1, root="lv2")
    t = level0_done(tmp_path)
    _set_tasks(t, 2)
    d = t.nxt()
    assert d["action"] == "dispatch" and d["attempt"] == 2 and d["feedback_file"]
    assert t.state()["tramos"]["level-api-0"]["review_base_attempt"] == 1
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    assert t.nxt()["tramo"] == "level-api-1"
    lv = t.state()["tramos"]["level-api-0"]
    assert lv["status"] == "done"
    assert lv["review_counts"] == {"implementer": 2, "reviewer": 2, "need": 2}


def _cut_then_remediate(tmp_path, monkeypatch, rev1, rev2, rev3):
    review_tree(tmp_path, monkeypatch, 2, rev1, finished=True, root="lv1")
    review_tree(tmp_path, monkeypatch, 0, rev2, finished=True, root="lv2")
    review_tree(tmp_path, monkeypatch, 0, rev3, finished=True, root="lv3")
    t = level0_git(tmp_path)
    _set_tasks(t, 2)
    git_commit(t.api, "task1")
    d = t.nxt()                                   # cut with progress -> attempt 2
    assert d["attempt"] == 2 and d["partial_progress"] == {"commits": 1}
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv2")
    t.finish("level-api-0", "DONE")
    t.controller(t.api, f"plan-{KEY}-api.md", [0])
    d = t.nxt()                                   # reviews missing -> remediation
    assert d["action"] == "dispatch" and d["attempt"] == 3 and d["feedback_file"]
    t.cli("dispatched", "--tramo", "level-api-0", "--agent-id", "lv3")
    t.finish("level-api-0", "DONE")
    return t


def test_review_remediation_completes_partial_reviews_of_resumed_attempt(tmp_path, monkeypatch):
    t = _cut_then_remediate(tmp_path, monkeypatch, 1, 1, 1)
    assert t.nxt()["tramo"] == "level-api-1"
    lv = t.state()["tramos"]["level-api-0"]
    assert lv["status"] == "done" and lv["review_counts"]["reviewer"] == 2


def test_review_remediation_still_ignores_cut_attempt_reviewers(tmp_path, monkeypatch):
    t = _cut_then_remediate(tmp_path, monkeypatch, 1, 0, 1)
    assert t.nxt() == {"action": "stop", "status": "BLOCKED", "reason": "review_missing"}


# ---- presented_at / wait_seconds ----

def _clock(monkeypatch, ts):
    monkeypatch.setattr(fad_tramo, "now_iso", lambda: ts[0])


def _at_cp1(t):
    t.nxt()
    t.write("spec.md", "# Spec\n")
    t.finish("spec", "DONE")
    out = t.nxt()
    assert out["action"] == "checkpoint" and out["cp"] == "CP1", out


def test_wait_seconds_counts_presented_to_approved(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    _at_cp1(t)
    assert t.state()["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"
    clk[0] = "2026-01-01T10:05:00Z"
    assert t.nxt()["action"] == "checkpoint"  # second next keeps the seal
    assert t.state()["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"
    clk[0] = "2026-01-01T10:10:00Z"
    t.cp("CP1", "approved")
    s = t.state()
    assert s["wait_seconds"] == 600
    assert s["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"


def test_checkpoint_recorded_twice_counts_wait_once(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    _at_cp1(t)
    clk[0] = "2026-01-01T10:10:00Z"
    t.cp("CP1", "approved")
    clk[0] = "2026-01-01T10:20:00Z"
    t.cp("CP1", "approved")
    s = t.state()
    assert s["wait_seconds"] == 600
    assert s["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"


def _resume(t, *extra):
    return run("start", "--key", KEY, "--config-json", json.dumps(t.cfg), "--resume",
               *extra, root=t.root)


def test_resume_until_cp3_adds_wait_then_cp3_only_own_interval(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    t.edit_state(current_phase="checkpoint-diff",
                 unattended={"mode": "until_cp3", "handle": "h", "since": clk[0]},
                 checkpoints={"spec": {"result": "approved", "at": clk[0], "auto": False},
                              "plan": {"result": "approved", "at": clk[0], "auto": False},
                              "diff": None})
    clk[0] = "2026-01-01T11:00:00Z"
    assert _resume(t)["resumed"] is True
    s = t.state()
    assert s["wait_seconds"] == 3600 and "unattended" not in s
    # CP3 presented at 11:00 and approved at 11:10 adds only its own 600 s
    s["checkpoints"]["diff"] = {"presented_at": clk[0]}
    (t.folder / "state.json").write_text(json.dumps(s), encoding="utf-8")
    clk[0] = "2026-01-01T11:10:00Z"
    t.cp("CP3", "approved")
    assert t.state()["wait_seconds"] == 4200


def test_resume_after_crash_adds_no_wait(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    t.edit_state(current_phase="implement",
                 unattended={"mode": "until_cp3", "handle": "h", "since": clk[0]})
    clk[0] = "2026-01-01T12:00:00Z"
    _resume(t)
    assert not t.state().get("wait_seconds")


def test_resume_with_pending_decision_adds_wait(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    t.edit_state(pending_decision={"question": "q", "options": ["a", "b"], "at": clk[0],
                                   "source": "po-choice"},
                 checkpoints={"spec": None, "plan": None, "diff": None})
    clk[0] = "2026-01-01T10:30:00Z"
    _resume(t)
    assert t.state()["wait_seconds"] == 1800


def test_resume_twice_with_pending_decision_counts_wait_once(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    t.edit_state(pending_decision={"question": "q", "options": ["a", "b"], "at": clk[0],
                                   "source": "po-choice"},
                 checkpoints={"spec": None, "plan": None, "diff": None})
    clk[0] = "2026-01-01T12:00:00Z"
    _resume(t)
    assert t.state()["wait_seconds"] == 7200
    assert t.state()["wait_counted_until"] == "2026-01-01T12:00:00Z"
    # crash before pending-decision --clear: the second interval is not human wait
    clk[0] = "2026-01-01T15:00:00Z"
    _resume(t)
    assert t.state()["wait_seconds"] == 7200


def test_resume_after_crash_at_presented_checkpoint_counts_wait_once(tmp_path, monkeypatch):
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = ticket(tmp_path)
    _at_cp1(t)  # CP1 presented at 10:00, then the session crashes
    assert t.state()["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"
    clk[0] = "2026-01-01T12:00:00Z"
    assert _resume(t)["resumed"] is True
    assert not t.state().get("wait_seconds")  # the resume adds nothing on its own
    assert t.nxt()["action"] == "checkpoint"
    assert t.state()["checkpoints"]["spec"]["presented_at"] == "2026-01-01T10:00:00Z"
    clk[0] = "2026-01-01T12:10:00Z"
    t.cp("CP1", "approved")
    assert t.state()["wait_seconds"] == 7800


def test_auto_checkpoint_adds_no_wait(tmp_path, monkeypatch):
    # in --auto only CP3 is presented (CP1/CP2 are auto-approved), so use it
    clk = ["2026-01-01T10:00:00Z"]
    _clock(monkeypatch, clk)
    t = after_closure(tmp_path, auto=True)
    assert t.nxt() == {"action": "checkpoint", "cp": "CP3"}
    assert t.state()["checkpoints"]["diff"]["presented_at"] == "2026-01-01T10:00:00Z"
    clk[0] = "2026-01-01T10:00:04Z"
    t.cp("CP3", "approved")
    s = t.state()
    assert int(s.get("wait_seconds") or 0) == 0
    assert s["checkpoints"]["diff"]["presented_at"] == "2026-01-01T10:00:00Z"


# ---- ac review ----

AC_6_OF_6_SAYS_5 = """# Acceptance Criteria Review — K-1

**Verifiable coverage:** 5 of 6 criteria confirmed from code

## Verified criteria ✅

- ✅ **a** — x
- ✅ **b** — x
- ✅ **c** — x
- ✅ **d** — x
- ✅ **e** — x
- ✅ **f** — mentions ❓ inline, still verified

## Criteria requiring human review ❓
"""


def test_record_closure_rewrites_coverage_and_counts(tmp_path):
    t = at_closure(tmp_path, auto=True)
    dispatch_and_finish(t, "closure", "DONE")
    t.write("diff.patch", "diff --git a b\n")
    p = t.write("ac-review.md", AC_6_OF_6_SAYS_5)
    t.cli("record", "--tramo", "closure", "--agent-id", "c1")
    assert t.state()["ac_review"] == {"verified": 6, "needs_human_review": 0}
    text = p.read_text(encoding="utf-8")
    assert "**Verifiable coverage:** 6/6\n" in text
    assert "5 of 6" not in text


def test_normalize_ac_review_mixed_and_idempotent(tmp_path):
    rf = tmp_path
    p = rf / "ac-review.md"
    p.write_text("# R\n\n**Verifiable coverage:** 9 of 9 criteria confirmed from code\n\n"
                 "- ✅ one\n- ✅ two\n  * ❓ three\nplain ✅ text\n", encoding="utf-8")
    state = {}
    assert fad_tramo._normalize_ac_review(rf, state) is True
    assert state["ac_review"] == {"verified": 2, "needs_human_review": 1}
    first = p.read_text(encoding="utf-8")
    assert "**Verifiable coverage:** 2/3\n" in first
    assert fad_tramo._normalize_ac_review(rf, state) is True
    assert p.read_text(encoding="utf-8") == first


def test_normalize_ac_review_missing_file_or_line_changes_nothing(tmp_path):
    state = {}
    assert fad_tramo._normalize_ac_review(tmp_path, state) is False
    assert "ac_review" not in state
    p = tmp_path / "ac-review.md"
    p.write_text("# R\n\n- ✅ one\n", encoding="utf-8")
    assert fad_tramo._normalize_ac_review(tmp_path, state) is False
    assert "ac_review" not in state
    assert p.read_text(encoding="utf-8") == "# R\n\n- ✅ one\n"


def test_normalize_ac_review_indented_coverage_line_keeps_indent(tmp_path):
    p = tmp_path / "ac-review.md"
    p.write_text("# R\n\n  **Verifiable coverage:** 9 of 9 criteria confirmed from code\n\n"
                 "- ✅ one\n- ❓ two\n", encoding="utf-8")
    state = {}
    assert fad_tramo._normalize_ac_review(tmp_path, state) is True
    assert "  **Verifiable coverage:** 1/2\n" in p.read_text(encoding="utf-8")


def test_record_closure_non_utf8_ac_review_changes_nothing(tmp_path):
    t = at_closure(tmp_path, auto=True)
    dispatch_and_finish(t, "closure", "DONE")
    t.write("diff.patch", "diff --git a b\n")
    p = t.write("ac-review.md", "x")
    p.write_text(AC_6_OF_6_SAYS_5, encoding="utf-16")
    before = p.read_bytes()
    t.cli("record", "--tramo", "closure", "--agent-id", "c1")
    assert p.read_bytes() == before
    assert "ac_review" not in t.state()
