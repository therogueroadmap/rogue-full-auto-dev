"""Unattended mode helpers: driver discovery, handoff handle, step classification.

Pure module. `fad_tramo.py` wires it as subcommands; the driver (multisession-dev-plugin)
calls `unattended-step` between headless sessions and acts on the response (spec 6.2).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

DRIVER_KEY = "multisession-dev-plugin@therogueroadmap"
MIN_DRIVER = (0, 3, 0)
_DRIVER_SCRIPT = Path("scripts") / "plan-session-driver.ps1"
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_NAME = "rogue-full-auto-dev"


def slash(skill: str) -> str:
    """Full slash form of a plugin skill."""
    return f"/{PLUGIN_NAME}:{skill}"


def _version_tuple(v: str | None) -> tuple:
    parts = []
    for p in (v or "").split("."):
        digits = "".join(c for c in p if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def find_driver(home: Path) -> tuple[Path | None, str | None]:
    try:
        data = json.loads((Path(home) / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    entries = (data.get("plugins") or {}).get(DRIVER_KEY) if isinstance(data, dict) else None
    if not entries:
        return None, None
    entry = next((e for e in entries if e.get("scope") == "user"), entries[0])
    install = entry.get("installPath")
    if not install:
        return None, None
    ps1 = Path(install) / _DRIVER_SCRIPT
    if not ps1.is_file():
        return None, None
    return ps1, entry.get("version")


def check_prereqs(home: Path) -> dict:
    pwsh = shutil.which("pwsh")
    ps1, version = find_driver(home)
    out = {"ok": False, "pwsh": pwsh, "driver": str(ps1) if ps1 else None,
           "driver_version": version, "reason": None}
    if not pwsh:
        out["reason"] = "pwsh not found"
    elif not ps1:
        out["reason"] = "multisession-dev-plugin not installed"
    elif _version_tuple(version) < MIN_DRIVER:
        out["reason"] = "driver 0.3.0 or later required"
    else:
        out["ok"] = True
    return out


# ------------------------------------------------------------------ handle

def new_handle(root: Path, kind: str, ref: str, mode: str, auto: bool,
               count_total: int | None = None, queue_id: str | None = None) -> Path:
    now = datetime.now(timezone.utc)
    hid = f"{kind}-{ref}-{now.strftime('%Y%m%dT%H%M%SZ')}"
    path = Path(root) / ".fad" / "unattended" / f"{hid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "id": hid, "kind": kind, "ref": ref, "mode": mode, "auto": bool(auto),
        "count_total": count_total, "queue_id": queue_id,
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }, indent=2), encoding="utf-8")
    return path


def read_handle(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"cannot read unattended handle {path}: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"cannot read unattended handle {path}: not an object")
    return data


def handle_workdir(handle_path: Path) -> Path:
    p = Path(handle_path)
    return p.with_suffix("")


# ------------------------------------------------------------------ fingerprints

def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _last_run_status(state: dict):
    runs = state.get("runs") or []
    return runs[-1].get("status") if runs else None


def ticket_fingerprint(state: dict) -> str:
    return _sha({
        "current_phase": state.get("current_phase"),
        "checkpoints": state.get("checkpoints"),
        "pending_decision": state.get("pending_decision"),
        "run_status": _last_run_status(state),
        "tramos": {k: [t.get("status"), len(t.get("attempts") or [])]
                   for k, t in (state.get("tramos") or {}).items()},
    })


def sprint_fingerprint(sprint_state: dict) -> str:
    return _sha({
        "current_phase": sprint_state.get("current_phase"),
        "levels": {str(n): (lv or {}).get("status")
                   for n, lv in (sprint_state.get("levels") or {}).items()},
        "merged_to_sprint": sprint_state.get("merged_to_sprint"),
        "failed_tickets": sprint_state.get("failed_tickets"),
        "blocked_tickets": sprint_state.get("blocked_tickets"),
        "pending_decision": sprint_state.get("pending_decision"),
    })


def count_fingerprint(queue: dict, state: dict | None) -> str:
    return _sha({
        "done": queue.get("done"), "current": queue.get("current"),
        "ticket": ticket_fingerprint(state) if state else None,
    })


# ------------------------------------------------------------------ steps

def _resp(action, fingerprint, *, prompt=None, effort=None, progress=None, add_dirs=None,
          watch_paths=None, reason=None, summary=None, resume_command=None,
          extras=None) -> dict:
    return {**(extras or {}), "action": action, "prompt": prompt, "effort": effort, "fingerprint": fingerprint,
            "progress": progress, "add_dirs": add_dirs or [], "watch_paths": watch_paths or [],
            "reason": reason, "summary": summary, "resume_command": resume_command}


def _suffix_auto(cmd: str, handle: dict) -> str:
    return cmd + (" --auto" if handle.get("auto") else "")


def _repo_dirs(state: dict) -> list[str]:
    wts = state.get("repo_worktrees") or {}
    active = state.get("active_repos") or []
    return [str(wts.get(r.get("id")) or r.get("path")) for r in (state.get("repos") or [])
            if r.get("path") and (not active or r.get("id") in active)]


def _step_extras(state: dict | None, handle: dict, title: str) -> dict:
    """Optional step fields for the driver: title, branch, tramo cost, base branch per repo dir."""
    out = {"title": title}
    if not state:
        return out
    if state.get("branch_name"):
        out["branch"] = state["branch_name"]
    costs = [a["cost_usd"] for t in (state.get("tramos") or {}).values()
             for a in ((t or {}).get("attempts") or [])
             if isinstance(a, dict) and isinstance(a.get("cost_usd"), (int, float))
             and not isinstance(a["cost_usd"], bool)]
    if costs:
        out["cost_usd"] = float(sum(costs))
    bases = state.get("effective_base") or {}
    active = state.get("active_repos") or []
    wts = state.get("repo_worktrees") or {}
    git_bases = {str(wts.get(r.get("id")) or r.get("path")): bases[r.get("id")]
                 for r in (state.get("repos") or [])
                 if r.get("path") and (not active or r.get("id") in active) and bases.get(r.get("id"))}
    if git_bases:
        out["git_bases"] = git_bases
    return out


def _watch(state: dict, root: Path) -> list[str]:
    rf = Path(root) / ".fad" / "runs" / str(state.get("ticket_key"))
    wts = state.get("repo_worktrees") or {}
    paths_by_id = {r.get("id"): r.get("path") for r in (state.get("repos") or [])}
    out = [str(rf / "state.json"), str(rf / "run.log")]
    for rid in state.get("active_repos") or []:
        base = wts.get(rid) or paths_by_id.get(rid)
        if base:
            out.append(str(Path(base) / "docs" / "superpowers" / "plans" / ".controller-state.json"))
    return out


def ticket_step(state: dict, handle: dict, handle_path: Path, root: Path) -> dict:
    key = state.get("ticket_key")
    phase = state.get("current_phase")
    fp = ticket_fingerprint(state)
    status = _last_run_status(state)
    tramos = state.get("tramos") or {}
    # Queue order first, then tramos that only exist in state["tramos"] (dict order).
    names = [q.get("tramo") for q in (state.get("tramo_queue") or []) if q.get("tramo")]
    names += [n for n in tramos if n not in names]
    names = list(dict.fromkeys(names))
    current = next((n for n in names if (tramos.get(n) or {}).get("status") == "dispatched"), phase)
    progress = {"label": f"{key} · {current}",
                "done": sum(1 for t in tramos.values() if (t or {}).get("status") == "done"),
                "total": len(names)}
    resume = _suffix_auto(f"{slash('fad-next-ticket')} --ticket {key} --resume", handle)
    suffix = "until CP3" if handle.get("mode") == "until_cp3" else "full"
    extras = _step_extras(state, handle, f"FAD · {key} · {suffix}")

    if status == "completed":
        urls = state.get("pr_urls") or {}
        ordered = [r for r in (state.get("active_repos") or []) if urls.get(r)]
        ordered += [r for r in urls if urls.get(r) and r not in ordered]
        pr = ", ".join(str(urls[r]) for r in ordered) or state.get("pr_url")
        parts = [f"PR {pr}"] if pr else []
        if state.get("jira_status"):
            parts.append(f"Jira {state['jira_status']}")
        if state.get("closure_incomplete"):
            parts.append("incomplete closure: " + ", ".join(map(str, state["closure_incomplete"])))
        return _resp("done", fp, progress=progress, summary=" · ".join(parts) or None, extras=extras)
    if phase == "completed_dry_run":
        return _resp("done", fp, progress=progress, extras=extras)
    if status == "aborted" or phase in ("blocked", "failed", "rejected_at_cp3"):
        return _resp("failed", fp, progress=progress, reason=state.get("last_error") or phase,
                     extras=extras)
    pd = state.get("pending_decision")
    if pd:
        q = pd.get("question") if isinstance(pd, dict) else pd
        return _resp("await", fp, progress=progress, reason="decision: " + str(q),
                     resume_command=resume, extras=extras)
    for name, t in tramos.items():
        if (t or {}).get("status") in ("blocked", "failed"):
            return _resp("failed", fp, progress=progress,
                         reason=f"{name}: {t.get('reason') or t.get('status')}", extras=extras)
    diff = (state.get("checkpoints") or {}).get("diff")
    if (handle.get("mode") == "until_cp3" and phase == "checkpoint-diff"
            and not (isinstance(diff, dict) and diff.get("result") == "approved")):
        return _resp("await", fp, progress=progress, reason="cp3", resume_command=resume,
                     extras=extras)
    prompt = _suffix_auto(f'{slash("fad-next-ticket")} --ticket {key} --resume --unattended "{handle_path}"', handle)
    return _resp("launch", fp, prompt=prompt, effort="medium", progress=progress,
                 add_dirs=_repo_dirs(state), watch_paths=_watch(state, root),
                 resume_command=resume, extras=extras)


def sprint_step(sprint_state: dict, handle: dict, handle_path: Path, root: Path) -> dict:
    fp = sprint_fingerprint(sprint_state)
    phase = sprint_state.get("current_phase") or ""
    levels = sprint_state.get("levels") or {}
    progress = {"label": f"{handle.get('ref')} · {phase}",
                "done": sum(1 for lv in levels.values() if (lv or {}).get("status") == "completed"),
                "total": len(levels)}
    resume = f"{slash('fad-sprint')} --resume"
    extras = {"title": f"FAD · sprint {handle.get('ref')}"}
    if phase == "sprint_completed":
        return _resp("done", fp, progress=progress, extras=extras)
    if phase in ("paused_parent_context", "paused_session_guard"):
        pass
    elif phase.startswith("paused_"):
        return _resp("await", fp, progress=progress, reason=phase, resume_command=resume,
                     extras=extras)
    elif sprint_state.get("pending_decision"):
        pd = sprint_state["pending_decision"]
        q = pd.get("question") if isinstance(pd, dict) else pd
        return _resp("await", fp, progress=progress, reason="decision: " + str(q),
                     resume_command=resume, extras=extras)
    sprint_dir = Path(root) / ".fad" / "sprints" / str(handle.get("ref"))
    watch = [str(sprint_dir / "sprint-state.json"), str(sprint_dir / "sprint.log")]
    for key in (_current_level(levels) or {}).get("tickets") or []:
        watch.append(str(Path(root) / ".fad" / "runs" / str(key) / "state.json"))
    return _resp("launch", fp, prompt=f'{slash("fad-sprint")} --resume --auto --unattended "{handle_path}"',
                 effort="medium", progress=progress, watch_paths=watch,
                 resume_command=resume, extras=extras)


def _current_level(levels: dict) -> dict | None:
    """The level in progress, else the first one (ascending) not completed."""
    def order(k):
        return (0, int(k)) if str(k).lstrip("-").isdigit() else (1, str(k))
    items = [(k, lv or {}) for k, lv in sorted(levels.items(), key=lambda kv: order(kv[0]))]
    for _, lv in items:
        if lv.get("status") == "in_progress":
            return lv
    return next((lv for _, lv in items if lv.get("status") != "completed"), None)


def _closure_incomplete(root: Path, key: str) -> list[str]:
    """closure_incomplete of a ticket's state.json; missing or unreadable file yields []."""
    try:
        st = json.loads((Path(root) / ".fad" / "runs" / str(key) / "state.json").read_text(encoding="utf-8"))
        return [str(p) for p in (st.get("closure_incomplete") or [])]
    except (OSError, ValueError, AttributeError):
        return []


