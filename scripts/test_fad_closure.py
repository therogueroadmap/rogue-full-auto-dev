import os
import socket
import subprocess
import threading
import time

import pytest

import fad_closure

IDENTITY = ("-c", "user.name=fad", "-c", "user.email=fad@example.invalid")
URL = "https://github.com/o/api/pull/7"


@pytest.fixture(autouse=True)
def isolated_git_config(monkeypatch):
    """Keep the developer's git config (signing, default branch) out of the tests."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *IDENTITY, *args],
                   check=True, capture_output=True)


def commit(path, name):
    with open(os.path.join(path, name), "w", encoding="utf-8") as handle:
        handle.write(name)
    git(path, "add", name)
    git(path, "commit", "-q", "-m", f"add {name}")


def closure(path, key="K-1"):
    git(path, "commit", "-q", "--allow-empty", "-m", "close ticket",
        "-m", f"FAD-Ticket-Closure: {key}")


def push(path):
    git(path, "push", "-q", "origin", "fix/K-1")


def codes(items):
    return [item["code"] for item in items]


def check(path, pushed):
    return fad_closure.check_commit("api", path, "K-1", "fix/K-1", "develop", pushed)


@pytest.fixture
def repos(tmp_path):
    """A clone with `develop` pushed and `fix/K-1` checked out, one commit ahead."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(work, "checkout", "-q", "-b", "develop")
    commit(work, "base.txt")
    git(work, "push", "-q", "origin", "develop")
    git(work, "checkout", "-q", "-b", "fix/K-1")
    commit(work, "task.txt")
    return str(work)


def test_missing_closure_commit(repos):
    p, u = check(repos, pushed=False)
    assert codes(p) == ["closure_commit_missing"] and u == []
    assert p[0]["repo"] == "api" and p[0]["detail"]


def test_trailer_of_another_key_does_not_count(repos):
    closure(repos, "K-10")
    assert codes(check(repos, pushed=False)[0]) == ["closure_commit_missing"]


def test_local_only_when_not_pushed(repos):
    closure(repos)
    assert check(repos, pushed=False) == ([], [])


def test_branch_not_on_remote(repos):
    closure(repos)
    assert codes(check(repos, pushed=True)[0]) == ["branch_not_on_remote"]


def test_pushed_without_closure_commit(repos):
    push(repos)
    closure(repos)
    assert codes(check(repos, pushed=True)[0]) == ["closure_commit_not_on_remote"]


def test_pushed_ok(repos):
    closure(repos)
    push(repos)
    assert check(repos, pushed=True) == ([], [])


def test_remote_ahead_is_ok(repos):
    closure(repos)
    commit(repos, "later.txt")
    push(repos)
    assert check(repos, pushed=True) == ([], [])


def test_remote_sha_unknown_locally_is_unverified(repos, tmp_path):
    closure(repos)
    push(repos)
    other = str(tmp_path / "other")
    git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), other)
    git(other, "checkout", "-q", "fix/K-1")
    commit(other, "elsewhere.txt")
    push(other)
    p, u = check(repos, pushed=True)
    assert p == [] and codes(u) == ["remote_sha_unknown"]


def test_repo_without_changes_is_skipped(repos):
    git(repos, "branch", "fix/K-2", "develop")
    assert fad_closure.check_commit("api", repos, "K-2", "fix/K-2", "develop", True) == ([], [])


def test_missing_branch(repos):
    assert codes(fad_closure.check_commit("api", repos, "K-1", None, "develop", False)[0]) == ["branch_missing"]
    assert codes(fad_closure.check_commit("api", repos, "K-1", "nope", "develop", False)[0]) == ["branch_missing"]


def test_tag_with_the_branch_name_does_not_count(repos):
    git(repos, "tag", "nope")
    assert codes(fad_closure.check_commit("api", repos, "K-1", "nope", "develop", False)[0]) == ["branch_missing"]


@pytest.mark.parametrize("base", ["nope", None])
def test_unresolved_base_is_unverified(repos, base):
    p, u = fad_closure.check_commit("api", repos, "K-1", "fix/K-1", base, False)
    assert p == [] and codes(u) == ["base_unresolved"]


@pytest.mark.parametrize("branch", ["fix/K-1", None])
def test_not_a_repo_is_unverified(tmp_path, branch):
    for path in (tmp_path, tmp_path / "gone"):
        p, u = fad_closure.check_commit("api", str(path), "K-1", branch, "develop", True)
        assert p == [] and codes(u) == ["git_unavailable"]


