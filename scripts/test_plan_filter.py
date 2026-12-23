import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import plan_filter  # noqa: E402

SCRIPT = Path(__file__).parent / "plan_filter.py"
PREFIXES = ["api", "web", "web-admin"]

PLAN = """# Demo Plan

## Dependency Map

| Task | Depends On | Level |
|------|-----------|-------|
| Task 1: Api A | none | 0 |
| Task 2: Web B | none | 0 |
| Task 3: Api C | Task 1 | 1 |
| Task 4: Web D | Task 1, Task 2 | 2 |
| Task 5: Admin E | none | 0 |

**Parallel groups:**
- **Level 0 (parallel):** Task 1, Task 2, Task 5
- **Level 1:** Task 3
- **Level 2:** Task 4

## Global Constraints

Keep it simple.

### Task 1: Api A

**Depends on:** none
**Level:** 0
**Files:**
- Create: `api/src/A.java`

Edit `api/src/A.java`, call `/api/v1/users`, see api/src outside quotes.

### Task 2: Web B

**Depends on:** none
**Level:** 0
**Files:**
- Create: `web/src/b.ts`

Edit `web/src/b.ts`.

### Task 3: Api C

**Depends on:** Task 1
**Level:** 1
**Files:**
- Modify: `api/src/C.java:10-20`

Edit `api/src/C.java`.

### Task 4: Web D

**Depends on:** Task 1, Task 2
**Level:** 2
**Files:**
- Create: `web/src/d.ts`

Edit `web/src/d.ts`.

### Task 5: Admin E

**Depends on:** none
**Level:** 0
**Files:**
- Create: `web-admin/src/e.ts`

Edit `web-admin/src/e.ts`.
"""


def run(plan_text, prefix, tmp_path, newline=""):
    plan = tmp_path / "plan.md"
    plan.write_text(plan_text, encoding="utf-8", newline=newline)
    out = tmp_path / "out.md"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--plan", str(plan), "--repo-prefix", prefix,
         "--all-prefixes", ",".join(PREFIXES), "--out", str(out)],
        capture_output=True, text=True)
    return proc, out


def filtered(text, prefix):
    return plan_filter.filter_plan(plan_filter.parse_plan(text), prefix, PREFIXES)


def tasks_of(text, prefix):
    return [t.id for t in plan_filter.parse_plan(filtered(text, prefix)).tasks]


def test_keeps_only_repo_tasks(tmp_path):
    proc, _ = run(PLAN, "api", tmp_path)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["tasks"] == ["1", "3"]


def test_strips_prefix_only_in_backticked_paths():
    out = filtered(PLAN, "api")
    assert "`src/A.java`" in out
    assert "`api/src/A.java`" not in out
    assert "`/api/v1/users`" in out
    assert "see api/src outside quotes" in out
    assert "`src/C.java:10-20`" in out


def test_drops_cross_repo_deps_and_recomputes_levels(tmp_path):
    proc, out = run(PLAN, "web", tmp_path)
    data = json.loads(proc.stdout)
    assert data["tasks"] == ["2", "4"]
    assert data["levels"] == {"2": 0, "4": 1}
    text = out.read_text(encoding="utf-8")
    assert "### Task 4: Web D\n\n**Depends on:** Task 2\n**Level:** 1" in text
    assert "### Task 2: Web B\n\n**Depends on:** none\n**Level:** 0" in text


def test_dependency_map_regenerated():
    out = filtered(PLAN, "api")
    assert "| Task 3: Api C | Task 1 | 1 |" in out
    assert "| Task 1: Api A | none | 0 |" in out
    assert "Task 2:" not in out
    assert "- **Level 0:** Task 1" in out
    assert "- **Level 1:** Task 3" in out
    assert "Level 2" not in out
    assert "## Global Constraints" in out


def test_longest_prefix_wins():
    assert tasks_of(PLAN, "web") == ["2", "4"]
    assert "5" not in tasks_of(PLAN, "web")
    assert tasks_of(PLAN, "web-admin") == ["5"]


def test_headings_inside_fences_ignored():
    text = PLAN + "\n```markdown\n### Task 9: Fake\n\n**Files:**\n- Create: `zzz/x`\n```\n"
    plan = plan_filter.parse_plan(text)
    assert [t.id for t in plan.tasks] == ["1", "2", "3", "4", "5"]
    assert tasks_of(text, "web-admin") == ["5"]


