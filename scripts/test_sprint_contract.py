from pathlib import Path

from test_orchestrator_contract import section

SKILL = Path(__file__).parent.parent / "skills" / "fad-sprint" / "SKILL.md"
CUT_MSG = ('⏸ Parent context at <context> tokens (limit <limit>, '
           '<model or "unknown model">). Run /clear, then: ')
DEFAULT_APPLIED = ('{"phase":"certification","event":"default_applied",'
                   '"key":"certification.enabled","value":true,"reason":"block_missing"}')


def test_parallel_parent_runs_every_ticket_loop():
    t = SKILL.read_text(encoding="utf-8")
    assert "the sprint parent runs the `## Tramo loop` of `fad-next-ticket` for every ticket of the batch" in t
    assert "one tramo in flight per ticket" in t
    assert 'Agent(subagent_type="rogue-full-auto-dev:ticket-runner", model=<next.model>, effort=<next.effort>, run_in_background=true' in t
    assert "--repo-worktrees-json" in t and "--sprint-context-file" in t
    assert "TaskOutput(id, block=true, timeout=480000)" not in t


def test_terminal_vocabulary_and_budget():
    t = SKILL.read_text(encoding="utf-8")
    assert "`partial`/`failed`/no-`completed`" not in t
    for p in ["`blocked`", "`failed`", "`rejected_at_cp3`"]:
        assert p in t, p
    assert 'fad_tramo.py" sprint-budget' in t
    assert "Σ <per-ticket state.json>.tokens_consumed" in t and "phase_tokens" not in t
    assert "paused_parent_context" in t and "/rogue-full-auto-dev:fad-sprint --resume" in t


def test_loop_dispatched_and_interim_notices():
    t = SKILL.read_text(encoding="utf-8")
    assert "right after each dispatch, call `dispatched`" in t
    assert "an interim notice is not recorded" in t
    assert "only when its `<run_dir>/marks/<tramo>.json` exists" in t
    assert "`.fad/runs/<KEY>/runs/<run_id>/`" in t
    assert ("If a ticket's runner ended without a mark (its final message or an error notification "
            "arrived and `<run_dir>/marks/<tramo>.json` still does not exist), call `next` once") in t
    assert "`pending`" in t and "`wait`" in t


def test_sprint_cut_message():
    t = SKILL.read_text(encoding="utf-8")
    assert CUT_MSG + "/rogue-full-auto-dev:fad-sprint --resume" in t


def test_sprint_certification_default_logged():
    t = SKILL.read_text(encoding="utf-8")
    assert DEFAULT_APPLIED in t and "sprint.log" in t


def test_sprint_gate_and_root():
    t = SKILL.read_text(encoding="utf-8")
    assert 'fad_tramo.py" config-check' in t and "version_key_misnamed" in t
    assert "Verify the current directory contains `fad.config.yml`" not in t
    assert "Read `config.schema_version`" not in t


def test_ticket_branch_from_engine():
    t = SKILL.read_text(encoding="utf-8")
    assert 'fad_tramo.py" branch-name --ticket .fad/runs/<KEY>/ticket.json' in t
    assert "feat/<KEY>" not in t
    assert "`<ticket_branch>` is `branch_name` from the ticket's `state.json`" in t
    for marker in ('worktree_prep.py" create', "git merge --no-ff", "merge-base --is-ancestor"):
        lines = [l for l in t.splitlines() if marker in l]
        assert lines and all("<ticket_branch>" in l for l in lines), marker
    assert t.index("fad-pull-ticket --ticket <KEY>") < t.index('worktree_prep.py" create')
    assert "reuse it and do not call `fad-pull-ticket` again" in t


def test_ticket_branch_defined_for_merge_and_saved_after_start():
    t = SKILL.read_text(encoding="utf-8")
    p8 = t[t.index("### Phase 8"):]
    p8 = p8[:p8.index("\n### ", 1)]
    assert (p8.index("`<ticket_branch>` is `branch_name` from `.fad/runs/<KEY>/state.json`")
            < p8.index("git merge --no-ff <ticket_branch>"))
    assert 'branch-name --ticket .fad/runs/<KEY>/ticket.json` returns' in p8
    step_c = t[t.index("c. **Start each ticket.**"):t.index("d. **Run the tramo loops.**")]
    assert ("Right after `start`, save `<ticket_branch>` as `branch_name` in "
            "`.fad/runs/<KEY>/state.json`") in step_c
    assert "the parent (the ticket is already pulled in step a):" not in step_c