def test_remote_down_is_unverified(repos):
    closure(repos)
    git(repos, "remote", "set-url", "origin", "file:///no/such/remote")
    p, u = check(repos, pushed=True)
    assert p == [] and codes(u) == ["remote_unavailable"]


def test_base_falls_back_to_origin(repos):  # fix/K-1 is checked out, so develop can go
    closure(repos)
    git(repos, "branch", "-D", "develop")
    assert check(repos, pushed=False) == ([], [])


def test_checks_branch_by_name_not_head(repos):
    closure(repos)
    push(repos)
    git(repos, "checkout", "-q", "develop")
    assert check(repos, pushed=True) == ([], [])


def test_run_git_never_prompts(repos, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(fad_closure.subprocess, "run", fake)
    assert fad_closure.run_git(repos, "status") is None
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["GCM_INTERACTIVE"] == "never"
    assert seen["stdin"] == subprocess.DEVNULL and seen["timeout"] == 30.0


@pytest.fixture
def silent_remote():
    """URL of a local HTTP remote that accepts and never answers (for up to 30 s)."""
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(0.1)
    stop, accepted = threading.Event(), []

    def serve():
        deadline = time.monotonic() + 30
        while not stop.is_set() and time.monotonic() < deadline:
            try:
                accepted.append(server.accept()[0])
            except TimeoutError:
                pass
        for conn in accepted:
            conn.close()
        server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.getsockname()[1]}/x.git"
    finally:
        stop.set()  # closing the connections also ends the orphaned git helper
        thread.join()


def test_run_git_timeout_bounds_a_stalled_remote(tmp_path, monkeypatch, silent_remote):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    start = time.monotonic()
    res = fad_closure.run_git(str(tmp_path), "-c", "http.proxy=", "ls-remote",
                              "--heads", silent_remote, timeout=2)
    elapsed = time.monotonic() - start
    assert res is None
    assert elapsed < 10, f"run_git took {elapsed:.1f} s with timeout=2"


def test_run_gh_never_prompts(repos, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw, cmd=cmd)
        raise FileNotFoundError("gh")

    monkeypatch.setattr(fad_closure.subprocess, "run", fake)
    assert fad_closure.run_gh(repos, "pr", "list") is None
    assert seen["cmd"] == ["gh", "pr", "list"] and seen["cwd"] == repos
    assert seen["env"]["GH_PROMPT_DISABLED"] == "1" and seen["env"]["GIT_TERMINAL_PROMPT"] == "0"


@pytest.mark.parametrize("answer,url,problems,unverified", [
    ((0, '[{"url": "%s", "baseRefName": "develop"}]' % URL), URL, [], []),
    ((0, '[{"url": "%s", "baseRefName": "develop"}]' % URL), URL + "/", [], []),
    ((0, '[{"url": "%s", "baseRefName": "develop"}]' % URL), URL.upper(), [], []),
    ((0, "[]"), URL, ["pr_missing"], []),
    ((0, '[{"url": "%s", "baseRefName": "main"}]' % URL), URL, ["pr_base_mismatch"], []),
    ((0, '[{"url": "%s", "baseRefName": "develop"}]' % URL), None, ["pr_url_mismatch"], []),
    ((0, '[{"url": "%s", "baseRefName": "develop"}]' % URL), "https://github.com/o/api/pull/8", ["pr_url_mismatch"], []),
    ((1, ""), URL, [], ["gh_unavailable"]),
    ((0, "not json"), URL, [], ["gh_unavailable"]),
    ((0, '{"url": "x"}'), URL, [], ["gh_unavailable"]),
    ((0, "[1]"), URL, [], ["gh_unavailable"]),
    (None, URL, [], ["gh_unavailable"]),
])
def test_check_pr(repos, monkeypatch, answer, url, problems, unverified):
    monkeypatch.setattr(fad_closure, "run_gh", lambda *a, **k: answer)
    p, u = fad_closure.check_pr("api", repos, "fix/K-1", "develop", url)
    assert codes(p) == problems and codes(u) == unverified


def test_check_pr_shares_the_local_checks(repos, monkeypatch):
    monkeypatch.setattr(fad_closure, "run_gh", lambda *a, **k: pytest.fail("gh not expected"))
    git(repos, "branch", "fix/K-2", "develop")
    assert fad_closure.check_pr("api", repos, "fix/K-2", "develop", URL) == ([], [])
    assert codes(fad_closure.check_pr("api", repos, None, "develop", URL)[0]) == ["branch_missing"]
