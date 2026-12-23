import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fad_git  # noqa: E402

_ID = ["-c", "user.name=fad", "-c", "user.email=fad@example.invalid"]


def _run(path, *args):
    subprocess.run(["git", "-C", str(path), *_ID, *args], check=True,
                   capture_output=True, text=True)


def _commit(path, name):
    (Path(path) / name).write_text(name, encoding="utf-8")
    _run(path, "add", name)
    _run(path, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    r = tmp_path / "r"
    r.mkdir()
    _run(r, "init", "-q", "-b", "main")
    return r


def test_head_sha_empty_repo_is_none(repo):
    assert fad_git.head_sha(repo) is None
    assert fad_git.commits_since(repo, "0" * 40) is None


def test_head_sha_returns_full_sha(repo):
    _commit(repo, "a.txt")
    sha = fad_git.head_sha(repo)
    assert len(sha) == 40
    assert sha == fad_git.ref_sha(repo, "main")


def test_commits_since_counts_new_commits(repo):
    _commit(repo, "a.txt")
    base = fad_git.head_sha(repo)
    assert fad_git.commits_since(repo, base) == 0
    _commit(repo, "b.txt")
    _commit(repo, "c.txt")
    assert fad_git.commits_since(repo, base) == 2


def test_commits_since_detached_head(repo):
    _commit(repo, "a.txt")
    _commit(repo, "b.txt")
    _run(repo, "checkout", "-q", "--detach", "HEAD~1")
    sha = fad_git.head_sha(repo)
    assert isinstance(sha, str) and len(sha) == 40
    assert fad_git.commits_since(repo, sha) == 0


def test_ref_sha_missing_ref_is_none(repo):
    _commit(repo, "a.txt")
    assert fad_git.ref_sha(repo, "no-such-branch") is None
    assert fad_git.ref_sha(repo, "") is None
    assert fad_git.ref_sha(repo, "--all") is None


def test_commits_since_unknown_sha_is_none(repo):
    _commit(repo, "a.txt")
    assert fad_git.commits_since(repo, "deadbeef" * 5) is None
    assert fad_git.commits_since(repo, "") is None
    assert fad_git.commits_since(repo, "--all") is None


def test_not_a_repo_is_none(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    if fad_git.git(d, "rev-parse", "--git-dir") is not None:
        pytest.skip("tmp_path is inside a git repo")
    assert fad_git.head_sha(d) is None
    assert fad_git.commits_since(d, "a" * 40) is None


def test_missing_path_is_none(tmp_path):
    assert fad_git.head_sha(tmp_path / "nope") is None


def test_git_absent_is_none(monkeypatch, tmp_path):
    def raiser(*a, **k):
        raise FileNotFoundError("git")
    monkeypatch.setattr(fad_git.subprocess, "run", raiser)
    assert fad_git.git(tmp_path, "rev-parse", "HEAD") is None


def test_git_timeout_is_none(monkeypatch, tmp_path):
    def raiser(*a, **k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)
    monkeypatch.setattr(fad_git.subprocess, "run", raiser)
    assert fad_git.git(tmp_path, "rev-parse", "HEAD") is None


def test_git_is_read_only_args(monkeypatch, tmp_path):
    seen = {}
    stdout = {"v": "abc\n"}

    def fake(cmd, **k):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout["v"], stderr="")

    monkeypatch.setattr(fad_git.subprocess, "run", fake)
    assert fad_git.head_sha(tmp_path) == "abc"
    assert seen["cmd"] == ["git", "-C", str(tmp_path), "rev-parse", "HEAD"]
    fad_git.ref_sha(tmp_path, "main")
    assert seen["cmd"][-3:] == ["rev-parse", "--verify", "main^{commit}"]
    stdout["v"] = "3\n"
    assert fad_git.commits_since(tmp_path, "abc") == 3
    assert seen["cmd"][-3:] == ["rev-list", "--count", "abc..HEAD"]


def test_git_decodes_output_as_utf8_with_replace(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, stdout="abc\n", stderr="")
    monkeypatch.setattr(fad_git.subprocess, "run", fake_run)
    assert fad_git.git(".", "status") == "abc"
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"
    assert "text" not in seen
