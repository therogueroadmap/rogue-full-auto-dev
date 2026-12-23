"""Contract tests: the fad-tramo skill carries the per-kind instructions moved from fad-next-ticket."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fad-tramo" / "SKILL.md"
t = SKILL.read_text(encoding="utf-8") if SKILL.exists() else ""


def test_frontmatter_and_sections():
    assert t.startswith("---\nname: fad-tramo\n")
    for s in ["## Common rules", "## kind: spec", "## kind: plan", "## kind: level",
              "## kind: repo-review", "## kind: closure"]:
        assert s in t, s
    assert "mcp__" not in t and "transitionJiraIssue" not in t and "git push" not in t


def test_ends_with_finish_and_report():
    assert t.count('fad_tramo.py" finish') >= 5            # one exit per kind
    assert "<run_dir>/reports/<tramo>.md" in t


def test_spec_feedback_regenerates():
    assert "If `feedback_file` is set, delete `<run_folder>/spec.md` before invoking `fad-writing-specs`" in t
    assert "<run_folder>/ticket.json" in t and "Reuse Check" in t and "Prior Work Check" not in t


def test_plan_restrictions_moved():
    for s in ["from_orchestrator=true", "leave them uncommitted", "deps_path: <run_folder>/plan-deps.md",
              "plan_deps_missing", "delete `<run_folder>/plan-deps.md`",
              "aligned with rogue-workflow writing-plans 0.3.2",
              "even when the ticket runs in a worktree (`repo_worktrees`); never the worktree path"]:
        assert s in t, s
    assert "rogue-workflow:writing-plans" not in t


def test_level_and_review_use_adapter_modes():
    assert "mode=level" in t and "mode=review" in t
    for name in ["repo_prefix", "all_prefixes", "plan_path", "spec_path", "commit_scope", "base_branch"]:
        assert f"`{name}" in t, name
    assert "fad_tramo.py\" progress" in t and "--step review-done" in t and "skip_review" in t


def test_verify_retry_rules_moved():
    assert "a retry re-runs `fad-verify` only" in t
    assert "never re-invoke the adapter on a finished plan" in t
    assert "git log --format=%h --reverse <state.effective_base[repo_id]>..HEAD" in t
    assert "--verify green" in t and "--verify-retries" in t and "--task-commits" in t


def test_no_pre_step_and_closure():
    assert "pre_step" not in t and "engineering:documentation" not in t
    assert "fad-rule: no-claude-md" in t
    assert "fad-prepare-diff" in t


INVOKE = re.compile(r"(?:(?<![\w-])(?:[Ll]oad|(?:re-)?[Ii]nvoke|[Rr]un) (?:the )?)`([\w:-]*fad-(?:%s))`" % "|".join(
    sorted(p.name.removeprefix("fad-") for p in (ROOT / "skills").glob("fad-*"))))


def test_invoked_skills_carry_the_plugin_name():  # another plugin may have the same short names
    prefix = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"] + ":"
    agent = INVOKE.findall((ROOT / "agents" / "ticket-runner.md").read_text(encoding="utf-8"))
    assert agent == [prefix + "fad-tramo"]
    # naming a skill to say it is NOT invoked here needs no prefix
    text = t.replace("do not invoke `fad-writing-plans`", "").replace(
        "otherwise invoke `fad-subagent-driven-development`", "")
    names = INVOKE.findall(text)
    assert {n.removeprefix(prefix) for n in names} == {
        "fad-writing-specs", "fad-writing-plans", "fad-subagent-driven-development", "fad-verify",
        "fad-prepare-diff"}
    assert all(n.startswith(prefix) for n in names), names
    for name in ("fad-next-ticket", "fad-sprint"):
        intro = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8").split("\n## ", 1)[0]
        assert f"Every FAD skill is invoked with its full name, `{prefix}<skill>`" in intro, name


REVIEW_RULE = "Dispatch one reviewer per task after its implementer; a self-review by the controller does not replace it."


def section(text, header):
    start = text.index(header)
    nxt = text.find("\n## ", start + len(header))
    return text[start:] if nxt == -1 else text[start:nxt]


def test_level_passes_task_commits_and_review_rule():
    lv = section(t, "## kind: level")
    assert "--status DONE --task-commits <csv>" in lv
    assert "If `task_commits` is empty or missing, call `finish` without `--task-commits`" in lv
    assert REVIEW_RULE in lv and "review_missing" in lv


def test_closure_writes_ac_review():
    cl = section(t, "## kind: closure")
    assert "# Acceptance Criteria Review — <KEY>" in cl
    assert "No acceptance criteria found." in cl
    assert "Always overwrite `<run_folder>/ac-review.md`" in cl
    assert "state.branch_name" in cl
    assert cl.index("fad-prepare-diff") < cl.index("ac-review.md") < cl.index("--status DONE")


BACKGROUND_PHRASE = ("Never leave a background command or loop running when you finish: "
              "wait for your subagents through their notifications, never by watching files.")
PROJECT_ROOT_FLAG = '--project-root "<project_root>"'
AGENT = ROOT / "agents" / "ticket-runner.md"
WRITING_SPECS = ROOT / "skills" / "fad-writing-specs" / "SKILL.md"


def test_dispatch_field_list_has_optional_fields():
    common = section(t, "## Common rules")
    for name in ("`feedback_file`", "`repo_reviews`", "`plan_reusable`"):
        assert name in common, name


def test_common_rules_background_and_project_root():
    common = section(t, "## Common rules")
    assert BACKGROUND_PHRASE in common
    assert PROJECT_ROOT_FLAG in common and "every call" in common


def test_ticket_runner_background_and_project_root():
    a = AGENT.read_text(encoding="utf-8")
    assert BACKGROUND_PHRASE in a
    assert PROJECT_ROOT_FLAG in a
    assert 'fad_tramo.py" finish --key' in a          # the command form stays
    assert "model" not in a                            # required by test_dispatch_types


def test_level_reads_feedback_file_before_adapter():
    lv = section(t, "## kind: level")
    assert "If `feedback_file` is set, read it before invoking the adapter and pass its content as additional context" in lv
    assert "review-<tramo>-<attempt>.md" in lv


def test_plan_reusable_branch_and_cleanup():
    pl = section(t, "## kind: plan")
    assert "`plan_reusable`" in pl
    assert pl.index("`plan_reusable`") < pl.index("Load `rogue-full-auto-dev:fad-writing-plans`")
    assert "do not invoke `fad-writing-plans`" in pl and "---DEPS---" in pl
    assert "delete `<run_folder>/plan-deps.md` and `<run_folder>/plan.md`" in pl
    assert "delete `<run_folder>/plan-deps.md`" in pl     # literal already pinned by test_plan_restrictions_moved


def test_reuse_check_stays_a_noop():
    ws = WRITING_SPECS.read_text(encoding="utf-8")
    assert "writing is a no-op; it already exists" in ws


def test_closure_file_contract():
    cl = section(t, "## kind: closure")
    assert "Write it at `<run_folder>/ac-review.md`, never under `<run_dir>`." in cl
    assert "Never pass `run_dir` to `fad-prepare-diff`" in cl and "`run_folder`" in cl
    assert ("The AC review never blocks on its content, but `finish DONE` requires both "
            "`<run_folder>/diff.patch` and `<run_folder>/ac-review.md`.") in cl
    assert "depends only on `diff.patch`" not in cl
    assert "`repo_reviews`" in cl and "verify green (repo-review, retries n)" in cl
    assert "`red` or `null`" in cl and "Do not re-run `fad-verify` in the closure" in cl