def count_step(queue: dict, current_state: dict | None, handle: dict, handle_path: Path,
               root: Path) -> dict:
    fp = count_fingerprint(queue, current_state)
    remaining = queue.get("remaining") or 0
    done = list(queue.get("done") or [])
    total = handle.get("count_total") or (len(done) + remaining)
    progress = {"label": f"count · {len(done)}/{total}", "done": len(done), "total": total}
    closed = False
    title = f"FAD · queue {len(done)}/{total}"
    if queue.get("current") or (current_state or {}).get("ticket_key"):
        title += f" · {queue.get('current') or current_state.get('ticket_key')}"
    extras = _step_extras(current_state, handle, title)
    if current_state is not None:
        sub = ticket_step(current_state, handle, handle_path, root)
        key = current_state.get("ticket_key") or queue.get("current")
        if sub["action"] == "failed":
            return _resp("failed", fp, progress=progress, reason=f"{key}: {sub['reason']}",
                         extras=extras)
        if sub["action"] == "await":
            return dict(sub, fingerprint=fp, progress=progress, **extras)
        closed = _last_run_status(current_state) == "completed"
        sub_label = (sub.get("progress") or {}).get("label")
        if sub_label:
            progress["label"] += f" · {sub_label}"
    if remaining == 0 and (current_state is None or closed):
        keys = done + ([queue["current"]] if current_state is not None and queue.get("current")
                       and queue["current"] not in done else [])
        summary = "closed: " + ", ".join(keys)
        for k in keys:
            phases = _closure_incomplete(root, k)
            if phases:
                summary += f" · incomplete closure: {k} ({', '.join(phases)})"
        return _resp("done", fp, progress=progress, summary=summary, extras=extras)
    prompt = _suffix_auto(f'{slash("fad-next-ticket")} --count {remaining} --resume --unattended "{handle_path}"',
                          handle)
    return _resp("launch", fp, prompt=prompt, effort="medium", progress=progress,
                 add_dirs=_repo_dirs(current_state) if current_state else [],
                 watch_paths=_watch(current_state, root) if current_state else [],
                 resume_command=f"{slash('fad-next-ticket')} --count {remaining} --resume", extras=extras)


