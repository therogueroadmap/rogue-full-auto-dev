"""Contract tests: fad-next-ticket is a tramo loop over fad_tramo.py and uses the closure trailer."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "fad-next-ticket" / "SKILL.md"
TRAMO = ROOT / "skills" / "fad-tramo" / "SKILL.md"


def test_orchestrator_contract():
    t = SKILL.read_text(encoding="utf-8")
    assert "engineering:code-review" not in t
    assert "rogue-workflow:subagent-driven-development" in t        # prerequisite
    assert "git add <files>" not in t
    assert t.count("FAD-Ticket-Closure: <KEY>") >= 3                # CP3, idempotency, recovery
    assert "--grep '<KEY>'" not in t
    assert "rogue-workflow:writing-plans" not in t                  # FAD plans with its own copy
    assert "Approve push" in t


def test_closure_grep_is_anchored_and_scoped():
    t = SKILL.read_text(encoding="utf-8")
    assert t.count("-E --grep '^FAD-Ticket-Closure: <KEY>$' <state.effective_base[<repo_id>]>..HEAD") == 3
    assert "--grep 'FAD-Ticket-Closure" not in t


def test_clean_tree_checks_exclude_checkpoint():
    t = SKILL.read_text(encoding="utf-8")
    excl = "git status --porcelain -- . ':(exclude)docs/superpowers/plans/.controller-state.json'"
    assert t.count(excl) >= 2
    assert "run `git status --porcelain` in `repo.path`" not in t


def test_cp3_surfaces_rulings():
    t = SKILL.read_text(encoding="utf-8")
    assert t.count("rulings-<repo_id>.md") >= 2
    assert "Rulings: <N>" in t


def test_cp3_reject_and_override_source():  # review round 1, finding 1 and 2
    t = SKILL.read_text(encoding="utf-8")
    assert "checkpoint --cp CP3 --result rejected`, then call `next`" in t
    assert "reason: rejected_at_cp3" in t
    assert "do NOT call `override`" in t
    assert "otherwise the last dispatched tramo" not in t
    assert "is the id of the entry in `<run_folder>/state.json` `tramos` whose `status` is `blocked` or `failed`" in t


def test_tramo_loop():
    t = SKILL.read_text(encoding="utf-8")
    assert "## Tramo loop" in t and "## Parent context cut" in t
    assert 'Agent(subagent_type="rogue-full-auto-dev:ticket-runner", model=<next.model>, effort=<next.effort>, run_in_background=true' in t
    for sub in ["start", "next", "record", "checkpoint", "ack", "override", "close"]:
        assert f'fad_tramo.py" {sub}' in t, sub
    assert "Never read or interpret the tramo report" in t
    assert "<run_folder>/ticket.json" in t


def test_phases_moved_out():
    t = SKILL.read_text(encoding="utf-8")
    for gone in ["Instrumentation procedure", "phase_tokens", "phase_durations", "adapter_done",
                 "done_dry_run", "metrics.wall_seconds", "How to append safely", "invoke `fad-subagent-driven-development`"]:
        assert gone not in t, gone


def test_auto_and_dry_run_contract():
    t = SKILL.read_text(encoding="utf-8")
    assert "completed_dry_run" in t and "CP3 is returned even in `--auto`" in t
    assert "Waiting for a tramo notification is not an end of the run" in t


def test_telemetry_fallback():
    t = SKILL.read_text(encoding="utf-8")
    assert "omit `--tokens`" in t


TRAILER_PHRASE = ("per-task commits carry `[<KEY>]` in their subject "
                  "but never the `FAD-Ticket-Closure` trailer")
CUT_MSG = ('⏸ Parent context at <context> tokens (limit <limit>, '
           '<model or "unknown model">). Run /clear, then: ')
DEFAULT_APPLIED = ('{"phase":"certification","event":"default_applied",'
                   '"key":"certification.enabled","value":true,"reason":"block_missing"}')


def section(text, start, end_prefix="\n## "):
    i = text.index(start)
    j = text.find(end_prefix, i + len(start))
    return text[i:] if j < 0 else text[i:j]


def test_parent_context_cut_rule_and_message():
    t = SKILL.read_text(encoding="utf-8")
    sec = section(t, "## Parent context cut")
    assert CUT_MSG + "<same command> --ticket <KEY> --resume" in sec
    for word in ("parent_context_fraction", "context_window", "parent_context_limit", "[1m]"):
        assert word in sec, word


def test_certification_default_logged():
    t = SKILL.read_text(encoding="utf-8")
    assert DEFAULT_APPLIED in section(t, "### Ticket closure", "\n## ")


def test_task_commits_trailer_wording():
    t = SKILL.read_text(encoding="utf-8")
    assert "also carry it" not in t and TRAILER_PHRASE in t


def test_cp3_auto_path_pinned():
    t = SKILL.read_text(encoding="utf-8")
    for s in ("Push automatically approved (--auto mode). Rulings",
              "--cp CP3 --result approved", "auto: true"):
        assert s in t, s


DISPATCHED = ('fad_tramo.py" dispatched --key <KEY> --run <run_id> '
              '--tramo <tramo> --agent-id <agent_id>')


def test_loop_persists_agent_id_and_waits_for_mark():
    t = SKILL.read_text(encoding="utf-8")
    loop = section(t, "## Tramo loop")
    assert DISPATCHED in loop
    assert loop.index("Agent(subagent_type=") < loop.index(DISPATCHED) < loop.index('fad_tramo.py" record')
    assert ("A notification that arrives without `marks/<tramo>.json` is interim: "
            "do not record it; wait for the next one.") in loop
    assert "If `record` answers `pending`, wait for the next notification without calling `next`." in loop
    assert "Record only when `<run_dir>/marks/<tramo>.json` exists" in loop
    assert "`<run_folder>/runs/<run_id>/`" in loop
    assert "<run_folder>/marks/" not in t
    assert ("If the runner ended without a mark (its final message or an error notification "
            "arrived and `<run_dir>/marks/<tramo>.json` still does not exist), call `next` once") in loop
    assert "record --key <KEY> --run <run_id> --tramo <tramo> --late" in loop
    assert "accepted_without_attempt" in loop and "`warnings`" in loop


def test_loop_wait_action_and_review_missing():
    t = SKILL.read_text(encoding="utf-8")
    loop = section(t, "## Tramo loop")
    assert "- **`wait`**" in loop and "review pending" in loop
    fh = section(t, "## Failure handling")
    assert "review_missing" in fh and "`retry` does not help" in fh


def test_config_check_gate_and_root():
    t = SKILL.read_text(encoding="utf-8")
    assert 'fad_tramo.py" config-check' in t and "version_key_misnamed" in t
    assert "Use the `project_root` that `config-check` returns" in t
    assert "Verify that the current directory contains `fad.config.yml`" not in t
    assert "Read `config.schema_version`" not in t


def test_branch_name_from_engine():
    t = SKILL.read_text(encoding="utf-8")
    assert 'fad_tramo.py" branch-name --ticket <run_folder>/ticket.json' in t
    assert "| issue_type is `Bug` (no label override) | `fix/` |" not in t
    assert "| any other case | `feat/` |" not in t


def test_prerequisites_and_resume():
    t = SKILL.read_text(encoding="utf-8")
    assert "Clean working tree in every repo" in t
    assert "Each repo on its configured `base_branch`" not in t
    assert "only for the repos in `active_repos`" in t
    assert "On `--resume` the prerequisites are not repeated" in t
    assert "<repo_id> is on <branch> with uncommitted changes; expected <branch_name>" in t
    assert "the child never checks out `repo.base_branch`" in t


def test_prerequisites_warn_repos_off_base_branch():
    t = SKILL.read_text(encoding="utf-8")
    pre = section(t, "## Prerequisites verification")
    assert "Repos off their base branch (read-only, warning only)" in pre
    assert ("`⚠ Repos not on their base branch: <repo_id> (<current_branch>), ...; "
            "spec and plan will read the current branch.`") in pre
    assert "Never prompt and never switch branches here" in pre


def test_first_run_reuses_existing_ticket_branch():
    t = SKILL.read_text(encoding="utf-8")
    assert "If it already exists, `git checkout <branch_name>` and log that it was reused." in t


CP_AUTO = ("In `--auto`, `next` never returns CP1 or CP2: the engine approves them "
           "(`checkpoints.<name>.auto: true`).")


def test_interim_notices_by_text():
    t = SKILL.read_text(encoding="utf-8")
    loop = section(t, "## Tramo loop")
    assert '"waiting on its own background work"' in loop and '"may be interim"' in loop
    assert "or a close variant of either" in loop
    assert "never updates tokens" in loop
    assert ("If the mark exists and the agent was already recorded "
            "(`record` without `--tokens`), do not wait for a final notice: call `next` in the same turn.") in loop
    assert "If the mark does not exist, wait for the next notice." in loop
    # earlier sentences that are kept
    assert "Record only when `<run_dir>/marks/<tramo>.json` exists" in loop
    assert ("A notification that arrives without `marks/<tramo>.json` is interim: "
            "do not record it; wait for the next one.") in loop


def test_cp1_cp2_auto_is_a_single_sentence():
    t = SKILL.read_text(encoding="utf-8")
    assert t.count(CP_AUTO) == 1
    assert "auto-approved (--auto mode)" not in t
    assert "(auto-approved)" not in t
    assert "checkpoint --cp CP1 --result approved` (the engine records" not in t
    assert "In `--auto`: single line" not in t
    # CP3 does not change
    assert "CP3 is returned even in `--auto`" in t
    assert "Push automatically approved (--auto mode). Rulings" in t
    assert "--cp CP3 --result approved" in t and "auto: true" in t


def test_cut_message_shows_default_window():
    t = SKILL.read_text(encoding="utf-8")
    sec = section(t, "## Parent context cut")
    assert "`window_source`" in sec and "window: default (200000)" in sec
    assert "tramos.context_window" in sec
    src = next(l for l in sec.splitlines() if l.startswith("`window_source` is"))
    assert "`model`" in src and "fad_rates.json" in src
    assert src.index("`config`") < src.index("`model`") < src.index("`suffix`") < src.index("`default`")
    assert CUT_MSG + "<same command> --ticket <KEY> --resume" in sec     # the message does not change


def test_config_check_shows_role_backfilled():
    t = SKILL.read_text(encoding="utf-8")
    cfg = section(t, "## Configuration loading")
    assert "`role_backfilled`" in cfg and "`role_missing`" in cfg
    assert "role added to fad.config.yml for:" in cfg


def test_override_resume_and_close_docs():
    t = SKILL.read_text(encoding="utf-8")
    fh = section(t, "## Failure handling")
    assert "`attempt_archived` is the index of the archived mark" in fh
    p4 = section(t, "### Phase 4", "\n### ")
    assert "`start --resume` sets `steps.branches` to false" in p4
    assert "Phase 4 revalidates the branch" in p4
    tc = section(t, "### Ticket closure", "\n## ")
    assert "`tramos_without_attempt`" in tc and "non-blocking" in tc


def test_config_json_carries_base_branch():
    t = SKILL.read_text(encoding="utf-8")
    assert "config.repos[] (id, path, role, base_branch)" in t


SKILL_TEXT = SKILL.read_text(encoding="utf-8")


def test_unattended_handoff_contract():
    t = SKILL_TEXT
    for s in ("unattended-check", "--unattended-ok", "--threshold-json", "unattended-launch",
              "unattended-abort", '"handoff"', "Continuing unattended"):
        assert s in t


def test_unattended_session_rules():
    sec = section(SKILL_TEXT, "## Unattended session")
    for s in ("AskUserQuestion", "pending-decision", "CP3", "cut"):
        assert s in sec


def test_count_queue_contract():
    for s in ("queue-start", "queue-advance", "queue-status", "--kind count"):
        assert s in SKILL_TEXT


def test_command_doc_mentions_unattended():
    doc = SKILL.read_text(encoding="utf-8")
    assert "level_threshold" in doc and "unattended" in doc


def test_start_template_carries_unattended_handle():
    start = SKILL_TEXT[SKILL_TEXT.index('fad_tramo.py" start --key'):]
    assert "[--unattended <H>]" in start.splitlines()[0]
    assert "--unattended <H>" in section(SKILL_TEXT, "## Unattended session")


def test_unattended_gate_skips_sprint_context():
    gate = section(SKILL_TEXT, "### Unattended gate", "\n## ")
    assert "`sprint_context_file` input or root `sprint-context.yml`" in gate


def test_count_unattended_ends_on_unclosed_ticket():
    sec = section(SKILL_TEXT, "## Unattended session")
    assert "With `--count` under `--unattended`, when a ticket ends without closing" in sec
    assert "do not continue the queue" in sec


def test_queue_handoff_conditions():
    loop = section(SKILL_TEXT, "## Ticket loop", "\n### ")
    # a stale queue: interactive asks, --auto discards with queue-clear
    assert "a queue is already in progress" in loop
    assert "`queue-clear`, then `queue-start`" in loop
    assert "Previous --count queue discarded" in loop
    assert 'Without `--resume`, run `queue-start --count N --language "<L>" [--auto]` once' in loop
    handoff = next(line for line in loop.splitlines() if "unattended-handoff --kind count" in line)
    for condition in ("without `--unattended`", "gate returned `ok`",
                      "`unattended.enabled` is not false", "`--dry-run` is absent"):
        assert condition in handoff
    assert "`queue-start`" not in handoff
    assert "if the handoff or launch fails, print one line and continue the queue" in handoff.lower()
    assert "With `--resume --ticket <K>`, also call `queue-status`: if its `current == K`" in loop
    assert "run `queue-advance --key <current> --status closed`" in loop
    resume = section(SKILL_TEXT, "## Resolving `--resume` without `--ticket`")
    assert 'only if the "Ticket loop" rules did not find an active queue' in resume


def test_ticket_loop_leaves_parent_counter_to_start():
    loop = section(SKILL_TEXT, "## Ticket loop")
    assert 'fad_tramo.py" session-reset' not in loop
    assert "`start` resets the parent session counter after checking the driver" in loop


def test_start_run_active_resumes():
    assert '"code": "run_active"' in SKILL_TEXT or "`run_active`" in SKILL_TEXT
    assert "Resuming <KEY> from <current_phase>." in SKILL_TEXT
    assert "[--restart]" in SKILL_TEXT


def test_handoff_line_shows_dashboard():
    t = SKILL.read_text(encoding="utf-8")
    assert "Dashboard: <dashboard_url>" in t


def test_pr_urls_not_recorded_by_orchestrator():
    t = SKILL.read_text(encoding="utf-8")
    assert "record `pr_url`" not in t
    assert "pr_urls" in t


def test_awaiting_stop_and_no_claude_md_rule():
    t = SKILL.read_text(encoding="utf-8")
    assert '"AWAITING"' in t
    assert "fad-rule: no-claude-md" in t
    assert "Never write, edit or regenerate any CLAUDE.md file. <!-- fad-rule: no-claude-md -->" in t


def test_po_choice_answer_is_recorded_as_cp1_rejection():
    t = SKILL.read_text(encoding="utf-8")
    cmd = "checkpoint --key <KEY> --run <run_id> --cp CP1 --result rejected --feedback-file <path>"
    assert "**Answering a PO choice:**" in t and cmd in t
    assert "`PO decided: <question> → <answer>`" in t
    assert "**PO choices first (interactive):**" in t
    assert "record the answer as CP1 feedback" not in t
    # AWAITING and the interactive resume both answer through the same procedure
    assert t.count('apply "Answering a PO choice"') >= 2
    assert 'If its `source` is `"po-choice"`' in t
    assert "phase-6-pre-step" not in t


def test_orchestrator_repairs_rejected_close():
    t = SKILL.read_text(encoding="utf-8")
    assert '"reason": "missing_phase"' in t
    assert "invoke the skills named in `next`, then call `close` again" in t
    assert "closure_incomplete" in t


def test_queue_tickets_never_inline_commit_or_pr():
    t = SKILL.read_text(encoding="utf-8")
    assert "Every ticket of a `--count` queue invokes `fad-commit` and `fad-create-pr` as skills" in t


def test_tramo_closure_notes_engine_normalizes_coverage():
    assert "the engine rewrites the coverage line" in TRAMO.read_text(encoding="utf-8")


def test_closure_is_checked_by_facts():
    t = SKILL.read_text(encoding="utf-8")
    assert "phase_unverified" in t
    assert "The engine checks the facts" in t


def test_partial_cp3_approval_records_approved_repos():
    t = SKILL.read_text(encoding="utf-8")
    assert "save the approved repo ids in `state.json` as `approved_repos`" in t
    assert "remove `approved_repos`" in t


def test_closure_steps_use_the_approved_repos():
    t = SKILL.read_text(encoding="utf-8")
    assert "`closing_repos` = `state.approved_repos` when present, else `state.active_repos`" in t
    for row in ("| Make closure commit (per `repo_id` in ", "| Make push (per `repo_id` in "):
        assert row + "`closing_repos`)" in t
    assert "only execute if push successful for every `repo_id` in `closing_repos`" in t
    assert "for each `repo_id` in `closing_repos`, in `config.repo_by_id[repo_id].path`, verify" in t
    assert "for `repo_id` in `closing_repos`):" in t                # manual push commands
