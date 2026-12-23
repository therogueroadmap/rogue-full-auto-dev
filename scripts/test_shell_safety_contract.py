"""Contract tests: text from Jira, a model or a command output never sits inside a shell command.

Inside double quotes Bash runs `$(...)` and backticks. The skills write that text to a
file and pass `"$(cat "<file>")"` (the result is not interpreted again), or use a fixed text.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / "skills").glob("*/SKILL.md")) + sorted((ROOT / "agents").glob("*.md"))
HOSTILE = """[PROJ-1] Fix $(touch marker) `touch marker` "quoted" 'single' $HOME \\ end"""

# An option with free text whose value holds a placeholder without going through a file.
INLINE_FREE_TEXT = re.compile(
    r"""--(?:question|reason|options-json|jira-status-before)\s+"""
    r"""(?:"(?!\$\(cat ")[^"]*<|'[^']*<|<)""")


def text(name):
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def lines():
    for f in FILES:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            yield f"{f.parent.name}/{f.name}:{n}", line


def test_no_ticket_summary_in_title():
    bad = [w for w, ln in lines()
           if '--title "' in ln and ("<ticket_summary>" in ln or "<summary>" in ln)]
    assert not bad, bad


def test_commands_to_copy_use_a_fixed_title():
    for name in ("fad-create-pr", "fad-commit", "fad-next-ticket"):
        assert 'gh pr create --title "[<KEY>]" --base' in text(name), name


def test_no_free_text_inline_in_engine_arguments():
    bad = [w for w, ln in lines() if INLINE_FREE_TEXT.search(ln)]
    assert not bad, bad


def test_no_commit_or_merge_message_inline():
    bad = [w for w, ln in lines() if re.search(r"git [^`\n]*\b(?:commit|merge)\b[^`\n]* -m\b", ln)]
    assert not bad, bad


def test_merge_and_task_messages_come_from_a_file():
    assert "git merge --no-ff <ticket_branch> -F " in text("fad-sprint")
    block = text("fad-subagent-driven-development").split("```text\nFAD driver block", 1)[1].split("```", 1)[0]
    assert "git commit -F" in block and "never `-m`" in block


def test_partition_payload_comes_from_a_file():
    line = next(ln for ln in text("fad-sprint").splitlines() if "plan_partition.py" in ln)
    assert '"$(cat "' in line and "partition-input.json" in line


def test_graph_targets_taken_from_a_ticket_come_from_a_file():
    for name in ("fad-sprint", "fad-writing-specs"):
        assert not re.search(r'reverse-deps "<repo\.path>" "<', text(name)), name


def test_verify_unlinks_modules_before_install():
    par = next(ln for ln in text("fad-verify").splitlines() if ln.startswith("**Pre-step install"))
    assert 'worktree_prep.py" unlink-modules "' in par and "do not run `install_cmd`" in par


def test_driver_block_unlinks_modules_before_install():
    skill = text("fad-subagent-driven-development")
    block = skill.split("```text\nFAD driver block", 1)[1].split("```", 1)[0]
    assert ('python "<absolute plugin path>/scripts/worktree_prep.py" unlink-modules "<repo_path>"') in block
    assert "${CLAUDE_PLUGIN_ROOT}" not in block   # may stay unresolved in a subagent prompt
    assert "`<absolute plugin path>` is `${CLAUDE_PLUGIN_ROOT}`" in skill


def test_changed_file_names_are_not_expanded():
    assert "git diff --name-only -z <base_branch>..HEAD | xargs -0 python " in text("fad-verify")
    assert "put each file name of `{paths}` and `{files}` in single quotes" in text("fad-verify")
    assert """reverse-deps "<repo.path>" '<file>'""" in text("fad-certify")


def git_bash():
    """Bash that shares this file system. On Windows a bare `bash` may be the WSL launcher."""
    if os.name != "nt":
        return shutil.which("bash")
    try:
        out = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    for parent in Path(out.strip()).parents:
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


def run_bash(script, cwd, env=None):
    bash = git_bash()
    if not bash:
        pytest.skip("Git Bash not found" if os.name == "nt" else "bash not found")
    return subprocess.run([bash, "-c", script], cwd=cwd, capture_output=True, timeout=60, env=env)


def test_title_from_file_reaches_gh_literally(tmp_path):
    stub, run, repo = tmp_path / "stub", tmp_path / "run folder", tmp_path / "repo"
    for d in (stub, run, repo):
        d.mkdir()
    gh = stub / "gh"
    gh.write_bytes(b'#!/usr/bin/env bash\nprintf "%s\\0" "$@" > args.bin\n')
    gh.chmod(0o755)
    (run / "pr-title-api.txt").write_text(HOSTILE + "\n", encoding="utf-8", newline="\n")

    command = next(ln.strip() for ln in text("fad-create-pr").splitlines()
                   if ln.strip().startswith('gh pr create --title "$(cat '))
    command = command.replace("<run_folder>", run.as_posix()).replace(
        "<state.effective_base[<repo_id>]>", "main").replace(
        "<state.branches[<repo_id>]>", "feat/PROJ-1").replace("<repo_id>", "api")
    assert "<" not in command, command
    # Never reach a real gh: stop unless the stub is the one on PATH.
    r = run_bash('export PATH="$(cd ../stub && pwd):$PATH"\n'
                 '[ "$(command -v gh)" = "$(cd ../stub && pwd)/gh" ] || exit 99\n' + command, repo)

    assert r.returncode == 0, r.stderr
    args = (repo / "args.bin").read_bytes().decode("utf-8").split("\0")
    assert args[args.index("--title") + 1] == HOSTILE
    assert not list(tmp_path.rglob("marker"))


