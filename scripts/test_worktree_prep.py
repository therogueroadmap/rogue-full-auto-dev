import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import worktree_prep

SCRIPT = Path(__file__).parent / "worktree_prep.py"


def run_cli(args):
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True)


def init_repo(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True,
                   capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "README.md").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True,
                   capture_output=True)
    subprocess.run(["git", "branch", "sprint/s1"], cwd=path, check=True)
    return path


def test_create_then_idempotent_then_remove(tmp_path):
    repo = init_repo(tmp_path / "repo")
    wt = tmp_path / "wt" / "PROJ-1"

    r = run_cli(["create", str(repo), str(wt), "feat/PROJ-1", "sprint/s1"])
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["action"] == "created"
    assert (wt / "README.md").exists()
    assert (wt / ".git").exists()

    r2 = run_cli(["create", str(repo), str(wt), "feat/PROJ-1", "sprint/s1"])
    assert json.loads(r2.stdout)["action"] == "exists"

    r3 = run_cli(["remove", str(repo), str(wt), "--force"])
    assert json.loads(r3.stdout)["action"] == "removed"
    assert not wt.exists()

    r4 = run_cli(["remove", str(repo), str(wt), "--force"])
    assert json.loads(r4.stdout)["action"] == "absent"


def test_prepare_node_links_node_modules(tmp_path):
    repo = init_repo(tmp_path / "repo")
    main = repo
    (main / "node_modules").mkdir()
    (main / "node_modules" / "marker.txt").write_text("dep", encoding="utf-8")
    wt = tmp_path / "wt" / "PROJ-2"
    run_cli(["create", str(repo), str(wt), "feat/PROJ-2", "sprint/s1"])

    r = run_cli(["prepare", str(wt), "angular", "--main-checkout", str(main)])
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["node_modules"] in ("linked", "installed")
    assert (wt / "node_modules" / "marker.txt").exists()


def test_prepare_maven_is_noop(tmp_path):
    repo = init_repo(tmp_path / "repo")
    wt = tmp_path / "wt" / "PROJ-3"
    run_cli(["create", str(repo), str(wt), "feat/PROJ-3", "sprint/s1"])
    r = run_cli(["prepare", str(wt), "spring-boot"])
    assert json.loads(r.stdout)["action"] == "skipped"


def test_usage_error_exit_2(tmp_path):
    r = run_cli(["create", "only-one-arg"])
    assert r.returncode == 2


def repo_with_worktree(tmp_path):
    repo = init_repo(tmp_path / "repo")
    dep = repo / "node_modules" / "dep"
    dep.mkdir(parents=True)
    (dep / "f").write_text("dep", encoding="utf-8")
    wt = tmp_path / "wt" / "PROJ-4"
    r = run_cli(["create", str(repo), str(wt), "feat/PROJ-4", "sprint/s1"])
    assert r.returncode == 0, r.stdout
    return repo, wt


def link_like_prepare(src: Path, dst: Path):
    # Junction on Windows: what prepare falls back to, and what git walks through.
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)],
                       check=True, capture_output=True)
    else:
        os.symlink(src, dst, target_is_directory=True)


def test_remove_keeps_main_node_modules_behind_link(tmp_path):
    repo, wt = repo_with_worktree(tmp_path)
    link_like_prepare(repo / "node_modules", wt / "node_modules")

    r = run_cli(["remove", str(repo), str(wt), "--force"])

    assert json.loads(r.stdout)["action"] == "removed", r.stdout
    assert (repo / "node_modules" / "dep" / "f").exists()
    assert not wt.exists()


def test_remove_deletes_real_node_modules_with_worktree(tmp_path):
    repo, wt = repo_with_worktree(tmp_path)
    (wt / "node_modules").mkdir()
    (wt / "node_modules" / "own").write_text("dep", encoding="utf-8")

    r = run_cli(["remove", str(repo), str(wt), "--force"])

    assert json.loads(r.stdout)["action"] == "removed", r.stdout
    assert not wt.exists()


def test_remove_reports_error_when_link_cannot_be_removed(
        tmp_path, monkeypatch, capsys):
    repo, wt = repo_with_worktree(tmp_path)
    link_like_prepare(repo / "node_modules", wt / "node_modules")

    def refuse(path):
        raise PermissionError("denied")

    monkeypatch.setattr(worktree_prep, "_unlink_dir", refuse)
    with pytest.raises(SystemExit) as exc:
        worktree_prep.main(["remove", str(repo), str(wt), "--force"])

    assert exc.value.code == 1
    assert "node_modules" in json.loads(capsys.readouterr().out)["error"]
    assert (wt / "README.md").exists()
    assert (repo / "node_modules" / "dep" / "f").exists()


def link_kinds():
    return ["symlink", "junction"] if os.name == "nt" else ["symlink"]


@pytest.mark.parametrize("kind", link_kinds())
def test_unlink_modules_removes_only_the_link(tmp_path, kind):
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / "node_modules" / "dep").mkdir(parents=True)
    (main / "node_modules" / "dep" / "f").write_text("dep", encoding="utf-8")
    wt.mkdir()
    if kind == "junction":
        link_like_prepare(main / "node_modules", wt / "node_modules")
    else:
        try:
            os.symlink(main / "node_modules", wt / "node_modules", target_is_directory=True)
        except OSError as e:
            pytest.skip(f"no permission to create symlinks: {e}")

    r = run_cli(["unlink-modules", str(wt)])

    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["action"] == "unlinked"
    assert not os.path.lexists(wt / "node_modules")
    assert (main / "node_modules" / "dep" / "f").exists()


def test_unlink_modules_leaves_real_or_missing_folder(tmp_path):
    r = run_cli(["unlink-modules", str(tmp_path)])
    assert (r.returncode, json.loads(r.stdout)["action"]) == (0, "not_linked")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "own").write_text("dep", encoding="utf-8")
    r = run_cli(["unlink-modules", str(tmp_path)])
    assert (r.returncode, json.loads(r.stdout)["action"]) == (0, "not_linked")
    assert (tmp_path / "node_modules" / "own").exists()


def test_unlink_modules_reports_error_when_link_stays(tmp_path, monkeypatch, capsys):
    (tmp_path / "main").mkdir()
    link_like_prepare(tmp_path / "main", tmp_path / "node_modules")

    def refuse(path):
        raise PermissionError("denied")

    monkeypatch.setattr(worktree_prep, "_unlink_dir", refuse)
    with pytest.raises(SystemExit) as exc:
        worktree_prep.main(["unlink-modules", str(tmp_path)])
    assert exc.value.code == 1
    assert "node_modules" in json.loads(capsys.readouterr().out)["error"]
