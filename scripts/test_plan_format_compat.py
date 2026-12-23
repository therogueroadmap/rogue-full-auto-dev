"""Regression: the rogue-workflow plan format must stay readable by plan_filter
and plan_partition, and fad-writing-plans must stay self-contained."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import plan_filter  # noqa: E402
import plan_partition  # noqa: E402

PREFIXES = ["api", "web"]

_TASKS = """### Task 1: Orders endpoint

**Depends on:** none
**Level:** 0
**Files:**
- Create: `api/src/orders.ts`

- [ ] **Step 1: Write it**

### Task 2: Orders validation

**Depends on:** Task 1
**Level:** 1
**Files:**
- Modify: `api/src/validate.ts`

- [ ] **Step 1: Write it**

### Task 3: Web client

**Depends on:** Task 1
**Level:** 1
**Files:**
- Modify: `web/src/client.ts:12-30`
"""

OLD_PLAN = """# Demo Plan

## Dependency Map

| Task | Depends On | Level |
|------|-----------|-------|
| Task 1: Orders endpoint | none | 0 |
| Task 2: Orders validation | Task 1 | 1 |
| Task 3: Web client | Task 1 | 1 |

**Parallel groups:**
- **Level 0 (parallel):** Task 1
- **Level 1 (parallel):** Task 2, Task 3

""" + _TASKS + """
- [ ] **Step 2: Commit**

```bash
git add web/src/client.ts
git commit -m "feat: web client"
```
"""

NEW_PLAN = """# Demo Plan

**Spec:** `docs/spec.md`

## Global Constraints

- Keep it simple.

## Review Focus

- `api/src/orders.ts` is the riskiest file.

## Dependency Map

| Task | Depends On | Level |
|------|-----------|-------|
| Task 1: Orders endpoint | none | 0 |
| Task 2: Orders validation | Task 1 | 1 |
| Task 3: Web client | Task 1 | 1 |

""" + _TASKS.replace("**Files:**", "**Interfaces:**\n- Produces: `Order`\n\n**Files:**") + """
- [ ] **Step 2: Report the changed files**

Leave the changes uncommitted. List every file you changed in your report.
"""


def _shape(text):
    return [(t.id, t.depends_on, t.files) for t in plan_filter.parse_plan(text).tasks]


def _sel(text, prefix):
    kept, _deps, levels = plan_filter.select(plan_filter.parse_plan(text), prefix, PREFIXES)
    return [t.id for t in kept], levels


def _files(text):
    return [f for t in plan_filter.parse_plan(text).tasks for f in t.files]


def test_same_tasks_files_and_deps():
    assert _shape(OLD_PLAN) == _shape(NEW_PLAN)
    assert ("3", ["1"], ["web/src/client.ts"]) in _shape(NEW_PLAN)


def test_same_filtered_tasks_and_levels():
    for prefix in PREFIXES:
        assert _sel(OLD_PLAN, prefix) == _sel(NEW_PLAN, prefix)


def test_same_batches():
    expected = ([["ABC-1", "ABC-2"], ["ABC-3"]], [["ABC-1", "ABC-3"]])
    for plan in (OLD_PLAN, NEW_PLAN):
        tickets = [{"key": "ABC-1", "paths": _files(plan)},
                   {"key": "ABC-2", "paths": ["web/src/other.ts"]},
                   {"key": "ABC-3", "paths": ["api/src/orders.ts"]}]
        assert plan_partition.partition(3, tickets) == expected


def test_new_format_filtered_plan_keeps_sections():
    md = plan_filter.filter_plan(plan_filter.parse_plan(NEW_PLAN), "web", PREFIXES)
    assert "## Global Constraints" in md and "**Interfaces:**" in md
    assert "`src/client.ts:12-30`" in md and "`web/src/client.ts" not in md


def test_writing_plans_skill_is_self_contained():
    skill = (Path(__file__).parent.parent / "skills" / "fad-writing-plans" / "SKILL.md").read_text(encoding="utf-8")
    assert "rogue-workflow:writing-plans" not in skill
    for s in ["Which execution approach would you prefer", "Multi-session",
              "/rogue-workflow:subagent-driven-development", "multisession-dev-plugin:run-plan"]:
        assert s not in skill, s
    assert "REQUIRED SUB-SKILL: Use fad-subagent-driven-development" in skill