def test_sprint_unattended_handoff():  # Task 6
    t = SKILL.read_text(encoding="utf-8")
    p5 = section(t, "### Phase 5", "\n### ")
    for word in ("unattended-check", "unattended-handoff --kind sprint", "unattended-launch",
                 "Sprint continues unattended"):
        assert word in p5, word
    assert ("▶ Sprint continues unattended (driver pid <pid>). Dashboard: <dashboard_url>. "
            "Status: <status_file>") in p5
    assert "omit the `Dashboard: <dashboard_url>.` part when `dashboard_url` is null" in p5
    assert "paused_parent_context" in t
    p10 = section(t, "### Phase 10", "\n### ")
    assert 'current_phase: "paused_session_guard"' in p10


def test_sprint_unattended_session_rules():  # Task 6
    t = SKILL.read_text(encoding="utf-8")
    sec = section(t, "## Unattended session")
    assert "pending_decision" in sec and "AskUserQuestion" in sec
    assert "paused_parent_context" in sec
    assert "pending_decision" in section(t, "### Phase 5", "\n### ")


def test_sprint_command_doc_mentions_unattended():  # Task 6
    t = SKILL.read_text(encoding="utf-8")
    assert "unattended" in t and "--unattended" in t
    modes = section(t, "## Modes", "\n## ")
    assert "unattended-check" in modes and "0.3.0" in modes


def test_sprint_handoff_respects_enabled_and_failure():
    p5 = section(SKILL.read_text(encoding="utf-8"), "### Phase 5", "\n### ")
    assert "`unattended.enabled` in `fad.config.yml` is not `false`" in p5
    assert "If `unattended-handoff` or `unattended-launch` fails, print one line" in p5
    t = SKILL.read_text(encoding="utf-8")
    assert "Tickets the sprint delegates always carry `--sprint-context-file`" not in t
    assert "the serial fast-path writes the root `sprint-context.yml`" in t


def test_sprint_unattended_resume_uses_handle_ref():
    text = SKILL.read_text(encoding="utf-8")
    sec = section(text, "## Unattended session")
    assert "take the sprint whose id is the handle's `ref`" in sec
    resume = section(text, "## Resume")
    assert 'With `--unattended`, use the handle\'s `ref`' in resume
    assert 'Otherwise, look for the most recent' in resume


def test_sprint_start_run_active_resumes():
    t = SKILL.read_text(encoding="utf-8")
    assert "`run_active`" in t and "--resume" in t


def test_sprint_run_active_resumes_only_inside_the_sprint():
    t = SKILL.read_text(encoding="utf-8")
    assert "`sprint_context_file`" in t and "sprint-context.yml" in t
    assert "created outside this sprint" in t and "`--restart`" in t


def test_merge_and_sprint_pr_respect_partial_approval():
    t = SKILL.read_text(encoding="utf-8")
    phase8 = t[t.index("### Phase 8"):t.index("### Phase 9")]
    assert "`approved_repos` when present, else `active_repos`" in phase8
    assert "pending_approval_repos[<KEY>]" in phase8
    phase9 = t[t.index("### Phase 9"):t.index("### Phase 10")]
    assert "pending_approval_repos" in phase9
    phase11 = t[t.index("### Phase 11"):t.index("### Phase 12")]
    assert "<repo_id> not in sprint_state.pending_approval_repos.get(KEY, [])" in phase11
    phase12 = t[t.index("### Phase 12"):]
    assert "pending_approval_repos" in phase12
    assert '"pending_approval_repos": {}' in t


def test_certify_scope_excludes_repos_pending_approval():
    t = (SKILL.parent.parent / "fad-certify" / "SKILL.md").read_text(encoding="utf-8")
    row = next(line for line in t.splitlines() if line.startswith("| `active_repos` |"))
    assert "pending_approval_repos" in row and "approved_repos" in row
