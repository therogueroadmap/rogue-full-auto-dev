#!/usr/bin/env python3
"""FAD tramo engine: state, run folder and decision-free subcommands.

Ported from multisession-dev-plugin (StatusLine.psm1, PlanProgress.psm1,
plan-session-driver.ps1) without depending on it; the driver is a reference
only. Python 3 stdlib, cross-platform.

CLI (one JSON line on stdout, exit 0; exit 2 with {"error": "..."} on invalid
arguments or state; --project-root defaults to the nearest parent of the cwd
holding fad.config.yml):

  start, session-reset, finish, progress, checkpoint, ack, override,
  plan-tramos, next, dispatched, record, cost, close, sprint-budget,
  config-check, branch-name, log

`log (--key KEY | --sprint-log PATH) --event-json JSON` appends one event to the
run.log or sprint.log, stamped with the engine's clock (`-` reads stdin). A
relative PATH is resolved against the project root, not the cwd.

`build_parser()` is the single place where subcommands are registered: every
subparser sets `func=<handler>` and `main` dispatches on it.

State layout:
  run_folder = <project_root>/.fad/runs/<KEY>/      (state.json + live artifacts)
  run_dir    = <run_folder>/runs/<run_id>/          (marks/, reports/, feedback/)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import fad_branch  # noqa: E402
import fad_closure  # noqa: E402
import fad_config_gate  # noqa: E402
import fad_cost  # noqa: E402
import fad_fs  # noqa: E402
import fad_git  # noqa: E402
import fad_queue  # noqa: E402
import fad_unattended  # noqa: E402
import plan_filter  # noqa: E402

DEFAULT_TRAMOS = {
    "spec": {"model": "opus", "effort": "medium"},
    "plan": {"model": "opus", "effort": "medium"},
    "level": {"model": "sonnet", "effort": "medium"},
    "repo-review": {"model": "opus", "effort": "medium"},
    "closure": {"model": "sonnet", "effort": "medium"},
    "retries_no_progress": 1,
    "retries_failed": 1,
    "parent_context_limit": None,
    "parent_context_fraction": 0.75,
    "context_window": None,
}

LEGACY_STOP = {
    "action": "stop",
    "status": "BLOCKED",
    "reason": "state from previous FAD version; rerun without --resume",
}

CP_NAMES = {"CP1": "spec", "CP2": "plan", "CP3": "diff"}

PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"
DRIVER_LIVE_SECONDS = 300
DEFAULT_LEVEL_THRESHOLD = 2
DEFAULT_JIRA_MCP = "Atlassian"
DEFAULT_LANGUAGE = "en"
MAX_LANGUAGE_LEN = 35  # longest language tag BCP 47 asks to support


class FadError(Exception):
    """Invalid arguments or state: reported as {"error": ...} with exit 2."""

    def __init__(self, message: str = "", *, code: str | None = None,
                 extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}


# ---------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds_between(start, end) -> int:
    """Whole seconds from `start` to `end` (ISO strings); 0 when unparsable or negative."""
    a, b = _parse_iso(start), _parse_iso(end)
    if a is None or b is None:
        return 0
    return max(0, int((b - a).total_seconds()))


def _human_wait_since(state: dict) -> str | None:
    """Start of a human wait that a resume closes: the latest recorded_at / at among
    tramos and checkpoints, only when the run was parked on a person (a pending PO
    decision, or an until_cp3 run stopped at an unpresented CP3). None otherwise
    (a crash or cut counts nothing)."""
    cps = state.get("checkpoints") or {}
    diff = cps.get("diff") or {}
    at_cp3 = (state.get("current_phase") == "checkpoint-diff"
              and diff.get("result") != "approved"
              and (state.get("unattended") or {}).get("mode") == "until_cp3"
              and not diff.get("presented_at"))
    if not (state.get("pending_decision") or at_cp3):
        return None
    stamps = []
    for t in (state.get("tramos") or {}).values():
        t = t or {}
        stamps.append(t.get("recorded_at") or t.get("at"))
        for a in t.get("attempts") or []:
            stamps.append((a or {}).get("recorded_at") or (a or {}).get("at"))
    for c in cps.values():
        stamps.append((c or {}).get("at"))
    stamps.append((state.get("pending_decision") or {}).get("at"))
    stamps = [x for x in stamps if isinstance(x, str) and _parse_iso(x) is not None]
    since = max(stamps) if stamps else None
    # A resume already counted the wait up to `wait_counted_until`; unless a newer
    # human-wait signal appeared after it, what follows is a crash or cut, not a wait.
    counted = state.get("wait_counted_until")
    if since and _parse_iso(counted) is not None and _parse_iso(since) <= _parse_iso(counted):
        return None
    return since


_atomic_write = fad_fs.atomic_write


def clean_language(value: str | None) -> str | None:
    """Trimmed --language value; empty or None yields None. It travels in every
    dispatch, so a value with line breaks or too long is refused."""
    value = (value or "").strip()
    if not value:
        return None
    if len(value.splitlines()) > 1 or len(value) > MAX_LANGUAGE_LEN:
        raise FadError(f"invalid --language: one line of at most {MAX_LANGUAGE_LEN} characters")
    return value


def _write_json(path: Path, data) -> None:
    _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise FadError(f"unreadable {Path(path).name}: {e}")


def load_state(run_folder: Path) -> dict:
    state = _read_json(Path(run_folder) / "state.json")
    if state is None:
        raise FadError(f"no state.json in {run_folder}")
    return state


def save_state(run_folder: Path, state: dict) -> None:
    _write_json(Path(run_folder) / "state.json", state)


def run_dir(run_folder: Path, run_id: str) -> Path:
    return Path(run_folder) / "runs" / run_id


def read_mark(run_dir: Path, tramo: str) -> dict | None:
    return _read_json(Path(run_dir) / "marks" / f"{tramo}.json")


def _project_root(args) -> Path:
    if args.project_root:
        return Path(args.project_root).resolve()
    root = fad_config_gate.find_project_root(Path(os.getcwd()))
    if root is None:
        raise FadError(f"fad.config.yml not found in {os.getcwd()} or its parents; "
                       "pass --project-root")
    return root.resolve()


def _folder(args) -> Path:
    return _project_root(args) / ".fad" / "runs" / args.key


def _load_run(args) -> tuple[Path, dict, Path]:
    """Return (run_folder, state, run_dir), checking --run against the state."""
    rf = _folder(args)
    state = load_state(rf)
    if state.get("run_id") != args.run:
        raise FadError(f"run {args.run} is not the current run of {args.key}")
    return rf, state, run_dir(rf, args.run)


def _new_tramo(kind: str, repo_id=None, level=None) -> dict:
    return {
        "kind": kind, "repo_id": repo_id, "level": level, "status": "pending",
        "dispatched_at": None, "attempt": 0, "no_progress": 0, "failed": 0,
        "feedback_file": None, "attempts": [],
    }


def _tramo_entry(state: dict, tramo: str) -> dict:
    tramos = state.setdefault("tramos", {})
    if tramo not in tramos:
        q = next((t for t in state.get("tramo_queue", []) if t["tramo"] == tramo), None)
        if q:
            tramos[tramo] = _new_tramo(q["kind"], q.get("repo_id"), q.get("level"))
            if q.get("tasks") is not None:
                tramos[tramo]["tasks"] = q["tasks"]
        else:
            kind = tramo if tramo in ("spec", "plan", "closure") else \
                ("repo-review" if tramo.startswith("repo-review") else tramo.split("-")[0])
            tramos[tramo] = _new_tramo(kind)
    return tramos[tramo]


def _reset_parent_session(project_root: Path) -> None:
    path = Path(project_root) / ".fad" / "parent-session.json"
    _write_json(path, {
        "started_at": now_iso(),
        "dispatches": 0,
        "session_id": None,
    })


# ------------------------------------------------------------------ state

def initial_state(key: str, run_id: str, auto: bool, dry_run: bool, config: dict) -> dict:
    tramos_config = {k: (dict(v) if isinstance(v, dict) else v)
                     for k, v in DEFAULT_TRAMOS.items()}
    for k, v in (config.get("tramos") or {}).items():
        if isinstance(v, dict) and isinstance(tramos_config.get(k), dict):
            tramos_config[k].update(v)
        else:
            tramos_config[k] = v
    return {
        "ticket_key": key,
        "run_id": run_id,
        "runs": [],
        "branch_name": None,
        "active_repos": [],
        "branches": {},
        "effective_base": {},
        "push_urls": {},
        "started_at": now_iso(),
        "current_phase": "pull",
        "phase_attempts": {"spec": 0, "plan": 0},
        "checkpoints": {"spec": None, "plan": None, "diff": None},
        "commits": {},
        "task_commits": {},
        "verify_retries": {},
        "verify": {},
        "tier_progress": {
            "backend": {"completed": [], "pending": []},
            "frontend": {"completed": [], "pending": []},
        },
        "push_status": {},
        "last_error": None,
        "wall_seconds": 0,
        "dry_run": dry_run,
        "auto": auto,
        "auto_push_disabled": False,
        "auto_pr_disabled": False,
        "sprint_deferred_push": False,
        "sprint_skip_pr": False,
        "pr_url": None,
        "tramos_config": tramos_config,
        "repos": config.get("repos", []),
        "verify_retry": config.get("verify_retry"),
        "repo_worktrees": {},
        "sprint_context_file": None,
        "base_sha": {},
        "steps": {"branches": False},
        "dispatch_count": 0,
        "budget_bonus": 0,
        "tramos": {},
    }


# ------------------------------------------------------------------ queue

def compute_queue(plan_text: str, repos: list[dict], key: str) -> tuple[list[dict], list[str]]:
    """Return (tramo_queue, active_repos). Backend repos first, then frontend
    (then any other role), config order inside each group; per repo its levels
    and then its repo-review; closure last. Repos without tasks add nothing."""
    plan = plan_filter.parse_plan(plan_text)
    prefixes = [r["path"] for r in repos]
    ordered = []
    for role in ("backend", "frontend"):
        ordered += [r for r in repos if r.get("role") == role]
    ordered += [r for r in repos if r.get("role") not in ("backend", "frontend")]
    queue, active = [], []
    for r in ordered:
        kept, _deps, levels = plan_filter.select(plan, r["path"], prefixes)
        if not kept:
            continue
        active.append(r["id"])
        for n in sorted(set(levels.values())):
            queue.append({"tramo": f"level-{r['id']}-{n}", "kind": "level",
                          "repo_id": r["id"], "level": n,
                          "tasks": sum(1 for v in levels.values() if v == n)})
        queue.append({"tramo": f"repo-review-{r['id']}", "kind": "repo-review",
                      "repo_id": r["id"], "level": None})
    queue.append({"tramo": "closure", "kind": "closure", "repo_id": None, "level": None})
    return queue, active


# --------------------------------------------------------------- handlers

def _unattended_from_args(args) -> dict | None:
    if not args.unattended:
        return None
    try:
        handle = fad_unattended.read_handle(Path(args.unattended))
    except ValueError as e:
        raise FadError(str(e))
    return {"mode": handle.get("mode"), "handle": args.unattended, "since": now_iso()}


def _threshold_from_args(args) -> dict | None:
    if not args.threshold_json:
        return None
    try:
        cfg = json.loads(args.threshold_json)
    except ValueError as e:
        raise FadError(f"invalid --threshold-json: {e}")
    if not isinstance(cfg, dict):
        raise FadError("--threshold-json needs a JSON object")
    return cfg


def _parse_iso(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})$", value)
    if not m:
        return None
    frac = (m.group(2) or "")[:7]
    tz = "+00:00" if m.group(3) == "Z" else m.group(3)
    try:
        return datetime.fromisoformat(m.group(1) + frac + tz)
    except ValueError:
        return None


def _refuse_if_driver_live(unattended: dict) -> None:
    """A run handed to the driver cannot be resumed by hand while the driver beats."""
    handle = unattended.get("handle")
    if not handle:
        return
    workdir = fad_unattended.handle_workdir(Path(handle))
    try:
        status = json.loads((workdir / ".driver-status.json").read_text(encoding="utf-8"))
        beat = _parse_iso(status["driver"]["heartbeatAt"])
        running = status.get("globalStatus") == "RUNNING"
    except OSError:
        # no status yet: the driver may still be starting (handle just written)
        try:
            created = _parse_iso(json.loads(
                Path(handle).read_text(encoding="utf-8"))["created_at"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return
        if created is not None and \
                (datetime.now(timezone.utc) - created).total_seconds() < DRIVER_LIVE_SECONDS:
            raise FadError(f"the unattended driver is starting for this run; "
                           f"wait for it or abort it (driver folder: {workdir})")
        return
    except (ValueError, KeyError, TypeError, AttributeError):
        return
    if running and beat is not None and \
            (datetime.now(timezone.utc) - beat).total_seconds() < DRIVER_LIVE_SECONDS:
        raise FadError(f"the unattended driver is still running for this run; "
                       f"stop it or wait for it to finish (driver folder: {workdir})")


def _copy_cost(src: dict, entry: dict) -> None:
    """Copy the root cost keys to a runs[] entry, only the ones that exist."""
    for k in ("cost_usd", "cost_source"):
        if k in src:
            entry[k] = src[k]


def _is_active(prev: dict) -> bool:
    runs = prev.get("runs")
    if runs:
        return runs[-1].get("status") == "active"
    return prev.get("current_phase") not in ("completed", "completed_dry_run")


def cmd_start(args) -> dict:
    root = _project_root(args)
    rf = _folder(args)
    try:
        config = json.loads(args.config_json)
    except ValueError as e:
        raise FadError(f"invalid --config-json: {e}")
    if not isinstance(config, dict) or not isinstance(config.get("repos"), list):
        raise FadError("--config-json needs a repos list")
    worktrees = {}
    if args.repo_worktrees_json:
        try:
            worktrees = json.loads(args.repo_worktrees_json)
        except ValueError as e:
            raise FadError(f"invalid --repo-worktrees-json: {e}")

    if args.restart and args.resume:
        raise FadError("--restart and --resume are mutually exclusive")
    language = clean_language(args.language)
    prev = _read_json(rf / "state.json")
    if prev is not None and not args.resume and not args.restart and _is_active(prev):
        rid = prev.get("run_id")
        raise FadError(
            f"run {rid} of {args.key} is active: rerun start with --resume "
            "(or --restart to discard it)",
            code="run_active",
            extra={"run_id": rid, "current_phase": prev.get("current_phase"),
                   "sprint_context_file": prev.get("sprint_context_file")})
    unattended = _unattended_from_args(args)
    threshold = _threshold_from_args(args)
    if args.resume and prev is not None:
        if not unattended and prev.get("unattended"):
            # before the reset: a refused session must not touch the counter
            # the live headless session uses
            _refuse_if_driver_live(prev["unattended"])
        _reset_parent_session(root)
        if not prev.get("run_id"):
            return dict(LEGACY_STOP)
        prev_before = json.loads(json.dumps(prev))  # unattended is rewritten below
        if unattended:
            prev["unattended"] = unattended
        elif prev.get("unattended"):
            prev.pop("unattended")
        since = _human_wait_since(prev_before)
        if since:
            now = now_iso()
            prev["wait_seconds"] = int(prev.get("wait_seconds") or 0) + _seconds_between(
                since, now)
            prev["wait_counted_until"] = now
        if args.unattended_ok:
            prev["unattended_ok"] = True
        if language and not prev.get("language"):
            prev["language"] = language
        if threshold is not None:
            prev["unattended_cfg"] = threshold
        # Phase 4 is idempotent and validates the ticket branch on resume
        # (prerequisites no longer switch repos); re-run it
        prev.setdefault("steps", {})["branches"] = False
        save_state(rf, prev)
        return {"run_id": prev["run_id"], "resumed": True}

    if prev is not None and prev.get("unattended"):
        _refuse_if_driver_live(prev["unattended"])
    runs = []
    if prev is not None:
        runs = list(prev.get("runs") or [])
        prev_id = prev.get("run_id")
        if not prev_id:
            prev_id = "legacy-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            runs.append({"run_id": prev_id, "started_at": prev.get("started_at"),
                         "ended_at": None, "status": "active"})
        art = run_dir(rf, prev_id) / "artifacts"
        art.mkdir(parents=True, exist_ok=True)
        for f in rf.iterdir():
            if f.is_file() and not f.name.endswith(".tmp"):
                shutil.copy2(f, art / f.name)
        for entry in runs:
            if entry.get("run_id") == prev_id and entry.get("status") == "active":
                entry["status"] = "superseded"
                entry["ended_at"] = now_iso()
                _copy_cost(prev, entry)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}-{len(runs) + 1}"
    state = initial_state(args.key, run_id, args.auto, args.dry_run, config)
    state["repo_worktrees"] = worktrees
    state["sprint_context_file"] = args.sprint_context_file
    if language:
        state["language"] = language
    if args.unattended_ok:
        state["unattended_ok"] = True
    if unattended:
        state["unattended"] = unattended
    if threshold is not None:
        state["unattended_cfg"] = threshold
    if prev is not None:
        state["base_sha"] = dict(prev.get("base_sha") or {})
    state["runs"] = runs + [{"run_id": run_id, "started_at": state["started_at"],
                             "ended_at": None, "status": "active"}]
    rd = run_dir(rf, run_id)
    for sub in ("marks", "reports", "feedback"):
        (rd / sub).mkdir(parents=True, exist_ok=True)
    save_state(rf, state)
    _reset_parent_session(root)
    return {"run_id": run_id, "resumed": False}


def cmd_session_reset(args) -> dict:
    _reset_parent_session(_project_root(args))
    return {"ok": True}


def cmd_config_check(args) -> dict:
    root = _project_root(args)
    try:
        return fad_config_gate.config_check(root)
    except OSError as e:
        raise FadError(f"cannot read or write fad.config.yml / fad-repos.yml in {root}: {e}")


def cmd_branch_name(args) -> dict:
    try:
        ticket = json.loads(Path(args.ticket).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FadError(f"unreadable ticket {args.ticket}: {e}")
    if not isinstance(ticket, dict):
        raise FadError(f"ticket {args.ticket} is not a JSON object")
    try:
        return fad_branch.branch_name(ticket)
    except (ValueError, AttributeError, TypeError) as e:
        raise FadError(f"invalid ticket {args.ticket}: {e}")


def cmd_finish(args) -> dict:
    _rf, _state, rd = _load_run(args)
    commits = [c for c in (args.task_commits or "").split(",") if c]
    _write_json(rd / "marks" / f"{args.tramo}.json", {
        "status": args.status, "reason": args.reason, "ts": now_iso(),
        "verify": args.verify, "verify_retries": args.verify_retries,
        "task_commits": commits, "forced": False,
    })
    return {"ok": True, "tramo": args.tramo}


def cmd_progress(args) -> dict:
    _rf, _state, rd = _load_run(args)
    _write_json(rd / "marks" / f"{args.tramo}.progress.json",
                {"step": args.step, "ts": now_iso()})
    return {"ok": True}


def cmd_checkpoint(args) -> dict:
    rf, state, rd = _load_run(args)
    name = CP_NAMES[args.cp]
    prior = state.setdefault("checkpoints", {}).get(name) or {}
    at = now_iso()
    entry = {"result": args.result, "at": at, "auto": bool(state.get("auto"))}
    if prior.get("presented_at"):
        entry["presented_at"] = prior["presented_at"]
        # a second record of the same answer adds no wait; --auto has no human to wait for
        if not prior.get("result") and not state.get("auto"):
            state["wait_seconds"] = int(state.get("wait_seconds") or 0) + _seconds_between(
                prior["presented_at"], at)
    state["checkpoints"][name] = entry
    out = {"ok": True, "cp": args.cp, "result": args.result}
    if args.result == "rejected" and args.cp in ("CP1", "CP2"):
        attempts = state.setdefault("phase_attempts", {"spec": 0, "plan": 0})
        attempts[name] = attempts.get(name, 0) + 1
        tramo = _tramo_entry(state, name)
        tramo["status"] = "pending"
        if args.feedback_file:
            dest = rd / "feedback" / f"{args.cp}-{attempts[name]}.md"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(args.feedback_file, dest)
            except OSError as e:
                raise FadError(f"cannot copy feedback file: {e}")
            tramo["feedback_file"] = str(dest)
            out["feedback_file"] = str(dest)
    save_state(rf, state)
    return out


def cmd_ack(args) -> dict:
    rf, state, _rd = _load_run(args)
    state.setdefault("steps", {})[args.step] = True
    save_state(rf, state)
    return {"ok": True}


def cmd_override(args) -> dict:
    """Force a tramo done or retry it.

    For retry, `attempt_archived` is the index of the archived mark
    (`<tramo>.attempt-<n>.json`), not an attempt number.
    """
    rf, state, rd = _load_run(args)
    marks = rd / "marks"
    mark_path = marks / f"{args.tramo}.json"
    if args.action == "force":
        old = read_mark(rd, args.tramo) or {}
        _write_json(mark_path, {
            "status": "DONE", "reason": args.reason, "ts": now_iso(),
            "verify": None, "verify_retries": old.get("verify_retries") or 0,
            "task_commits": old.get("task_commits") or [], "forced": True})
        # the forced tramo is accepted: undo the terminal fields left by the stop
        state["last_error"] = None
        state.pop("completed_at", None)
        if state.get("runs"):
            state["runs"][-1]["status"] = "active"
            state["runs"][-1]["ended_at"] = None
        save_state(rf, state)
        return {"ok": True, "action": "force", "tramo": args.tramo}
    n = len(list(marks.glob(f"{args.tramo}.attempt-*.json"))) + 1
    if mark_path.exists():
        os.replace(mark_path, marks / f"{args.tramo}.attempt-{n}.json")
    progress = marks / f"{args.tramo}.progress.json"
    if progress.exists():
        os.replace(progress, marks / f"{args.tramo}.attempt-{n}.progress.json")
    tramo = _tramo_entry(state, args.tramo)
    tramo["status"] = "pending"
    tramo["no_progress"] = 0
    tramo["failed"] = 0
    tramo.pop("reason", None)
    extra = 1 + int(state.get("tramos_config", {}).get("retries_no_progress", 0))
    state["budget_bonus"] = int(state.get("budget_bonus", 0)) + extra
    # the run continues: undo the terminal fields left by the stop
    state["last_error"] = None
    state.pop("completed_at", None)
    if state.get("runs"):
        state["runs"][-1]["status"] = "active"
        state["runs"][-1]["ended_at"] = None
    save_state(rf, state)
    return {"ok": True, "action": "retry", "tramo": args.tramo, "attempt_archived": n}


def _seed_queue(rf: Path, state: dict) -> None:
    """Compute and store tramo_queue/active_repos from plan.md (no save)."""
    try:
        text = (rf / "plan.md").read_text(encoding="utf-8")
    except OSError as e:
        raise FadError(f"unreadable plan.md: {e}")
    try:
        queue, active = compute_queue(text, state.get("repos", []), state.get("ticket_key"))
    except plan_filter.PlanError as e:
        raise FadError(str(e))
    roles = {r["id"]: r.get("role") for r in state.get("repos", [])}
    state["tramo_queue"] = queue
    state["active_repos"] = active
    tiers = state.setdefault("tier_progress", {})
    for rid in active:
        tier = tiers.setdefault(roles.get(rid) or "other", {"completed": [], "pending": []})
        if rid not in tier["pending"]:
            tier["pending"].append(rid)


def cmd_plan_tramos(args) -> dict:
    rf, state, _rd = _load_run(args)
    if state.get("tramo_queue"):
        return {"tramo_queue": state["tramo_queue"],
                "active_repos": state.get("active_repos", [])}
    _seed_queue(rf, state)
    save_state(rf, state)
    return {"tramo_queue": state["tramo_queue"], "active_repos": state["active_repos"]}


# ----------------------------------------------------------------- decide

# Artifact mtimes are compared with the dispatch instant; filesystems with
# coarse timestamps can round a file written right after the dispatch below
# it, so one second of slack is allowed.
MTIME_SLACK = 1.0
# Substitute for the parent context when no transcript is available. This
# plan fixes the conversion: a base of 20000 tokens plus 6000 per dispatch of
# the current parent session (parent-session.json `dispatches`).
PARENT_BASE_TOKENS = 20000
PARENT_TOKENS_PER_DISPATCH = 6000
DRY_RUN_NOTE = "DRY-RUN — no real changes in the repos.\n"


def _mtime(path: Path) -> float | None:
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def _fresh(path: Path, since: float | None) -> bool:
    """Exists and, when `since` is given, was written at or after it."""
    m = _mtime(path)
    if m is None:
        return False
    return since is None or m >= since - MTIME_SLACK


def _repo_path(state: dict, repo_id: str | None) -> str | None:
    if not repo_id:
        return None
    wt = (state.get("repo_worktrees") or {}).get(repo_id)
    if wt:
        return wt
    for r in state.get("repos", []):
        if r.get("id") == repo_id:
            return r.get("path")
    return None


def _repo_role(state: dict, repo_id: str | None) -> str | None:
    for r in state.get("repos", []):
        if r.get("id") == repo_id:
            return r.get("role")
    return None


def _repo_levels(state: dict, repo_id: str) -> list[int]:
    return [q["level"] for q in state.get("tramo_queue", [])
            if q["kind"] == "level" and q["repo_id"] == repo_id]


def _levels_closed(state: dict, repo_id: str, levels: list[int]) -> bool:
    """The repo's .controller-state.json belongs to this ticket's filtered plan
    and has all `levels` in completed_levels."""
    path = _repo_path(state, repo_id)
    if not path:
        return False
    try:
        cs = _read_json(Path(path) / "docs" / "superpowers" / "plans" / ".controller-state.json")
    except FadError:
        return False
    if not isinstance(cs, dict):
        return False
    base = re.split(r"[\\/]", str(cs.get("plan") or ""))[-1]
    if base != f"plan-{state.get('ticket_key')}-{repo_id}.md":
        return False
    closed = {str(x) for x in cs.get("completed_levels") or []}
    return all(str(lv) in closed for lv in levels)


def _base_ref(state: dict, rf: Path, repo_id: str) -> str | None:
    """Base branch of a repo: the sprint context's, else the repo's own."""
    scf = state.get("sprint_context_file")
    root = Path(rf).parents[2]
    cands = []
    if scf:
        cands.append(Path(scf) if Path(scf).is_absolute() else root / scf)
    cands.append(root / "sprint-context.yml")
    for p in cands:
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"base_branch:\s*[\"']?([^\"'\s#]+)", line)
                if m:
                    return m.group(1)
        except OSError:
            continue
    for r in state.get("repos", []):
        if r.get("id") == repo_id:
            return r.get("base_branch") or None
    return None


def _plan_repos(state: dict, rf: Path) -> list[str]:
    """Repos with tasks in plan.md (active_repos is still empty before CP2)."""
    try:
        text = (Path(rf) / "plan.md").read_text(encoding="utf-8", errors="replace")
        return compute_queue(text, state.get("repos", []), state.get("ticket_key"))[1]
    except (OSError, plan_filter.PlanError):
        return []


def _record_base_sha(state: dict, rf: Path) -> None:
    for rid in _plan_repos(state, rf):
        ref = _base_ref(state, rf, rid)
        if ref is None:
            state.setdefault("base_sha", {}).pop(rid, None)
            continue
        sha = fad_git.ref_sha(_repo_path(state, rid), ref)
        if sha:
            state.setdefault("base_sha", {})[rid] = sha
        else:
            state.setdefault("base_sha", {}).pop(rid, None)
            _warn(state, "git_unavailable", "plan", f"repo {rid}: cannot resolve base ref {ref}")


def _base_unchanged(state: dict, rf: Path) -> bool:
    repos = _plan_repos(state, rf)
    if not repos:
        return False
    recorded = state.get("base_sha") or {}
    for rid in repos:
        ref = _base_ref(state, rf, rid)
        if ref is None or rid not in recorded:
            return False
        sha = fad_git.ref_sha(_repo_path(state, rid), ref)
        if sha is None:
            _warn(state, "git_unavailable", "plan", f"repo {rid}: cannot resolve base ref {ref}")
            return False
        if sha != recorded[rid]:
            return False
    return True


def _plan_reusable(state: dict, rf: Path, t: dict) -> bool:
    if not (state.get("tramos", {}).get("spec") or {}).get("reused"):
        return False
    if t.get("feedback_file"):
        return False
    deps = Path(rf) / "plan-deps.md"
    try:
        if (not (Path(rf) / "plan.md").exists()
                or "---DEPS---" not in deps.read_text(encoding="utf-8", errors="replace")):
            return False
    except OSError:
        return False
    return _base_unchanged(state, rf)


def _plan_ready(state: dict, rf: Path, t: dict) -> bool:
    deps = Path(rf) / "plan-deps.md"
    since = t.get("dispatched_at")
    if not (t.get("plan_reusable") and _base_unchanged(state, rf)):
        if not (_fresh(Path(rf) / "plan.md", since) and _fresh(deps, since)):
            return False
    try:
        return "---DEPS---" in deps.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _valid_done(state: dict, rf: Path, t: dict, mark: dict) -> bool:
    """A DONE mark backed by its artifacts."""
    if mark.get("forced"):
        return True
    since = t.get("dispatched_at")
    kind, rid = t["kind"], t.get("repo_id")
    if kind == "spec":
        return _fresh(Path(rf) / "spec.md", since if t.get("feedback_file") else None)
    if kind == "plan":
        return _plan_ready(state, rf, t)
    if kind == "level":
        return _levels_closed(state, rid, [t["level"]])
    if kind == "repo-review":
        return mark.get("verify") == "green" and \
            _levels_closed(state, rid, _repo_levels(state, rid))
    if kind == "closure":
        return (_fresh(Path(rf) / "diff.patch", since)
                and _fresh(Path(rf) / "ac-review.md", since))
    return False


def _has_progress(state: dict, rf: Path, t: dict) -> bool:
    """Evidence of work without a (valid) DONE mark. Spec and diff only count
    when written after the dispatch; a repo-review has no progress without a
    valid mark."""
    since = t.get("dispatched_at")
    kind, rid = t["kind"], t.get("repo_id")
    if kind == "spec":
        return _fresh(Path(rf) / "spec.md", since)
    if kind == "plan":
        return _plan_ready(state, rf, t)
    if kind == "level":
        return _levels_closed(state, rid, [t["level"]])
    if kind == "closure":
        return (_fresh(Path(rf) / "diff.patch", since)
                and _fresh(Path(rf) / "ac-review.md", since))
    return False


def _wall_seconds(state: dict, now: float) -> int:
    try:
        started = datetime.strptime(state["started_at"], "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc).timestamp()
    except (KeyError, TypeError, ValueError):
        return 0
    return max(0, int(now - started))


def _terminal(state: dict, phase: str, status: str, reason: str, now: float,
              error: bool = True) -> dict:
    """Write the terminal fields and return the stop action."""
    state["current_phase"] = phase
    state["last_error"] = reason if error else None
    state["completed_at"] = now_iso()
    state["wall_seconds"] = _wall_seconds(state, now)
    if state.get("runs"):
        state["runs"][-1]["status"] = phase
        if not state["runs"][-1].get("ended_at"):
            state["runs"][-1]["ended_at"] = now_iso()
        _copy_cost(state, state["runs"][-1])
    return {"action": "stop", "status": status, "reason": reason}


def _stop_tramo(state: dict, t: dict, status: str, reason: str, now: float) -> dict:
    t["status"] = status.lower()
    t["reason"] = reason
    return _terminal(state, status.lower(), status, reason, now)


def _archive_mark(rd: Path, tramo: str) -> None:
    marks = Path(rd) / "marks"
    path = marks / f"{tramo}.json"
    if path.exists():
        n = len(list(marks.glob(f"{tramo}.attempt-*.json"))) + 1
        os.replace(path, marks / f"{tramo}.attempt-{n}.json")


def _parent_session_path(rf: Path) -> Path:
    return Path(rf).parent.parent / "parent-session.json"


def _parent_context(state: dict, rf: Path) -> tuple[int, str | None, str]:
    """Tokens of context of the parent session: from its transcript (session_id
    of parent-session.json, else of the last recorded attempt), else the
    substitute 20000 + 6000 x dispatches of parent-session.json.
    Returns (context, model, source) with source "transcript" or "substitute"."""
    ps = _read_json(_parent_session_path(rf)) or {}
    sid = ps.get("session_id")
    if not sid:
        # only attempts of this parent session (after a reset the old one is gone)
        since = ps.get("started_at") or ""
        last = None
        for t in state.get("tramos", {}).values():
            for a in t.get("attempts", []):
                rec = a.get("recorded_at") or ""
                if a.get("session_id") and rec >= since and (
                        last is None or rec >= (last.get("recorded_at") or "")):
                    last = a
        sid = last["session_id"] if last else None
    info = fad_cost.parent_context_info(sid, fad_cost.claude_home()) if sid else None
    if info is None:
        return (PARENT_BASE_TOKENS + PARENT_TOKENS_PER_DISPATCH * int(ps.get("dispatches") or 0),
                None, "substitute")
    return info["context"], info.get("model"), "transcript"


def _context_limit(cfg: dict, model: str | None) -> tuple[int, int]:
    """(limit, window): an explicit parent_context_limit wins over fraction x window."""
    window = fad_cost.context_window(model, cfg.get("context_window"), fad_cost.load_rates())
    if cfg.get("parent_context_limit") is not None:
        return int(cfg["parent_context_limit"]), window
    return int((cfg.get("parent_context_fraction") or 0.75) * window), window


def _dispatch(state: dict, rf: Path, rd: Path, tramo: str, t: dict, now: float,
              free: bool) -> dict:
    cfg = state.get("tramos_config", {})
    if not free:
        limit = (2 + len(state.get("tramo_queue", []))) \
            * (1 + int(cfg.get("retries_no_progress", 0))) + int(state.get("budget_bonus", 0))
        if state.get("dispatch_count", 0) >= limit:
            return _terminal(state, "failed", "FAILED", "budget", now)
    context, model, source = _parent_context(state, rf)
    limit, window = _context_limit(cfg, model)
    if context >= limit:
        return {"action": "cut", "reason": "parent context", "context": context,
                "limit": limit, "model": model, "window": window, "source": source,
                "window_source": fad_cost.context_window_source(
                    model, cfg.get("context_window"), fad_cost.load_rates())}

    kind, rid = t["kind"], t.get("repo_id")
    _archive_mark(rd, tramo)
    t["status"] = "dispatched"
    t["dispatched_at"] = now
    t["attempt"] = int(t.get("attempt", 0)) + 1
    t["agent_id"] = None  # the new dispatch has no subagent yet; agent_ids keeps the history
    if kind == "level":
        path = _repo_path(state, rid)
        t["head_sha"] = fad_git.head_sha(path) if path else None
        if t["head_sha"] is None:
            _warn(state, "git_unavailable", tramo,
                  f"tramo {tramo}: git unavailable in {path}; partial progress not checked")
    if not free:
        state["dispatch_count"] = int(state.get("dispatch_count", 0)) + 1
    ps_path = _parent_session_path(rf)
    ps = _read_json(ps_path) or {"started_at": now_iso(), "session_id": None}
    ps["dispatches"] = int(ps.get("dispatches") or 0) + 1
    _write_json(ps_path, ps)

    if kind in ("spec", "plan"):
        state["current_phase"] = kind
    elif kind == "closure":
        state["current_phase"] = "phase-7-diff"
    else:
        state["current_phase"] = "phase-5-backend-tier" if _repo_role(state, rid) == "backend" \
            else "phase-6-frontend-tier"
    if kind == "plan":
        t["plan_reusable"] = _plan_reusable(state, rf, t)
    model = cfg.get(kind, {})
    return {
        "action": "dispatch", "tramo": tramo, "kind": kind, "repo_id": rid,
        "level": t.get("level"), "model": model.get("model"), "effort": model.get("effort"),
        "attempt": t["attempt"], "run_folder": str(rf), "run_dir": str(rd),
        "repo_path": _repo_path(state, rid),
        "repo_paths": {r: _repo_path(state, r) for r in state.get("active_repos", [])},
        "sprint_context_file": state.get("sprint_context_file"),
        "feedback_file": t.get("feedback_file"),
        "plan_reusable": t["plan_reusable"] if kind == "plan" else None,
        "skip_review": (Path(rd) / "marks" / f"{tramo}.progress.json").exists(),
        "dry_run": bool(state.get("dry_run")),
        "language": state.get("language") or DEFAULT_LANGUAGE,
        "repo_reviews": [
            {"repo_id": r, "verify": (state.get("verify") or {}).get(r),
             "verify_retries": (state.get("verify_retries") or {}).get(r, 0)}
            for r in state.get("active_repos", [])] if kind == "closure" else None,
    }


def _merge_commits(existing: list[str], new: list[str]) -> list[str]:
    """Existing first, then the new ones in order, without duplicates."""
    out = list(existing or [])
    out += [c for c in (new or []) if c not in out]
    return out


def _accept(state: dict, rf: Path, t: dict, mark: dict | None) -> None:
    t["status"] = "done"
    t.pop("reason", None)
    since = t.get("dispatched_at")
    if t["kind"] == "spec":
        t["reused"] = not t.get("feedback_file") and not _fresh(Path(rf) / "spec.md", since)
    elif (t["kind"] == "plan" and _fresh(Path(rf) / "plan.md", since)
          and _fresh(Path(rf) / "plan-deps.md", since)):
        _record_base_sha(state, rf)
    if t["kind"] == "level":
        t["feedback_file"] = None
    if t["kind"] == "level" and mark:
        tc = state.setdefault("task_commits", {})
        tc[t["repo_id"]] = _merge_commits(tc.get(t["repo_id"]), mark.get("task_commits"))
    if t["kind"] != "repo-review":
        return
    rid = t["repo_id"]
    if mark:
        state.setdefault("task_commits", {})[rid] = mark.get("task_commits") or []
        state.setdefault("verify_retries", {})[rid] = mark.get("verify_retries") or 0
        state.setdefault("verify", {})[rid] = None if mark.get("forced") else mark.get("verify")
    role = _repo_role(state, rid) or "other"
    tier = state.setdefault("tier_progress", {}).setdefault(role, {"completed": [], "pending": []})
    if rid in tier["pending"]:
        tier["pending"].remove(rid)
    if rid not in tier["completed"]:
        tier["completed"].append(rid)


def _requeue(rd: Path, tramo: str, t: dict) -> None:
    """A retry was decided: archive the failed mark and go back to pending so a
    cut or budget return does not make the next `next` count it again."""
    _archive_mark(rd, tramo)
    t["status"] = "pending"
    t.pop("reason", None)


def _warn(state: dict, code: str, tramo: str | None, message: str) -> None:
    state.setdefault("_warnings", []).append({"code": code, "tramo": tramo, "message": message})


def _partial_commits(state: dict, tramo: str, t: dict) -> int | None:
    """Commits made in the level's repo since its last dispatch, or None when
    they cannot be counted (no recorded head, no repo path, git unavailable)."""
    sha = t.get("head_sha")
    path = _repo_path(state, t.get("repo_id"))
    if not sha or not path:
        return None
    n = fad_git.commits_since(path, sha)
    if n is None:
        _warn(state, "git_unavailable", tramo,
              f"tramo {tramo}: git unavailable in {path}; partial progress not checked")
    return n


def _append_jsonl(path: Path, entry: dict) -> None:
    """Append `entry` as one line, closing a previous line left without newline."""
    prefix = ""
    if path.exists() and path.stat().st_size > 0:
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                prefix = "\n"
    # Encoded before opening: text that is not valid UTF-8 must not leave an empty file.
    data = (prefix + json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    with open(path, "ab") as f:
        f.write(data)


def _engine_log(rf: Path, key: str, code: str, tramo: str | None, detail) -> None:
    _append_jsonl(Path(rf) / "run.log",
                  {"ts": now_iso(), "ticket": key, "phase": "engine", "event": code,
                   "tramo": tramo, "detail": detail})


def _ensure_attempt(state: dict, rf: Path, t: dict) -> bool:
    """A dispatched tramo with an agent_id but no attempt (the subagent crashed
    before `record`): create it from the transcript. Idempotent."""
    agent_id = t.get("agent_id")
    if not agent_id or _find_attempt(t, agent_id):
        return False
    _make_attempt(state, rf, t, agent_id, None, None, None, "next")
    return True


def _accepted(state: dict, rf: Path, tramo: str, t: dict, mark: dict | None) -> None:
    _accept(state, rf, t, mark)
    if t.get("dispatched_at") is not None and not t.get("attempts") and not t.get("agent_id"):
        _warn(state, "accepted_without_attempt", tramo,
              f"tramo {tramo} accepted without attempt: "
              f"run record --late --tramo {tramo} --agent-id <id>")


def _review_gate(state: dict, rf: Path, rd: Path, tramo: str, t: dict,
                 now: float) -> dict | str | None:
    """A level about to be accepted needs one reviewer per task among the
    descendants of all its subagents: reviewers >= min(implementers, tasks),
    since rogue-workflow may re-dispatch an implementer for the same task.
    Entries without `tasks` (0.15.x / pre-fix) keep reviewers >= implementers.
    None = accept; dict = action to return; "remediate" = one redispatch with
    feedback is ready (only once per level), `_step` dispatches it."""
    entries = [e for e in t.get("agent_ids") or [] if e.get("agent_id")]
    ids = [e["agent_id"] for e in entries]
    legacy = not any("attempt" in e for e in entries)
    # reviewers count from the base attempt on (a cut attempt's reviewers do
    # not review the work of the next one; after a remediation, the remediated
    # attempt and the remediation attempt add up); legacy state sums all
    base = t.get("review_base_attempt", t.get("attempt"))
    cur = {e["agent_id"] for e in entries
           if legacy or (e.get("attempt") or 0) >= (base or 0)}
    if t.get("agent_id") and t["agent_id"] not in ids:
        ids.append(t["agent_id"])
        cur.add(t["agent_id"])
    home = fad_cost.claude_home()
    pairs = [(a, fad_cost.descendant_types(a, home)) for a in ids]
    found = [x for _, x in pairs if x]
    if not found:
        _warn(state, "review_evidence_unavailable", tramo,
              f"tramo {tramo}: no reviewer evidence (no agent id or transcript); accepted")
        return None
    impl = sum(x["implementer"] for x in found)
    rev = sum(x["reviewer"] for a, x in pairs if x and a in cur)
    need = min(impl, t.get("tasks") or impl)
    counts = {"implementer": impl, "reviewer": rev, "need": need}
    if rev >= need:
        t["review_counts"] = counts
        if impl == 0 and (t.get("tasks") or 0) > 0:
            _warn(state, "no_implementers", tramo,
                  f"tramo {tramo}: {t['tasks']} tasks but no implementer among its agents; accepted")
        return None
    if not all(x["finished"] for x in found):
        return {"action": "wait", "tramo": tramo, "reason": "review pending"}
    t["review_counts"] = counts
    _ensure_attempt(state, rf, t)
    if t.get("review_remediated"):
        return _stop_tramo(state, t, "BLOCKED", "review_missing", now)
    fb = Path(rd) / "feedback" / f"review-{tramo}-{t.get('attempt')}.md"
    fb.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(fb, f"# Review remediation: {tramo}, attempt {t.get('attempt')}\n"
                      f"implementer: {impl}\nreviewer: {rev}\nneed: {need}\n"
                      "Resume the level; do not re-implement; complete the pending reviews.\n"
                      "The reviews already done stay counted: this attempt must complete "
                      "the reviews still missing (need minus reviewer).\n")
    t["feedback_file"] = str(fb)
    t["review_remediated"] = True
    t["review_base_attempt"] = t.get("attempt")
    _requeue(rd, tramo, t)
    return "remediate"


def _step(state: dict, rf: Path, rd: Path, tramo: str, now: float) -> dict | None:
    """Advance one tramo. None = it is done; otherwise the action to return."""
    t = _tramo_entry(state, tramo)
    cfg = state.get("tramos_config", {})
    n = None  # commits of a level that ended without closing: partial progress
    if t["status"] == "done":
        return None
    mark_path = Path(rd) / "marks" / f"{tramo}.json"
    mark = read_mark(rd, tramo)
    if mark and mark.get("forced") and mark.get("status") == "DONE" and (
            t["status"] != "pending" or t.get("dispatched_at") is None
            or _fresh(mark_path, t["dispatched_at"])):
        _ensure_attempt(state, rf, t)
        _accepted(state, rf, tramo, t, mark)
        return None

    if t["status"] in ("blocked", "failed"):
        return {"action": "stop", "status": t["status"].upper(), "reason": t.get("reason")}

    if t["status"] == "dispatched":
        if mark and not _fresh(mark_path, t.get("dispatched_at")):
            mark = None  # left by a previous attempt
        status = mark.get("status") if mark else None
        # Neither _valid_done nor _has_progress reads attempts, so the review
        # gate can run before _ensure_attempt: its `wait` leaves no attempt behind.
        valid_done = status == "DONE" and _valid_done(state, rf, t, mark)
        progress = (not valid_done and status not in ("BLOCKED", "FAILED")
                    and _has_progress(state, rf, t))
        if (valid_done or progress) and t["kind"] == "level":
            out = _review_gate(state, rf, rd, tramo, t, now)
            if out == "remediate":
                return _dispatch(state, rf, rd, tramo, t, now, False)
            if out:
                return out
        _ensure_attempt(state, rf, t)
        if valid_done:
            _accepted(state, rf, tramo, t, mark)
            return None
        if status == "BLOCKED":
            return _stop_tramo(state, t, "BLOCKED", mark.get("reason") or "blocked", now)
        if status == "FAILED":
            t["failed"] = int(t.get("failed", 0)) + 1
            if t["failed"] > int(cfg.get("retries_failed", 0)):
                return _stop_tramo(state, t, "FAILED", mark.get("reason") or "failed", now)
            _requeue(rd, tramo, t)
        else:  # no mark, or DONE without its artifacts
            if progress:
                _accepted(state, rf, tramo, t, mark)
                return None
            n = _partial_commits(state, tramo, t) if t["kind"] == "level" else None
            if n:  # > 0: partial progress, it does not count as no_progress
                _engine_log(rf, state.get("ticket_key"), "partial_progress", tramo,
                            {"commits": n})
                _requeue(rd, tramo, t)
            else:
                t["no_progress"] = int(t.get("no_progress", 0)) + 1
                if t["no_progress"] > int(cfg.get("retries_no_progress", 0)):
                    return _stop_tramo(state, t, "FAILED", "no progress", now)
                _requeue(rd, tramo, t)

    # pending, or being re-dispatched
    free = False
    if t["kind"] in ("spec", "plan"):
        name = "spec" if t["kind"] == "spec" else "plan"
        cp = state.setdefault("checkpoints", {}).get(name) or {}
        free = cp.get("result") == "rejected"  # a rejection does not use budget
    out = _dispatch(state, rf, rd, tramo, t, now, free)
    if free and out.get("action") == "dispatch":
        state["checkpoints"][name] = None  # only once the rejection was really served
    if n and out.get("action") == "dispatch":
        out["partial_progress"] = {"commits": n}
    return out


def _po_choices(spec_path: Path) -> list[dict]:
    """Rows of the `## Open Questions` table with a cell that starts with
    `[po-choice]`, in any column: `| 2 | <question> | [po-choice] | Yes |` or
    `| [po-choice] <question> | Yes | <opt> / <opt> |`. The question is the tag
    cell without the tag, or the Question cell (`cells[1]`, 4+ cells) when that
    leaves it empty. Options come from the last cell only when it holds ` / `
    and is not the tag cell; otherwise `[]` (a malformed row still counts)."""
    try:
        lines = Path(spec_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out, inside = [], False
    for line in lines:
        if line.startswith("## "):
            inside = line[3:].strip().lower() == "open questions"
            continue
        line = line.strip()
        if not inside or not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        tag = next((i for i, c in enumerate(cells) if c.startswith("[po-choice]")), None)
        if tag is None:
            continue
        question = cells[tag][len("[po-choice]"):].strip()
        if not question and len(cells) >= 4:
            question = cells[1]
        last = len(cells) - 1
        options = ([o.strip() for o in cells[last].split(" / ") if o.strip()]
                   if last != tag and " / " in cells[last] else [])
        out.append({"question": question, "options": options})
    return out


def _gate(state: dict, name: str, cp: str, auto: bool, rf: Path | None = None) -> dict | None:
    c = state.setdefault("checkpoints", {}).get(name)
    if c and c.get("result") == "approved":
        return None
    if (not c and cp == "CP1" and rf is not None
            and (state.get("auto") or state.get("unattended"))):
        choices = _po_choices(Path(rf) / "spec.md")
        if choices:  # an explicit PO choice is never decided by the agent
            first = choices[0]
            state["pending_decision"] = {"question": first["question"],
                                         "options": first["options"], "at": now_iso(),
                                         "source": "po-choice"}
            return {"action": "stop", "status": "AWAITING",
                    "reason": f"decision: {first['question']}"}
    if not c and auto and cp != "CP3":  # CP3 is human even in --auto
        state["checkpoints"][name] = {"result": "approved", "at": now_iso(), "auto": True}
        return None
    state["current_phase"] = f"checkpoint-{name}"
    if not c:  # first presentation; a served rejection already cleared the entry
        state["checkpoints"][name] = {"presented_at": now_iso()}
    elif not c.get("presented_at"):
        c["presented_at"] = now_iso()
    return {"action": "checkpoint", "cp": cp}


def _maybe_handoff(state: dict, rf: Path) -> dict | None:
    """Hand the rest of the run to the external driver when it is long enough."""
    cfg = state.get("unattended_cfg") or {}
    root = Path(rf).parents[2]
    # A sprint ticket (sprint_context_file, or the serial path's root
    # sprint-context.yml that _base_ref also reads) never hands off on its own.
    if (not state.get("unattended_ok") or state.get("unattended")
            or state.get("unattended_handed_off")
            or state.get("sprint_context_file") or (root / "sprint-context.yml").exists()
            or cfg.get("enabled") is False):
        return None
    threshold = cfg.get("level_threshold")
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        threshold = DEFAULT_LEVEL_THRESHOLD
    tramos = state.get("tramos") or {}
    levels = sum(1 for q in state["tramo_queue"] if q.get("kind") == "level"
                 and (tramos.get(q["tramo"]) or {}).get("status") != "done")
    if levels <= threshold:
        return None
    auto = bool(state.get("auto"))
    mode = "full" if auto else "until_cp3"
    handle = fad_unattended.new_handle(root, "ticket", state["ticket_key"], mode, auto)
    state["unattended"] = {"mode": mode, "handle": str(handle), "since": now_iso()}
    state["unattended_handed_off"] = True
    return {"action": "handoff", "mode": mode, "handle": str(handle)}


def decide(state: dict, run_folder: Path, run_dir: Path, now: float) -> dict:
    """Next action of the run. Mutates `state` (the caller saves it). Besides
    reading marks and artifacts it only writes the dry-run diff.patch, archived
    marks and parent-session.json."""
    if not state.get("run_id"):
        return dict(LEGACY_STOP)
    rf, rd = Path(run_folder), Path(run_dir)
    auto = bool(state.get("auto"))

    for tramo, cp in (("spec", "CP1"), ("plan", "CP2")):
        out = _step(state, rf, rd, tramo, now) or _gate(state, CP_NAMES[cp], cp, auto, rf)
        if out:
            return out

    if not state.get("tramo_queue"):
        _seed_queue(rf, state)
    if not state.get("active_repos"):
        return _terminal(state, "blocked", "BLOCKED",
                         "plan has no repo-attributable tasks", now)
    if state.get("dry_run"):
        _atomic_write(rf / "diff.patch", DRY_RUN_NOTE)
        return _terminal(state, "completed_dry_run", "COMPLETE", "completed_dry_run", now,
                         error=False)
    handoff = _maybe_handoff(state, rf)
    if handoff:
        return handoff
    if not state.setdefault("steps", {}).get("branches"):
        state["current_phase"] = "create-branches"
        return {"action": "branches", "repos": state["active_repos"]}

    for q in state["tramo_queue"]:
        out = _step(state, rf, rd, q["tramo"], now)
        if out:
            return out

    c = state["checkpoints"].get("diff")
    if c and c.get("result") == "rejected":
        return _terminal(state, "rejected_at_cp3", "BLOCKED", "rejected_at_cp3", now)
    out = _gate(state, "diff", "CP3", auto)
    if out:
        return out
    return {"action": "stop", "status": "COMPLETE", "reason": "completed"}


# ------------------------------------------------------- handlers: decisions

def cmd_next(args) -> dict:
    rf = _folder(args)
    state = load_state(rf)
    if not state.get("run_id"):
        return dict(LEGACY_STOP)
    if state["run_id"] != args.run:
        raise FadError(f"run {args.run} is not the current run of {args.key}")
    rd = run_dir(rf, args.run)
    before = _count_attempts(state)
    out = decide(state, rf, rd, time.time())
    warnings = state.pop("_warnings", [])
    for w in warnings:
        _engine_log(rf, state["ticket_key"], w["code"], w["tramo"], w["message"])
    save_state(rf, state)
    if _count_attempts(state) > before:
        _write_telemetry(rd, state)
    if warnings:
        out["warnings"] = warnings
    return out


def _count_attempts(state: dict) -> int:
    return sum(len(t.get("attempts") or []) for t in state.get("tramos", {}).values())


def _derive(state: dict) -> None:
    attempts = [a for t in state.get("tramos", {}).values() for a in t.get("attempts", [])]
    state["tokens_consumed"] = sum(a["tokens"] for a in attempts if a.get("tokens") is not None)
    by_source = {"notice": 0, "transcript": 0, "legacy": 0}
    for a in attempts:
        if a.get("tokens") is None:
            continue
        src = a["tokens_source"] if "tokens_source" in a else "legacy"
        by_source[src if src in ("notice", "transcript") else "legacy"] += a["tokens"]
    state["tokens_by_source"] = by_source
    costs = [a["cost_usd"] for a in attempts if a.get("cost_usd") is not None]
    state["cost_usd"] = sum(costs) if costs else None
    # "transcript" if every attempt is transcript-priced, "unavailable" if none has
    # a cost, otherwise "estimate"
    if not costs:
        state["cost_source"] = "unavailable"
    elif attempts and all(a.get("cost_source") == "transcript" for a in attempts):
        state["cost_source"] = "transcript"
    else:
        state["cost_source"] = "estimate"
    peaks = [a["peak_context"] for a in attempts if a.get("peak_context") is not None]
    state["peak_context"] = max(peaks) if peaks else None


def _write_telemetry(rd: Path, state: dict) -> None:
    _write_json(Path(rd) / "telemetry.json", {
        "run_id": state["run_id"],
        "tramos": state.get("tramos", {}),
        "totals": {"tokens_consumed": state.get("tokens_consumed", 0),
                   "tokens_by_source": state.get("tokens_by_source"),
                   "cost_usd": state.get("cost_usd"),
                   "peak_context": state.get("peak_context"),
                   "dispatches": state.get("dispatch_count", 0)},
    })


def cmd_dispatched(args) -> dict:
    rf, state, _ = _load_run(args)
    t = _tramo_entry(state, args.tramo)
    if t["status"] != "dispatched":
        raise FadError(f"tramo {args.tramo} is not dispatched")
    out = {"ok": True, "tramo": args.tramo, "agent_id": args.agent_id}
    prev = t.get("agent_id")
    if prev == args.agent_id:
        return out
    if prev:
        out["replaced"] = prev
    t["agent_id"] = args.agent_id
    ids = t.setdefault("agent_ids", [])
    if not any(e.get("agent_id") == args.agent_id for e in ids):
        ids.append({"agent_id": args.agent_id, "attempt": t.get("attempt")})
    save_state(rf, state)
    return out


def _find_attempt(t: dict, agent_id: str) -> dict | None:
    return next((a for a in t.get("attempts", []) if a.get("agent_id") == agent_id), None)


def _set_tokens(a: dict) -> None:
    """tokens = the final notice when there is one, else the transcript sum."""
    if a.get("tokens_notice") is not None:
        a["tokens"], a["tokens_source"] = a["tokens_notice"], "notice"
    elif a.get("tokens_transcript") is not None:
        a["tokens"], a["tokens_source"] = a["tokens_transcript"], "transcript"
    else:
        a["tokens"], a["tokens_source"] = None, None


def _touch_parent_session(rf: Path, session_id: str | None) -> None:
    if not session_id:
        return
    path = _parent_session_path(rf)
    ps = _read_json(path) or {"started_at": now_iso(), "dispatches": 0}
    ps["session_id"] = session_id
    _write_json(path, ps)


def _make_attempt(state: dict, rf: Path, t: dict, agent_id: str, tokens_notice: int | None,
                  tool_uses: int | None, duration_ms: int | None, recorded_by: str,
                  late: bool = False) -> dict:
    """Create the attempt of `agent_id` and append it to the tramo. The caller
    saves state.json and telemetry.json."""
    spec = state.get("tramos_config", {}).get(t["kind"], {})
    model = spec.get("model")
    res = fad_cost.tramo_cost(agent_id, fad_cost.claude_home(), fad_cost.load_rates(),
                              model, tokens_notice)
    entry = next((e for e in t.get("agent_ids") or [] if e.get("agent_id") == agent_id), None)
    number = entry["attempt"] if entry else t.get("attempt")
    a = {
        "attempt": number,
        # a late record of an earlier dispatch must not inherit the current head
        "head_sha": t.get("head_sha") if number == t.get("attempt") else None,
        "agent_id": agent_id, "model": model, "effort": spec.get("effort"),
        "tokens_notice": tokens_notice, "tokens_transcript": res["tokens_transcript"],
        "tool_uses": tool_uses, "duration_ms": duration_ms, "cost_usd": res["cost_usd"],
        "cost_source": res["cost_source"], "peak_context": res["peak_context"],
        "peak_context_nested": res["peak_context_nested"], "session_id": res["session_id"],
        "recorded_at": now_iso(), "recorded_by": recorded_by, "late": late,
    }
    _set_tokens(a)
    t["attempts"].append(a)
    _touch_parent_session(rf, res["session_id"])
    _derive(state)
    return a


def _refresh_attempt(state: dict, rf: Path, t: dict, a: dict, tokens_notice: int | None,
                     tool_uses: int | None, duration_ms: int | None) -> bool:
    """Upsert on an existing attempt: a larger final notice replaces the previous
    one; the transcript figures are always recomputed. Returns `updated`."""
    updated = False
    if tokens_notice is not None and (a.get("tokens_notice") is None
                                      or tokens_notice > a["tokens_notice"]):
        a["tokens_notice"], a["tool_uses"], a["duration_ms"] = tokens_notice, tool_uses, duration_ms
        a["recorded_at"] = now_iso()
        updated = True
    spec = state.get("tramos_config", {}).get(t["kind"], {})
    res = fad_cost.tramo_cost(a["agent_id"], fad_cost.claude_home(), fad_cost.load_rates(),
                              a.get("model") or spec.get("model"), a.get("tokens_notice"))
    a["tokens_transcript"] = res["tokens_transcript"]
    a["cost_usd"], a["cost_source"] = res["cost_usd"], res["cost_source"]
    a["peak_context"], a["peak_context_nested"] = res["peak_context"], res["peak_context_nested"]
    a["session_id"] = res["session_id"]
    _set_tokens(a)
    _touch_parent_session(rf, res["session_id"])
    _derive(state)
    return updated


_AC_BULLET = re.compile(r"^\s*[-*] (✅|❓)")
_AC_COVERAGE = "**Verifiable coverage:**"


def _normalize_ac_review(rf: Path, state: dict) -> bool:
    """Recount the criteria bullets of ac-review.md and rewrite its coverage line
    (N/M, N = checked bullets, M = checked + needs-review) so the numbers do not
    depend on the model's arithmetic. Sets state["ac_review"]. False, with nothing
    touched, when the file or the coverage line is missing."""
    path = Path(rf) / "ac-review.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    lines = text.split("\n")
    idx = next((i for i, ln in enumerate(lines) if ln.lstrip().startswith(_AC_COVERAGE)), None)
    if idx is None:
        return False
    marks = [m.group(1) for m in (_AC_BULLET.match(ln) for ln in lines) if m]
    verified, review = marks.count("✅"), marks.count("❓")
    indent = lines[idx][:len(lines[idx]) - len(lines[idx].lstrip())]
    lines[idx] = f"{indent}{_AC_COVERAGE} {verified}/{verified + review}"
    new = "\n".join(lines)
    if new != text:
        _atomic_write(path, new)
    state["ac_review"] = {"verified": verified, "needs_human_review": review}
    return True


def cmd_record(args) -> dict:
    late = bool(args.late)
    if not late and not args.agent_id:
        raise FadError("--agent-id is required without --late")
    rf, state, rd = _load_run(args)
    t = _tramo_entry(state, args.tramo)
    if not late and read_mark(rd, args.tramo) is None:
        return {"ok": True, "pending": True, "tramo": args.tramo,
                "reason": "no mark yet: interim notification, wait for the final one"}
    agent_id = args.agent_id or t.get("agent_id")
    if not agent_id:
        raise FadError(f"no agent id for tramo {args.tramo}")
    a = _find_attempt(t, agent_id)
    if a:
        updated = _refresh_attempt(state, rf, t, a, args.tokens, args.tool_uses, args.duration_ms)
        if late:
            a["recorded_by"], a["late"] = "record-late", True
        out = {"ok": True, "duplicate": True, "updated": updated, "tramo": args.tramo}
    else:
        a = _make_attempt(state, rf, t, agent_id, args.tokens, args.tool_uses, args.duration_ms,
                          "record-late" if late else "record", late)
        out = {"ok": True, "duplicate": False, "tramo": args.tramo,
               "cost_usd": a["cost_usd"], "cost_source": a["cost_source"]}
    if args.agent_id and t.get("agent_id") and t["agent_id"] != args.agent_id:
        out["agent_id_mismatch"] = t["agent_id"]
    if t.get("kind") == "closure":
        _normalize_ac_review(rf, state)
    save_state(rf, state)
    _write_telemetry(rd, state)
    return out


def cmd_cost(args) -> dict:
    return fad_cost.tramo_cost(args.agent_id, fad_cost.claude_home(), fad_cost.load_rates(),
                               args.model, args.tokens)


def _log_event(raw: str) -> dict:
    try:
        if raw == "-":
            # Bytes, not text: the console encoding on Windows is not UTF-8.
            # utf-8-sig drops the BOM that Windows PowerShell 5.1 may prepend.
            raw = sys.stdin.buffer.read().decode("utf-8-sig")
        event = json.loads(raw)
    except ValueError as e:
        raise FadError(f"invalid --event-json: {e}")
    if not isinstance(event, dict):
        raise FadError("--event-json must be a JSON object")
    return event


def cmd_log(args) -> dict:
    event = _log_event(args.event_json)
    ts = now_iso()
    entry = {"ts": ts}
    if args.key is not None:
        if args.key.strip() in ("", ".", "..") or "/" in args.key or "\\" in args.key:
            raise FadError(f"--key must be a ticket key: {args.key!r}")
        folder = _folder(args)
        if not folder.is_dir():
            raise FadError(f"no run folder {folder}")
        path = folder / "run.log"
        entry["ticket"] = args.key
    else:
        path = _project_root(args) / args.sprint_log
        if path.name != "sprint.log" or not path.parent.is_dir():
            raise FadError(f"--sprint-log must be a sprint.log in an existing folder: {path}")
    event.pop("ts", None)
    entry.update(event)
    try:
        _append_jsonl(path, entry)
    except (OSError, UnicodeEncodeError) as e:
        raise FadError(f"cannot write {path}: {e}")
    return {"ok": True, "ts": ts}


def _complete_global_entry(root: Path, state: dict) -> bool:
    """Fill pr_urls/pr_url of this run's entry in state.global.json (written by
    fad-commit with pr_urls null). Never creates an entry; False when not found."""
    path = Path(root) / ".fad" / "state.global.json"
    data = _read_json(path)
    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        return False
    for entry in reversed(runs):
        if (isinstance(entry, dict) and entry.get("ticket_key") == state.get("ticket_key")
                and entry.get("started_at") == state.get("started_at")):
            if state.get("pr_urls"):
                urls = state["pr_urls"]
                entry["pr_urls"] = urls
                entry["pr_url"] = next((urls[r] for r in state.get("active_repos", [])
                                        if urls.get(r)), None)
            if state.get("closure_incomplete"):
                entry["closure_incomplete"] = state["closure_incomplete"]
            _write_json(path, data)
            return True
    return False


CLOSE_REJECTION_CAP = 2
PHASES = ("commit", "pr")


PUSHED = ("pushed", "already_pushed")
PUSH_FAILED = ("failed", "diverged")


def _closing_repos(state: dict) -> list[str]:
    """Repos the closure covers: a partial approval at CP3 narrows the active ones."""
    return state.get("approved_repos") or state.get("active_repos") or []


def _pr_expected(state: dict) -> bool:
    if (not state.get("auto") or state.get("dry_run") or state.get("sprint_skip_pr")
            or state.get("auto_pr_disabled") or state.get("auto_push_disabled")
            or state.get("sprint_deferred_push")):
        return False
    repos = _closing_repos(state)
    pushed = state.get("push_status") or {}
    # A repo with no recorded status does not switch the check off.
    return bool(repos) and all(pushed.get(r) in (None, *PUSHED) for r in repos)


def _missing_phases(state: dict, rd: Path) -> list[str]:
    """Phases the run must have marked (phase-done) before closing as completed."""
    needed = ["commit"] + (["pr"] if _pr_expected(state) else [])
    return [ph for ph in needed if not (Path(rd) / "marks" / f"phase-{ph}.json").exists()]


def _verify_phase(state: dict, phase: str,
                  jira_status: str | None) -> tuple[list[dict], list[dict]]:
    """(problems, unverified) of the facts behind a phase mark."""
    problems, unverified = [], []
    if state.get("dry_run"):
        return problems, unverified
    if phase == "commit" and not (jira_status or "").strip():
        problems.append({"repo": None, "code": "jira_status_missing",
                         "detail": "--jira-status-before is required: the ticket status "
                                   "before the transition"})
    if phase == "pr" and not _pr_expected(state):
        return problems, unverified
    key = state.get("ticket_key")
    branches = state.get("branches") or {}
    bases = state.get("effective_base") or {}
    pushed = state.get("push_status") or {}
    urls = state.get("pr_urls") or {}
    # In --auto a missing push status is not proof that no push was due.
    push_due = bool(state.get("auto")) and not state.get("sprint_deferred_push")
    for repo in _closing_repos(state):
        # "" and not None: a repo without a path must not be checked in the current directory.
        path = _repo_path(state, repo) or ""
        if phase == "commit":
            status = pushed.get(repo)
            on_remote = (not state.get("auto_push_disabled")
                         and (status in (*PUSHED, *PUSH_FAILED)
                              or (status is None and push_due)))
            found = fad_closure.check_commit(repo, path, key, branches.get(repo),
                                             bases.get(repo), on_remote)
            if on_remote and status in PUSH_FAILED:
                # A push recorded as failed needs proof; "could not check" is not enough.
                found = (found[0] + found[1], [])
        else:
            found = fad_closure.check_pr(repo, path, branches.get(repo), bases.get(repo),
                                         urls.get(repo))
        problems += found[0]
        unverified += found[1]
    return problems, unverified


def cmd_phase_done(args) -> dict:
    rf, state, rd = _load_run(args)
    problems, unverified = _verify_phase(state, args.phase, args.jira_status_before)
    if problems:
        _engine_log(rf, state.get("ticket_key"), "phase_unverified", None, problems)
        skill = "fad-commit" if args.phase == "commit" else "fad-create-pr"
        return {"ok": False, "reason": "phase_unverified", "phase": args.phase,
                "problems": problems,
                "next": f"fix the listed problems with the remaining steps of the {skill} skill, "
                        "then call phase-done again once; if it is still rejected, continue to close"}
    mark = {"phase": args.phase, "ts": now_iso(), "verified": not unverified}
    if unverified:
        mark["unverified"] = unverified
    if args.phase == "commit" and (args.jira_status_before or "").strip():
        mark["jira_status_before"] = args.jira_status_before
    _write_json(rd / "marks" / f"phase-{args.phase}.json", mark)
    out = {"ok": True, "phase": args.phase, "verified": not unverified}
    if unverified:
        _engine_log(rf, state.get("ticket_key"), "phase_not_verified", None, unverified)
        msg = "; ".join(f"{u['repo']}: {u['code']} ({u['detail']})" for u in unverified)
        out["warnings"] = [{"code": "phase_not_verified", "tramo": None, "message": msg}]
    return out


def cmd_close(args) -> dict:
    rf, state, rd = _load_run(args)
    incomplete = None
    if args.status == "completed" and state.get("run_id") and not state.get("dry_run"):
        missing = _missing_phases(state, rd)
        if missing:
            attempts = int(state.get("close_rejections") or 0)
            if attempts < CLOSE_REJECTION_CAP:
                state["close_rejections"] = attempts + 1
                save_state(rf, state)
                _engine_log(rf, state.get("ticket_key"), "close_rejected_missing_phase", None,
                            {"missing": missing, "attempt": attempts + 1})
                if "commit" in missing:
                    nxt = "invoke the fad-commit skill, "
                    nxt += "then the fad-create-pr skill, " if _pr_expected(state) else ""
                else:
                    nxt = "invoke the fad-create-pr skill, "
                return {"ok": False, "reason": "missing_phase", "missing": missing,
                        "attempt": attempts + 1, "next": nxt + "then call close again"}
            incomplete = missing
            state["closure_incomplete"] = missing
            _engine_log(rf, state.get("ticket_key"), "closure_incomplete", None,
                        {"missing": missing})
    if state.get("runs"):
        state["runs"][-1]["status"] = args.status
        if not state["runs"][-1].get("ended_at"):
            state["runs"][-1]["ended_at"] = now_iso()
        _copy_cost(state, state["runs"][-1])
    state.pop("unattended", None)
    _derive(state)
    save_state(rf, state)
    _write_telemetry(rd, state)
    out = {"ok": True, "status": args.status}
    if incomplete:
        out["closure_incomplete"] = incomplete
    missing = [name for name, t in state.get("tramos", {}).items()
               if t.get("status") == "done" and not t.get("attempts")]
    if missing:
        msg = "tramos done without attempt: " + ", ".join(missing)
        out["tramos_without_attempt"] = missing
        out["warnings"] = [{"code": "tramos_without_attempt", "tramo": None, "message": msg}]
        _engine_log(rf, state.get("ticket_key"), "tramos_without_attempt", None, msg)
    if args.status == "completed" and (state.get("pr_urls") or incomplete):
        try:
            found = _complete_global_entry(_project_root(args), state)
        except FadError as e:  # a corrupt state.global.json never fails the close
            _engine_log(rf, state.get("ticket_key"), "global_entry_unreadable", None,
                        f"{e}; pr_urls not recorded")
        else:
            if not found:
                _engine_log(rf, state.get("ticket_key"), "global_entry_missing", None,
                            "no state.global.json entry for this run; pr_urls not recorded")
    return out


def cmd_sprint_budget(args) -> dict:
    root = _project_root(args)
    sprint_path = Path(args.sprint_state)
    sprint = _read_json(sprint_path)
    if not isinstance(sprint, dict):
        raise FadError(f"no sprint state at {sprint_path}")
    total = 0
    by_source = {"notice": 0, "transcript": 0, "legacy": 0}
    for level in (sprint.get("levels") or {}).values():
        for key in (level or {}).get("tickets", []):
            st = _read_json(root / ".fad" / "runs" / key / "state.json")
            st = st or {}
            consumed = int(st.get("tokens_consumed") or 0)
            total += consumed
            src = st.get("tokens_by_source")
            if isinstance(src, dict):
                for k in by_source:
                    by_source[k] += int(src.get(k) or 0)
            else:
                by_source["legacy"] += consumed
    sprint["tokens_consumed"] = total
    sprint["tokens_by_source"] = by_source
    _write_json(sprint_path, sprint)
    budget = sprint.get("token_budget")
    return {"tokens_consumed": total, "token_budget": budget,
            "over_90": bool(budget) and total >= 0.9 * budget,
            "tokens_by_source": by_source}


# ------------------------------------------------------ handlers: unattended

def _handle_args(args) -> tuple[Path, dict]:
    path = Path(args.handle)
    try:
        return path, fad_unattended.read_handle(path)
    except ValueError as e:
        raise FadError(str(e))


def cmd_unattended_check(args) -> dict:
    return fad_unattended.check_prereqs(fad_cost.claude_home())


def _profile_mcps(profile_path: Path) -> set[str]:
    """MCP server names (`mcp__<name>...`) the permission profile allows."""
    try:
        data = json.loads(Path(profile_path).read_text(encoding="utf-8"))
        allow = data["permissions"]["allow"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise FadError(f"cannot read permission profile {profile_path}: {e}")
    return {str(p)[len("mcp__"):].split("__")[0] for p in allow
            if isinstance(p, str) and p.startswith("mcp__")}


_JIRA_MCP_VALUE = r"[\"']?([^\"'\s#,}]+)"


def _config_jira_mcp(root: Path) -> str | None:
    """`unattended.jira_mcp` of fad.config.yml (line-based, like _base_ref).
    Reads both the indented block and the inline map `unattended: {jira_mcp: X}`."""
    try:
        lines = (Path(root) / "fad.config.yml").read_text(
            encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    inside = False
    for line in lines:
        m = re.match(r"^unattended:\s*\{(.*)\}\s*(#.*)?$", line)
        if m:
            m = re.search(r"(?:^|,)\s*jira_mcp:\s*" + _JIRA_MCP_VALUE, m.group(1))
            return m.group(1) if m else None
        if re.match(r"^unattended:\s*(#.*)?$", line):
            inside = True
            continue
        if not inside or not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            break
        m = re.match(r"^\s+jira_mcp:\s*" + _JIRA_MCP_VALUE, line)
        if m:
            return m.group(1)
    return None


DASHBOARD_WAIT_SECONDS = 20.0


def _dashboard_url(workdir: Path, timeout: float = DASHBOARD_WAIT_SECONDS,
                   poll: float = 0.5) -> str | None:
    """URL of the driver dashboard from <workdir>/.driver-dashboard.json, polled
    until it has a positive integer port; None when the deadline passes."""
    path = Path(workdir) / ".driver-dashboard.json"
    deadline = time.monotonic() + timeout
    while True:
        try:
            port = json.loads(path.read_text(encoding="utf-8")).get("port")
        except (OSError, ValueError, AttributeError):
            port = None
        if isinstance(port, int) and not isinstance(port, bool) and port > 0:
            return f"http://localhost:{port}/"
        if time.monotonic() >= deadline:
            return None
        time.sleep(min(poll, max(0.0, deadline - time.monotonic())))


def cmd_unattended_launch(args) -> dict:
    root = _project_root(args)
    path, handle = _handle_args(args)
    try:
        profile = "unattended-full" if handle.get("mode") == "full" else "unattended-until-cp3"
        prereqs = fad_unattended.check_prereqs(fad_cost.claude_home())
        if not prereqs.get("ok"):
            raise FadError(prereqs.get("reason") or "unattended prerequisites not met")
        jira_mcp = DEFAULT_JIRA_MCP
        if args.jira_mcp:
            jira_mcp = args.jira_mcp
        elif handle.get("kind") == "ticket":
            state = _read_json(root / ".fad" / "runs" / str(handle.get("ref")) / "state.json") or {}
            jira_mcp = (state.get("unattended_cfg") or {}).get("jira_mcp") or jira_mcp
        else:
            jira_mcp = _config_jira_mcp(root) or jira_mcp
        profile_path = PROFILES_DIR / f"{profile}.settings.json"
        allowed = _profile_mcps(profile_path)
        if jira_mcp not in allowed:
            raise FadError(f"unattended.jira_mcp {jira_mcp!r} is not allowed by the {profile} "
                           f"profile (allowed: {', '.join(sorted(allowed)) or 'none'})")
        argv = fad_unattended.driver_argv(prereqs, root, path, profile_path, jira_mcp)
        try:
            pid = fad_unattended.launch_driver(argv)
        except (fad_unattended.DriverLaunchError, OSError) as e:
            raise FadError(f"unattended driver launch failed: {e}")
    except (FadError, OSError):
        # no driver exists: a handle left without status would keep the start
        # window closed for the in-session fallback
        path.unlink(missing_ok=True)
        raise
    workdir = fad_unattended.handle_workdir(path)
    return {"launched": True, "pid": pid, "workdir": str(workdir),
            "status_file": str(workdir / ".driver-status.json"),
            "dashboard_url": _dashboard_url(workdir, timeout=DASHBOARD_WAIT_SECONDS)}


def cmd_unattended_abort(args) -> dict:
    rf, state, _ = _load_run(args)
    handle = (state.pop("unattended", None) or {}).get("handle")
    save_state(rf, state)
    if handle:
        try:
            Path(handle).unlink()
        except FileNotFoundError:
            pass
    return {"ok": True}


def cmd_unattended_handoff(args) -> dict:
    root = _project_root(args)
    if not args.auto:
        raise FadError("sprint and queue go unattended only with --auto")
    total = queue_id = None
    if args.kind == "count":
        queue = fad_queue.queue_status(root)
        total, queue_id = queue.get("count_total"), queue.get("queue_id")
    path = fad_unattended.new_handle(root, args.kind, args.ref, "full", True,
                                     count_total=total, queue_id=queue_id)
    return {"handle": str(path)}


def _unreadable(path: Path) -> dict:
    return fad_unattended._resp("failed", None, reason=f"state not readable: {path}")


def _read_or_none(path: Path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def cmd_unattended_step(args) -> dict:
    root = _project_root(args)
    path, handle = _handle_args(args)
    kind, ref = handle.get("kind"), str(handle.get("ref"))
    if kind == "ticket":
        sp = root / ".fad" / "runs" / ref / "state.json"
        state = _read_or_none(sp)
        return fad_unattended.ticket_step(state, handle, path, root) if state else _unreadable(sp)
    if kind == "sprint":
        sp = root / ".fad" / "sprints" / ref / "sprint-state.json"
        sprint = _read_or_none(sp)
        return fad_unattended.sprint_step(sprint, handle, path, root) if sprint else _unreadable(sp)
    if kind == "count":
        qp = root / ".fad" / "queue.json"
        queue = fad_queue.queue_status(root) if _read_or_none(qp) is not None else None
        if queue is None:
            return _unreadable(qp)
        try:
            fad_queue.check_queue_id(queue, handle.get("queue_id"))
        except ValueError as e:
            return fad_unattended._resp("failed", None, reason=str(e))
        current = None
        if queue.get("current"):
            cp = root / ".fad" / "runs" / queue["current"] / "state.json"
            current = _read_or_none(cp)
            if current is None:
                return _unreadable(cp)
        return fad_unattended.count_step(queue, current, handle, path, root)
    raise FadError(f"unknown handle kind: {kind!r}")


def cmd_pending_decision(args) -> dict:
    rf, state, _ = _load_run(args)
    if args.clear:
        state.pop("pending_decision", None)
    else:
        if not args.question:
            raise FadError("pending-decision needs --question or --clear")
        try:
            options = json.loads(args.options_json or "[]")
        except ValueError as e:
            raise FadError(f"invalid --options-json: {e}")
        if not isinstance(options, list):
            raise FadError("--options-json needs a JSON list")
        state["pending_decision"] = {"question": args.question, "options": options,
                                     "at": now_iso()}
    save_state(rf, state)
    return {"ok": True}


def _queue_call(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise FadError(str(e))


def _refuse_if_queue_driver_live(root: Path) -> None:
    """A queue handed to the driver cannot be replaced or cleared while the driver beats."""
    folder = Path(root) / ".fad" / "unattended"
    for h in sorted(folder.glob("count-*.json")) if folder.is_dir() else []:
        _refuse_if_driver_live({"handle": str(h)})


def cmd_queue_start(args) -> dict:
    root = _project_root(args)
    language = clean_language(args.language)
    _refuse_if_queue_driver_live(root)
    return _queue_call(fad_queue.queue_start, root, args.count, args.auto, language)


def _unclosed_run(root: Path, key: str) -> bool:
    """True when the ticket has a run whose last entry was never closed."""
    st = _read_json(Path(root) / ".fad" / "runs" / key / "state.json")
    if not isinstance(st, dict) or not st.get("run_id"):
        return False
    runs = st.get("runs") or []
    return bool(runs) and isinstance(runs[-1], dict) and runs[-1].get("status") in (None, "active")


def cmd_queue_advance(args) -> dict:
    root = _project_root(args)
    if args.status == "closed" and _unclosed_run(root, args.key):
        raise FadError(f"ticket {args.key} was not closed: call close first")
    queue_id = None
    if args.handle:
        _, handle = _handle_args(args)
        queue_id = handle.get("queue_id")
    else:
        # only the driver's own sessions (with --handle) advance a queue it runs
        _refuse_if_queue_driver_live(root)
    return _queue_call(fad_queue.queue_advance, root, args.key, args.status, queue_id)


def cmd_queue_status(args) -> dict:
    return fad_queue.queue_status(_project_root(args))


def cmd_queue_clear(args) -> dict:
    _refuse_if_queue_driver_live(_project_root(args))
    try:
        fad_queue.queue_clear(_project_root(args))
    except OSError as e:
        raise FadError(f"cannot clear queue: {e}") from e
    return {"ok": True}


# ----------------------------------------------------------------- parser

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise FadError(message)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="fad_tramo.py", description="FAD tramo engine")
    common = _Parser(add_help=False)
    common.add_argument("--project-root", default=None)
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=_Parser)

    def add(name, func, run=True):
        sp = sub.add_parser(name, parents=[common])
        sp.set_defaults(func=func)
        sp.add_argument("--key", required=True)
        if run:
            sp.add_argument("--run", required=True)
        return sp

    sp = add("start", cmd_start, run=False)
    sp.add_argument("--resume", action="store_true")
    sp.add_argument("--restart", action="store_true")
    sp.add_argument("--auto", action="store_true")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--config-json", required=True)
    sp.add_argument("--repo-worktrees-json")
    sp.add_argument("--sprint-context-file")
    sp.add_argument("--unattended-ok", action="store_true")
    sp.add_argument("--unattended")
    sp.add_argument("--threshold-json")
    sp.add_argument("--language")

    sp = sub.add_parser("session-reset", parents=[common])
    sp.set_defaults(func=cmd_session_reset)

    sp = add("finish", cmd_finish)
    sp.add_argument("--tramo", required=True)
    sp.add_argument("--status", required=True, choices=["DONE", "BLOCKED", "FAILED"])
    sp.add_argument("--reason", default="")
    sp.add_argument("--verify", choices=["green", "red"])
    sp.add_argument("--verify-retries", type=int, default=0)
    sp.add_argument("--task-commits", default="")

    sp = add("progress", cmd_progress)
    sp.add_argument("--tramo", required=True)
    sp.add_argument("--step", required=True, choices=["review-done"])

    sp = add("checkpoint", cmd_checkpoint)
    sp.add_argument("--cp", required=True, choices=list(CP_NAMES))
    sp.add_argument("--result", required=True, choices=["approved", "rejected"])
    sp.add_argument("--feedback-file")

    sp = add("ack", cmd_ack)
    sp.add_argument("--step", required=True, choices=["branches"])

    sp = add("override", cmd_override)
    sp.add_argument("--tramo", required=True)
    sp.add_argument("--action", required=True, choices=["force", "retry"])
    sp.add_argument("--reason", required=True)

    add("plan-tramos", cmd_plan_tramos)
    add("next", cmd_next)

    sp = add("dispatched", cmd_dispatched)
    sp.add_argument("--tramo", required=True)
    sp.add_argument("--agent-id", required=True)

    sp = add("record", cmd_record)
    sp.add_argument("--tramo", required=True)
    sp.add_argument("--agent-id")
    sp.add_argument("--tokens", type=int)
    sp.add_argument("--tool-uses", type=int)
    sp.add_argument("--duration-ms", type=int)
    sp.add_argument("--late", action="store_true")

    sp = sub.add_parser("cost", parents=[common])
    sp.set_defaults(func=cmd_cost)
    sp.add_argument("--agent-id", required=True)
    sp.add_argument("--model")
    sp.add_argument("--tokens", type=int)

    sp = sub.add_parser("log", parents=[common])
    sp.set_defaults(func=cmd_log)
    target = sp.add_mutually_exclusive_group(required=True)
    target.add_argument("--key")
    target.add_argument("--sprint-log")
    sp.add_argument("--event-json", required=True)

    sp = add("phase-done", cmd_phase_done)
    sp.add_argument("--phase", required=True, choices=list(PHASES))
    sp.add_argument("--jira-status-before")

    sp = add("close", cmd_close)
    sp.add_argument("--status", required=True, choices=["completed", "aborted"])

    sp = sub.add_parser("sprint-budget", parents=[common])
    sp.set_defaults(func=cmd_sprint_budget)
    sp.add_argument("--sprint-state", required=True)

    sp = sub.add_parser("unattended-check", parents=[common])
    sp.set_defaults(func=cmd_unattended_check)

    sp = sub.add_parser("unattended-launch", parents=[common])
    sp.set_defaults(func=cmd_unattended_launch)
    sp.add_argument("--handle", required=True)
    sp.add_argument("--jira-mcp")

    add("unattended-abort", cmd_unattended_abort)

    sp = sub.add_parser("unattended-handoff", parents=[common])
    sp.set_defaults(func=cmd_unattended_handoff)
    sp.add_argument("--kind", required=True, choices=["sprint", "count"])
    sp.add_argument("--ref", required=True)
    sp.add_argument("--auto", action="store_true")

    sp = sub.add_parser("unattended-step", parents=[common])
    sp.set_defaults(func=cmd_unattended_step)
    sp.add_argument("--handle", required=True)

    sp = add("pending-decision", cmd_pending_decision)
    sp.add_argument("--question")
    sp.add_argument("--options-json")
    sp.add_argument("--clear", action="store_true")

    sp = sub.add_parser("queue-start", parents=[common])
    sp.set_defaults(func=cmd_queue_start)
    sp.add_argument("--count", type=int, required=True)
    sp.add_argument("--auto", action="store_true")
    sp.add_argument("--language")

    sp = add("queue-advance", cmd_queue_advance, run=False)
    sp.add_argument("--status", required=True, choices=["started", "closed"])
    sp.add_argument("--handle")

    sub.add_parser("queue-status", parents=[common]).set_defaults(func=cmd_queue_status)
    sub.add_parser("queue-clear", parents=[common]).set_defaults(func=cmd_queue_clear)

    sp = sub.add_parser("config-check", parents=[common])
    sp.set_defaults(func=cmd_config_check)

    sp = sub.add_parser("branch-name", parents=[common])
    sp.set_defaults(func=cmd_branch_name)
    sp.add_argument("--ticket", required=True)
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        out = args.func(args)
        code = 0
    except FadError as e:
        out, code = {"error": str(e)}, 2
        if e.code:
            out["code"] = e.code
            out.update(e.extra)
    print(json.dumps(out))  # ASCII-escaped: a Windows pipe is cp1252
    return code


if __name__ == "__main__":
    sys.exit(main())
