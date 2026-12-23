#!/usr/bin/env python3
"""worktree_prep.py — deterministic git-worktree lifecycle for parallel sprint tickets.

Zero third-party deps (stdlib only). Mirrors graph_query.py conventions: every
sub-command prints a single JSON object to stdout. Exit 0 on success (including
benign no-ops), exit 2 on usage error, exit 1 with {"error": ...} on internal
failure so the orchestrator can route to its failure path instead of crashing.

Sub-commands:
  create  <repo_path> <worktree_path> <branch> <base>
  prepare <worktree_path> <repo_type> [--main-checkout PATH]
  remove  <repo_path> <worktree_path> [--force]
  unlink-modules <worktree_path>
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def emit(obj, code=0):
    print(json.dumps(obj))
    sys.exit(code)


def run_git(cwd, *args):
    p = subprocess.run(["git", *args], cwd=str(cwd),
                       capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def current_branch(path: Path):
    code, out, _ = run_git(path, "rev-parse", "--abbrev-ref", "HEAD")
    return out if code == 0 else None


def branch_exists(repo: Path, branch: str) -> bool:
    code, out, _ = run_git(repo, "branch", "--list", branch)
    return bool(out.strip())


def cmd_create(repo, worktree, branch, base):
    repo, worktree = Path(repo), Path(worktree)
    if worktree.exists() and (worktree / ".git").exists():
        if current_branch(worktree) == branch:
            emit({"action": "exists", "worktree": str(worktree), "branch": branch})
        emit({"error": f"worktree {worktree} exists on a different branch"}, 1)
    worktree.parent.mkdir(parents=True, exist_ok=True)
    if branch_exists(repo, branch):
        code, _, err = run_git(repo, "worktree", "add", str(worktree), branch)
    else:
        code, _, err = run_git(repo, "worktree", "add", str(worktree),
                               "-b", branch, base)
    if code != 0:
        emit({"error": f"git worktree add failed: {err}"}, 1)
    emit({"action": "created", "worktree": str(worktree), "branch": branch})


def _link_dir(src: Path, dst: Path) -> str:
    """Link dst -> src. symlink, then Windows junction, then signal install."""
    try:
        os.symlink(src, dst, target_is_directory=True)
        return "linked"
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        p = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)],
                           capture_output=True, text=True)
        if p.returncode == 0:
            return "linked"
    return "needs_install"


def cmd_prepare(worktree, repo_type, main_checkout):
    worktree = Path(worktree)
    rt = (repo_type or "").lower()
    node_like = rt.startswith("node") or rt in ("angular", "react", "nextjs",
                                                "vue", "flutter-web")
    if not node_like:
        emit({"action": "skipped", "repo_type": repo_type,
              "reason": "no gitignored build deps required"})
    target = worktree / "node_modules"
    if target.exists():
        emit({"action": "prepared", "repo_type": repo_type,
              "node_modules": "exists"})
    src = Path(main_checkout) / "node_modules" if main_checkout else None
    if src and src.exists():
        status = _link_dir(src, target)
        if status == "linked":
            emit({"action": "prepared", "repo_type": repo_type,
                  "node_modules": "linked"})
    p = subprocess.run(["npm", "ci"], cwd=str(worktree),
                       capture_output=True, text=True, shell=(os.name == "nt"))
    if p.returncode != 0:
        emit({"error": f"npm ci failed: {p.stderr[-400:]}"}, 1)
    emit({"action": "prepared", "repo_type": repo_type,
          "node_modules": "installed"})


def _unlink_dir(path: Path):
    """Remove a directory symlink or junction, never its target."""
    if os.name == "nt":
        os.rmdir(path)
    else:
        os.unlink(path)


def _is_link(path: Path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def cmd_unlink_modules(worktree):
    """Before an install: it would empty the main checkout through the link."""
    modules = Path(worktree) / "node_modules"
    if not _is_link(modules):
        emit({"action": "not_linked", "node_modules": str(modules)})
    try:
        _unlink_dir(modules)
    except OSError as e:
        emit({"error": f"cannot remove link {modules}: {e}"}, 1)
    emit({"action": "unlinked", "node_modules": str(modules)})


def cmd_remove(repo, worktree, force):
    repo, worktree = Path(repo), Path(worktree)
    # git worktree remove walks through a junction and empties its target.
    modules = worktree / "node_modules"
    if _is_link(modules):
        try:
            _unlink_dir(modules)
        except OSError as e:
            emit({"error": f"cannot remove link {modules}, worktree kept: {e}"}, 1)
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(worktree))
    code, _, err = run_git(repo, *args)
    if code != 0:
        if "is not a working tree" in err or not worktree.exists():
            emit({"action": "absent", "worktree": str(worktree)})
        emit({"error": f"git worktree remove failed: {err}"}, 1)
    emit({"action": "removed", "worktree": str(worktree)})


def main(argv=None):
    parser = argparse.ArgumentParser(prog="worktree_prep.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create")
    c.add_argument("repo_path")
    c.add_argument("worktree_path")
    c.add_argument("branch")
    c.add_argument("base")

    p = sub.add_parser("prepare")
    p.add_argument("worktree_path")
    p.add_argument("repo_type")
    p.add_argument("--main-checkout", default=None)

    r = sub.add_parser("remove")
    r.add_argument("repo_path")
    r.add_argument("worktree_path")
    r.add_argument("--force", action="store_true")

    u = sub.add_parser("unlink-modules")
    u.add_argument("worktree_path")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            cmd_create(args.repo_path, args.worktree_path, args.branch, args.base)
        elif args.cmd == "prepare":
            cmd_prepare(args.worktree_path, args.repo_type, args.main_checkout)
        elif args.cmd == "remove":
            cmd_remove(args.repo_path, args.worktree_path, args.force)
        elif args.cmd == "unlink-modules":
            cmd_unlink_modules(args.worktree_path)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 — degrade, never crash the caller
        emit({"error": str(e)}, 1)


if __name__ == "__main__":
    main()