def test_merge_message_from_file_is_literal(tmp_path):
    repo, run = tmp_path / "repo", tmp_path / ".fad" / "runs" / "PROJ-1"
    repo.mkdir()
    run.mkdir(parents=True)
    message = f"Merge {HOSTILE} into sprint/s1\n\nRefs: https://example.atlassian.net/browse/PROJ-1\n"
    (run / "merge-message.txt").write_text(message, encoding="utf-8", newline="\n")

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True).stdout

    git("init", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    git("commit", "--allow-empty", "-m", "init")
    git("checkout", "-b", "feat/PROJ-1")
    git("commit", "--allow-empty", "-m", "work")
    git("checkout", "main")

    command = re.search(r'`(git merge --no-ff <ticket_branch> -F [^`]*)`', text("fad-sprint")).group(1)
    command = command.replace("<ticket_branch>", "feat/PROJ-1").replace(
        "<project_root>", tmp_path.as_posix()).replace("<KEY>", "PROJ-1")
    assert "<" not in command, command
    r = run_bash(command, repo)

    assert r.returncode == 0, r.stderr
    assert git("log", "-1", "--format=%B").decode("utf-8").strip() == message.strip()
    assert not list(tmp_path.rglob("marker"))


def calls_without_encoding(line):
    """Text-mode open/read_text/write_text calls of a line that name no encoding."""
    bad = []
    for m in re.finditer(r"(?<!\w)(?:open|read_text|write_text)\(", line):
        depth, end = 1, m.end()
        while end < len(line) and depth:
            depth += {"(": 1, ")": -1}.get(line[end], 0)
            end += 1
        call = line[m.start():end]
        if "encoding=" not in call and not re.search(r"""["'][rwax]\+?b\+?["']""", call):
            bad.append(call)
    return bad


def test_python_snippets_name_the_encoding():  # the Windows default is not UTF-8
    assert calls_without_encoding("s = json.load(open(p))") == ["open(p)"]
    assert calls_without_encoding("json.dump(s, open(p,'w'), indent=2)") == ["open(p,'w')"]
    assert calls_without_encoding("open(f(p), encoding='utf-8'); open(p, 'rb')") == []
    bad = [(w, c) for w, ln in lines() for c in calls_without_encoding(ln)]
    assert not bad, bad


def test_times_snippet_keeps_non_ascii_state(tmp_path):
    # Without UTF-8 mode: cp1252 on Windows; on Linux the C locale, without coercion, is ASCII.
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "LC_ALL": "C",
           "PY": sys.executable, "RUN_FOLDER": tmp_path.as_posix(), "WALL": "90",
           "COMPLETED_AT": "2026-01-01T00:01:30Z"}
    env.pop("PYTHONIOENCODING", None)
    default = subprocess.run([sys.executable, "-c", "import locale; print(locale.getpreferredencoding(False))"],
                             env=env, capture_output=True, text=True, check=True).stdout.strip()
    if default.lower().replace("-", "") == "utf8":
        pytest.skip("the default encoding of this system is UTF-8: the defect cannot show")
    step = text("fad-commit").split("### Step 5.5", 1)[1].split("\n### ", 1)[0]
    snippet = next(b for b in re.findall(r"```bash\n(.*?)```", step, re.S) if "json.dump" in b)
    file = tmp_path / "state.json"
    before = {"jira_status": "En Revisión", "note": "→ 日本語", "wait_seconds": 30}
    file.write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")

    r = run_bash('python() { "$PY" "$@"; }\n' + textwrap.dedent(snippet), tmp_path, env)

    assert r.returncode == 0, r.stderr
    assert json.loads(file.read_text(encoding="utf-8")) == {
        **before, "completed_at": env["COMPLETED_AT"], "wall_seconds": 90, "active_seconds": 60}


NAME_RULE = "`^[A-Za-z0-9_./-]+$`"


def test_plan_verifier_queries_only_plain_names():
    sec = text("fad-writing-plans").split("## Dependency Verification", 1)[1].split("\n## ", 1)[0]
    rule = next(ln for ln in sec.splitlines() if ln.startswith("- **Names in commands:**"))
    assert NAME_RULE in rule and "open the code" in rule
    append = next(ln for ln in sec.splitlines() if "append to the verifier prompt" in ln)
    assert NAME_RULE in append


@pytest.mark.parametrize("name", ["fad-create-pr", "fad-commit", "fad-next-ticket", "fad-tramo",
                                  "fad-sprint", "fad-writing-specs", "fad-subagent-driven-development"])
def test_old_text_file_is_never_reused(name):  # Write refuses to overwrite a file it has not read
    assert "read it first and then overwrite it; never run the command with an old file" in text(name)