def test_crlf_plan_filters_like_lf(tmp_path):
    (tmp_path / "lf").mkdir()
    (tmp_path / "crlf").mkdir()
    lf, _ = run(PLAN, "api", tmp_path / "lf")
    crlf_proc, out = run(PLAN.replace("\n", "\r\n"), "api", tmp_path / "crlf")
    a, b = json.loads(lf.stdout), json.loads(crlf_proc.stdout)
    assert (a["tasks"], a["levels"]) == (b["tasks"], b["levels"])
    raw = out.read_bytes()
    assert b"\r\n" in raw
    assert raw.replace(b"\r\n", b"").count(b"\n") == 0


def test_task_spanning_two_repos_exits_2(tmp_path):
    text = PLAN.replace("- Create: `web/src/d.ts`", "- Create: `web/src/d.ts`\n- Test: `api/src/D.java`")
    proc, _ = run(text, "web", tmp_path)
    assert proc.returncode == 2
    assert "task 4 spans repos: api, web" in json.loads(proc.stdout)["error"]


def test_task_without_prefixed_file_exits_2(tmp_path):
    text = PLAN.replace("`web/src/d.ts`", "`docs/d.md`")
    proc, _ = run(text, "web", tmp_path)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["error"] == "task 4 has no repo-prefixed file"


def test_cli_writes_out_and_prints_json(tmp_path):
    proc, out = run(PLAN, "api", tmp_path)
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert "tasks" in data and data["out"] == str(out)
    assert out.exists()


def test_cli_empty_repo_exits_0_without_out(tmp_path):
    proc, out = run(PLAN, "other", tmp_path)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["tasks"] == []
    assert not out.exists()


def _absolute(text, root, sep="/"):
    for p in ["web-admin", "api", "web"]:
        text = text.replace(f"`{p}/", f"`{root}{sep}{p}{sep}")
    return text


def test_absolute_prefix_with_spaces_and_case_insensitive_drive():
    root = "D:/My Projects/demo"
    text = _absolute(PLAN, root)
    prefixes = [f"{root}/{p}" for p in PREFIXES]
    # --repo-prefix spelled with backslashes and a lower-case drive: same repo
    out = plan_filter.filter_plan(plan_filter.parse_plan(text), r"d:\My Projects\demo\api", prefixes)
    assert [t.id for t in plan_filter.parse_plan(out).tasks] == ["1", "3"]
    assert "`src/A.java`" in out
    assert "`src/C.java:10-20`" in out
    assert "My Projects" not in out


def test_backslash_paths_in_plan_match_forward_slash_prefix(tmp_path):
    root = r"D:\work\demo"
    text = _absolute(PLAN, root, sep="\\")
    plan = tmp_path / "plan.md"
    plan.write_text(text, encoding="utf-8")
    out = tmp_path / "out.md"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--plan", str(plan), "--repo-prefix", "D:/work/demo/web",
         "--all-prefixes", ",".join(f"D:/work/demo/{p}" for p in PREFIXES), "--out", str(out)],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout
    assert json.loads(proc.stdout)["tasks"] == ["2", "4"]
    body = out.read_text(encoding="utf-8")
    assert "`src/b.ts`" in body
    assert "web-admin" not in body


def test_filter_is_deterministic(tmp_path):  # same plan, same bytes
    plan = tmp_path / "plan.md"
    plan.write_text(PLAN, encoding="utf-8", newline="")
    outs = []
    for n in ("a.md", "b.md"):
        out = tmp_path / n
        rc = plan_filter.main(["--plan", str(plan), "--repo-prefix", "api",
                               "--all-prefixes", ",".join(PREFIXES), "--out", str(out)])
        assert rc in (0, None)
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]
    for prefix in ("web", "web-admin"):
        a, b = tmp_path / f"{prefix}-1.md", tmp_path / f"{prefix}-2.md"
        for o in (a, b):
            plan_filter.main(["--plan", str(plan), "--repo-prefix", prefix,
                              "--all-prefixes", ",".join(PREFIXES), "--out", str(o)])
        assert a.read_bytes() == b.read_bytes()