# ------------------------------------------------------------------ launch

def driver_argv(prereqs: dict, root: Path, handle_path: Path, profile: Path, jira_mcp: str) -> list[str]:
    script = _PLUGIN_ROOT / "scripts" / "fad_tramo.py"
    cmd = (f'python "{script}" unattended-step --project-root "{Path(root)}" '
           f'--handle "{Path(handle_path)}"')
    return [prereqs.get("pwsh") or "pwsh", "-NoProfile", "-File", str(prereqs["driver"]),
            "-ProjectPath", str(Path(root)), "-StepCommand", cmd,
            "-StepWorkDir", str(handle_workdir(Path(handle_path))),
            "-ProfilePath", str(Path(profile)), "-AllowMcp", jira_mcp]


LAUNCH_WAIT_SECONDS = 5.0


class DriverLaunchError(RuntimeError):
    """The driver process exited inside the launch window (bad args, profile or MCP)."""


def launch_driver(argv: list[str], wait: float = LAUNCH_WAIT_SECONDS,
                  creationflags: int | None = None) -> int:
    """Start the driver detached and watch it for `wait` seconds. Still running at
    the end of the window = launched; already exited = DriverLaunchError.
    `creationflags` applies only on Windows; it defaults to CREATE_NEW_CONSOLE
    (tests pass CREATE_NO_WINDOW so pytest opens no console windows)."""
    if sys.platform == "win32":
        if creationflags is None:
            creationflags = subprocess.CREATE_NEW_CONSOLE
        proc = subprocess.Popen(argv, creationflags=creationflags)
    else:
        proc = subprocess.Popen(argv, start_new_session=True)
    try:
        code = proc.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        return proc.pid
    raise DriverLaunchError(f"the unattended driver exited right after launch (exit code {code})")
