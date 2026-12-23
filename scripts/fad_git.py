"""Read-only git helpers for the FAD engine.

Stdlib only. Every failure (git missing, timeout, non-zero exit, empty
output) maps to ``None``; nothing here raises or writes to a repository.
"""
import subprocess
from pathlib import Path


def git(repo_path: str | Path, *args: str, timeout: float = 15.0) -> str | None:
    """Run ``git -C <repo_path> <args>`` and return stripped stdout, or None."""
    cmd = ["git", "-C", str(repo_path), *args]
    try:
        proc = subprocess.run(cmd, capture_output=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip()
    return out or None


def head_sha(repo_path: str | Path) -> str | None:
    """Full SHA of HEAD, or None (empty repo, not a repo, git absent)."""
    return git(repo_path, "rev-parse", "HEAD")


def ref_sha(repo_path: str | Path, ref: str) -> str | None:
    """Full SHA of the commit ``ref`` resolves to, or None."""
    if not ref or ref.startswith("-"):
        return None
    return git(repo_path, "rev-parse", "--verify", f"{ref}^{{commit}}")


def commits_since(repo_path: str | Path, sha: str) -> int | None:
    """Number of commits in ``sha..HEAD``, or None if it cannot be computed."""
    if not sha or sha.startswith("-"):
        return None
    out = git(repo_path, "rev-list", "--count", f"{sha}..HEAD")
    if out is None:
        return None
    try:
        return int(out)
    except ValueError:
        return None
