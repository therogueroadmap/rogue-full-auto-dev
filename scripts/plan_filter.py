#!/usr/bin/env python3
"""plan_filter.py — turn a multi-repo ticket plan into one repo's plan.

Deterministic, stdlib-only. Usage:
  python plan_filter.py --plan <plan.md> --repo-prefix <prefix> \
      --all-prefixes <p1,p2,...> --out <out.md>

Keeps the tasks whose files live under `<prefix>/`, strips that prefix from
backticked tokens, drops dependencies on tasks that were not kept, recomputes
levels (longest path) and regenerates the Dependency Map and Parallel groups.

On stdout, a single JSON object:
  {"tasks": ["1", "3"], "levels": {"1": 0, "3": 1}, "out": "<out.md>"}
With no matching task, "tasks" is [] and --out is not written.

Task headings follow rogue-workflow's task-brief rule: `#+ Task <ID>` where ID
is [A-Za-z0-9]+(.[A-Za-z0-9]+)* and contains a digit; headings inside ```
fences do not count. A repo owns a path when the path starts with `<p>/`; with
several matches the longest prefix wins. Paths and prefixes are compared after
turning backslashes into `/` and, for drive-letter paths (`D:/...`), case-folding.

Exit 0 on success, 2 on invalid input (unreadable plan, task without a
repo-prefixed file, task spanning two repos).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field

HEADING_RE = re.compile(r"^(#+)\s+(.*)$")
TASK_RE = re.compile(r"^(#+)\s+Task\s+([A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*)(.*)$")
FENCE_RE = re.compile(r"^ {0,3}```")
DEPMAP_RE = re.compile(r"^#+\s+Dependency Map\s*$")
PARALLEL_RE = re.compile(r"^\*\*Parallel groups:\*\*\s*$")
DEPENDS_RE = re.compile(r"^\*\*Depends on:\*\*")
LEVEL_RE = re.compile(r"^\*\*Level:\*\*")
FILES_RE = re.compile(r"^\*\*Files:\*\*")
FILE_LINE_RE = re.compile(r"^\s*-\s+(?:Create|Modify|Test):(.*)$")
TICKS_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
DEP_ID_RE = re.compile(r"Task\s+([A-Za-z0-9]+(?:\.[A-Za-z0-9]+)*)")
LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")


class PlanError(ValueError):
    pass


@dataclass
class PlanTask:
    id: str
    title: str
    body: str
    depends_on: list = field(default_factory=list)
    files: list = field(default_factory=list)
    start: int = 0  # index of the heading line
    end: int = 0    # one past the last line of the task


@dataclass
class Plan:
    lines: list
    eol: str
    tasks: list


def _scan(lines):
    """Yield (index, line, in_fence); in_fence covers the fence lines too."""
    infence = False
    for i, line in enumerate(lines):
        if FENCE_RE.match(line):
            infence = not infence
            yield i, line, True
        else:
            yield i, line, infence


def parse_plan(text: str) -> Plan:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    eol = "\r\n" if crlf > lf else "\n"
    lines = text.replace("\r\n", "\n").split("\n")

    # Headings outside fences: (index, depth, task match or None).
    heads = []
    for i, line, infence in _scan(lines):
        if infence:
            continue
        m = TASK_RE.match(line)
        if m and re.search(r"\d", m.group(2)):
            heads.append((i, len(m.group(1)), m))
        else:
            h = HEADING_RE.match(line)
            if h:
                heads.append((i, len(h.group(1)), None))

    tasks = []
    for n, (i, depth, m) in enumerate(heads):
        if m is None:
            continue
        # A task ends at the next heading of the same or shallower depth, so
        # a deeper "#### Task 7a" stays inside its parent's body.
        end = next((j for j, d, _ in heads[n + 1:] if d <= depth), len(lines))
        task = PlanTask(id=m.group(2), title=m.group(3).lstrip(":. \t").strip(),
                        body="\n".join(lines[i:end]), start=i, end=end)
        _fill(task, lines)
        tasks.append(task)
    ids = [t.id for t in tasks]
    for tid in ids:
        if ids.count(tid) > 1:
            raise PlanError(f"duplicate task id {tid}")
    return Plan(lines=lines, eol=eol, tasks=tasks)


def _fill(task, lines):
    in_files = False
    got_deps = False
    for _, line, infence in _scan(lines[task.start:task.end]):
        if infence:
            continue
        if not got_deps and DEPENDS_RE.match(line):
            got_deps = True
            task.depends_on = DEP_ID_RE.findall(line)
        if FILES_RE.match(line):
            in_files = True
            continue
        if in_files:
            m = FILE_LINE_RE.match(line)
            if m:
                for tok in TICKS_RE.findall(m.group(1)):
                    task.files.append(LINE_SUFFIX_RE.sub("", tok.strip()))
            elif not line.strip().startswith("-"):
                in_files = False


DRIVE_RE = re.compile(r"^[A-Za-z]:/")


def _norm(path):
    """Canonical form for prefix comparison: `/` separators, no trailing `/`,
    and case-folded when it is a drive-letter path (Windows is case-insensitive)."""
    p = path.strip().replace("\\", "/").rstrip("/")
    return p.lower() if DRIVE_RE.match(p + "/") else p


def _repo_of_path(path, prefixes):
    """`prefixes` must already be normalized with `_norm`."""
    n = _norm(path)
    best = None
    for p in prefixes:
        if n.startswith(p + "/") and (best is None or len(p) > len(best)):
            best = p
    return best


def task_repo(task: PlanTask, prefixes: list) -> str:
    repos = {r for r in (_repo_of_path(f, prefixes) for f in task.files) if r}
    if not repos:
        raise PlanError(f"task {task.id} has no repo-prefixed file")
    if len(repos) > 1:
        raise PlanError(f"task {task.id} spans repos: {', '.join(sorted(repos))}")
    return repos.pop()


def _levels(kept, deps):
    levels = {}
    visiting = set()

    def level(tid):
        if tid in levels:
            return levels[tid]
        if tid in visiting:
            raise PlanError(f"dependency cycle at task {tid}")
        visiting.add(tid)
        levels[tid] = max((level(d) + 1 for d in deps[tid]), default=0)
        visiting.discard(tid)
        return levels[tid]

    for t in kept:
        level(t.id)
    return levels


def select(plan: Plan, prefix: str, all_prefixes: list):
    """Return (kept tasks, deps by id, levels by id) for one repo."""
    prefixes = [_norm(p) for p in all_prefixes]
    prefix = _norm(prefix)
    if prefix not in prefixes:
        prefixes.append(prefix)
    repos = {t.id: task_repo(t, prefixes) for t in plan.tasks}
    kept = [t for t in plan.tasks if repos[t.id] == prefix]
    ids = {t.id for t in kept}
    deps = {t.id: [d for d in t.depends_on if d in ids and d != t.id] for t in kept}
    return kept, deps, _levels(kept, deps)


def _strip_prefix(line, prefix):
    prefix = _norm(prefix)

    def sub(m):
        tok = m.group(1)
        n = _norm(tok)
        if n.startswith(prefix + "/"):
            # slice the original token so the remainder keeps its case
            rest = tok.strip().replace("\\", "/")
            if len(rest.rstrip("/")) != len(n):
                rest = n  # case-folding changed the length: fall back to the normalized form
            return "`" + rest[len(prefix) + 1:] + "`"
        return m.group(0)
    return TICKS_RE.sub(sub, line)


def _label(t):
    return f"Task {t.id}: {t.title}" if t.title else f"Task {t.id}"


def _dep_text(ids):
    return ", ".join(f"Task {d}" for d in ids) if ids else "none"


def _rewrite_task(task, lines, prefix, deps, level):
    out = []
    done_deps = done_level = False
    for _, line, infence in _scan(lines[task.start:task.end]):
        if infence:
            out.append(line)
            continue
        if not done_deps and DEPENDS_RE.match(line):
            done_deps = True
            line = f"**Depends on:** {_dep_text(deps)}"
        elif not done_level and LEVEL_RE.match(line):
            done_level = True
            line = f"**Level:** {level}"
        out.append(_strip_prefix(line, prefix))
    return out


def _rewrite_header(lines, kept, deps, levels):
    """Regenerate the Dependency Map table and the Parallel groups list in
    lines that live outside any task; everything else is copied as is."""
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if DEPMAP_RE.match(line):
            out.append(line)
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith("|"):
                out.append(lines[i])
                i += 1
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out.extend(rows[:2])  # table header + separator
            out.extend(f"| {_label(t)} | {_dep_text(deps[t.id])} | {levels[t.id]} |"
                       for t in kept)
        elif PARALLEL_RE.match(line):
            out.append(line)
            i += 1
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                i += 1
            for lv in sorted(set(levels.values())):
                group = [t for t in kept if levels[t.id] == lv]
                tag = f"Level {lv} (parallel)" if len(group) > 1 else f"Level {lv}"
                out.append(f"- **{tag}:** " + ", ".join(f"Task {t.id}" for t in group))
        else:
            out.append(line)
            i += 1
    return out


def filter_plan(plan: Plan, prefix: str, all_prefixes: list) -> str:
    kept, deps, levels = select(plan, prefix, all_prefixes)
    if not kept:
        return ""
    kept_ids = {t.id for t in kept}
    out = []
    chunk = []  # lines outside any kept task, pending header rewrite
    pos = 0
    for t in plan.tasks:
        chunk.extend(plan.lines[pos:t.start])
        pos = t.end
        if t.id in kept_ids:
            out.extend(_rewrite_header(chunk, kept, deps, levels))
            chunk = []
            out.extend(_rewrite_task(t, plan.lines, prefix, deps[t.id], levels[t.id]))
    chunk.extend(plan.lines[pos:])
    out.extend(_rewrite_header(chunk, kept, deps, levels))
    return plan.eol.join(out)


def _fail(msg):
    print(json.dumps({"error": msg}))
    sys.exit(2)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Filter a multi-repo plan to one repo.")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--repo-prefix", required=True)
    ap.add_argument("--all-prefixes", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    prefixes = [p.strip() for p in args.all_prefixes.split(",") if p.strip()]
    try:
        with open(args.plan, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as e:
        _fail(f"cannot read plan: {e}")
    try:
        plan = parse_plan(text)
        kept, _, levels = select(plan, args.repo_prefix, prefixes)
        md = filter_plan(plan, args.repo_prefix, prefixes)
    except PlanError as e:
        _fail(str(e))
    if kept:
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            fh.write(md)
    print(json.dumps({"tasks": [t.id for t in kept],
                      "levels": {t.id: levels[t.id] for t in kept},
                      "out": args.out}))


if __name__ == "__main__":
    main()
