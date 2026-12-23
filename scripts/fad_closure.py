"""Read-only check that a ticket's closure commit and PR really exist.

Stdlib only; nothing here raises or writes to a repository. Each check returns
``(problems, unverified)``: a problem is something confirmed missing or wrong,
unverified is something that could not be checked (git, the remote or ``gh``
did not answer).
"""
import json
import os
import subprocess
import tempfile

_NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _run(cmd: list[str], repo_path: str, env: dict[str, str],
         timeout: float) -> tuple[int, str] | None:
    # No pipes: on timeout only ``cmd`` is killed, and its helpers (git-remote-http,
    # ssh) would keep them open, so run() would block until the remote gave up.
    try:
        with tempfile.TemporaryFile() as out:
            proc = subprocess.run(cmd, cwd=repo_path, env={**os.environ, **env},
                                  stdout=out, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL, timeout=timeout)
            out.seek(0)
            stdout = out.read().decode("utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.returncode, stdout.strip()


def run_git(repo_path: str, *args: str, timeout: float = 30.0) -> tuple[int, str] | None:
    """Run git in ``repo_path``; (exit code, stdout), or None (no git, timeout)."""
    return _run(["git", *args], repo_path, _NO_PROMPT, timeout)


def run_gh(repo_path: str, *args: str, timeout: float = 30.0) -> tuple[int, str] | None:
    """Same as ``run_git``, for ``gh``."""
    return _run(["gh", *args], repo_path,
                {**_NO_PROMPT, "GH_PROMPT_DISABLED": "1"}, timeout)


def _finding(repo_id: str, code: str, detail: str) -> dict:
    return {"repo": repo_id, "code": code, "detail": detail}


def _problem(repo_id: str, code: str, detail: str) -> tuple[list[dict], list[dict]]:
    return [_finding(repo_id, code, detail)], []


def _unverified(repo_id: str, code: str, detail: str) -> tuple[list[dict], list[dict]]:
    return [], [_finding(repo_id, code, detail)]


def _resolves(path: str, ref: str) -> bool | None:
    """Whether ``ref`` names a commit; None if git did not answer."""
    res = run_git(path, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return None if res is None else res[0] == 0


def _branch_range(repo_id: str, path: str, branch: str | None, base: str | None):
    """Local checks shared by commit and PR.

    Returns ``(findings, None)`` when there is nothing left to check, or
    ``(None, "<base>..<branch>")`` when the branch has commits of its own.
    """
    no_git = _unverified(repo_id, "git_unavailable", f"git did not answer in {path}")
    res = run_git(path, "rev-parse", "--git-dir")
    if res is None or res[0] != 0:
        return no_git, None

    head = f"refs/heads/{branch}"
    found = _resolves(path, head) if branch else False
    if found is None:
        return no_git, None
    if not found:
        return _problem(repo_id, "branch_missing",
                        f"local branch {branch!r} does not exist"), None

    base_ref = None
    if base and not base.startswith("-"):
        for candidate in (base, f"origin/{base}"):
            if _resolves(path, candidate):
                base_ref = candidate
                break
    if base_ref is None:
        return _unverified(repo_id, "base_unresolved",
                           f"base {base!r} resolves neither locally nor in origin"), None

    commits = f"{base_ref}..{head}"
    res = run_git(path, "rev-list", "--count", commits)
    if res is None or res[0] != 0:
        return no_git, None
    if res[1] == "0":
        return ([], []), None
    return None, commits


def check_commit(repo_id: str, path: str, key: str, branch: str | None,
                 base: str | None, pushed: bool) -> tuple[list[dict], list[dict]]:
    """Check the closure commit of ``key`` in ``branch``, and on origin if pushed."""
    findings, commits = _branch_range(repo_id, path, branch, base)
    if findings is not None:
        return findings

    res = run_git(path, "log", "-1", "--no-show-signature", "--format=%H", "-E",
                  "--grep", f"^FAD-Ticket-Closure: {key}$", commits)
    if res is None or res[0] != 0:
        return _unverified(repo_id, "git_unavailable", f"git log failed in {path}")
    closure_sha = res[1]
    if not closure_sha:
        return _problem(repo_id, "closure_commit_missing",
                        f"no commit in {commits} has the trailer FAD-Ticket-Closure: {key}")
    if not pushed:
        return [], []

    ref = f"refs/heads/{branch}"
    res = run_git(path, "ls-remote", "--heads", "origin", ref)
    if res is None or res[0] != 0:
        return _unverified(repo_id, "remote_unavailable", "git ls-remote origin failed")
    if not res[1]:
        return _problem(repo_id, "branch_not_on_remote",
                        f"branch {branch} is not on origin")
    remote_sha = res[1].split()[0]

    res = run_git(path, "merge-base", "--is-ancestor", closure_sha, remote_sha)
    if res is not None and res[0] == 0:
        return [], []
    if res is not None and res[0] == 1:
        return _problem(repo_id, "closure_commit_not_on_remote",
                        f"closure commit {closure_sha} is not in origin/{branch}")
    return _unverified(repo_id, "remote_sha_unknown",
                       f"cannot compare with remote commit {remote_sha}")


def check_pr(repo_id: str, path: str, branch: str | None, base: str | None,
             url: str | None) -> tuple[list[dict], list[dict]]:
    """Check that ``branch`` has a PR into ``base`` and that ``url`` is that PR."""
    findings, _ = _branch_range(repo_id, path, branch, base)
    if findings is not None:
        return findings

    no_gh = _unverified(repo_id, "gh_unavailable", "gh pr list gave no usable answer")
    res = run_gh(path, "pr", "list", "--head", branch, "--state", "all",
                 "--json", "url,baseRefName")
    if res is None or res[0] != 0:
        return no_gh
    try:
        prs = json.loads(res[1])
    except ValueError:
        return no_gh
    if not isinstance(prs, list) or not all(isinstance(pr, dict) for pr in prs):
        return no_gh

    if not prs:
        return _problem(repo_id, "pr_missing", f"no PR has head {branch}")
    on_base = [pr for pr in prs if pr.get("baseRefName") == base]
    if not on_base:
        return _problem(repo_id, "pr_base_mismatch",
                        f"no PR of {branch} targets {base}")

    def normal(value):
        return str(value or "").rstrip("/").lower()

    if not url or normal(url) not in {normal(pr.get("url")) for pr in on_base}:
        return _problem(repo_id, "pr_url_mismatch",
                        f"recorded PR URL {url!r} is not a PR of {branch} into {base}")
    return [], []
