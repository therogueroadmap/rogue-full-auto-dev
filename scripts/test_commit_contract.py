"""Contract tests: closure commit trailer in fad-prepare-diff / fad-commit."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREPARE = ROOT / "skills" / "fad-prepare-diff" / "SKILL.md"
COMMIT = ROOT / "skills" / "fad-commit" / "SKILL.md"
CREATE_PR = ROOT / "skills" / "fad-create-pr" / "SKILL.md"
ADAPTER = ROOT / "skills" / "fad-subagent-driven-development" / "SKILL.md"
RECOVERY = ROOT / "tests" / "recovery" / "run-recovery-scenarios.md"

TRAILER_PHRASE = ("per-task commits carry `[<KEY>]` in their subject "
                  "but never the `FAD-Ticket-Closure` trailer")


def section(text, start, end_prefix="\n## "):
    i = text.index(start)
    j = text.find(end_prefix, i + len(start))
    return text[i:] if j < 0 else text[i:j]


def test_prepare_diff_includes_task_commits_and_residuals():
    t = PREPARE.read_text(encoding="utf-8")
    assert "git merge-base" in t
    assert "git log --oneline <base_branch>..HEAD" in t
    assert "FAD-Ticket-Closure: <TICKET_KEY>" in t
    assert ":(exclude)docs/superpowers/plans/.controller-state.json" in t


def test_commit_makes_closure_commit():
    t = COMMIT.read_text(encoding="utf-8")
    # anchored to the whole trailer line (ABC-1 must not match ABC-12) and scoped to the branch
    assert "-E --grep '^FAD-Ticket-Closure: <ticket_key>$' <state.effective_base[<repo_id>]>..HEAD" in t
    assert "--grep 'FAD-Ticket-Closure" not in t
    assert "--allow-empty" in t
    assert "task_commits" in t
    assert "git log --oneline -1 --grep '<ticket_key>'" not in t


def test_recovery_doc_uses_trailer():
    t = RECOVERY.read_text(encoding="utf-8")
    assert "FAD-Ticket-Closure" in t


def test_commit_skip_warning_excludes_checkpoint():
    t = COMMIT.read_text(encoding="utf-8")
    assert "(`git status --porcelain -- . ':(exclude)docs/superpowers/plans/.controller-state.json'`)" in t
    assert "(`git status --porcelain`)" not in t


def test_recovery_doc_grep_is_anchored():
    t = RECOVERY.read_text(encoding="utf-8")
    assert "--grep 'FAD-Ticket-Closure" not in t
    assert t.count("-E --grep '^FAD-Ticket-Closure: <KEY>$'") >= 2


def test_commit_writes_real_telemetry_only():
    t = COMMIT.read_text(encoding="utf-8")
    assert "phase_tokens" not in t and "Instrumentation procedure" not in t
    assert "s['wall_seconds'] = $WALL" in t
    assert '"tokens_consumed": <state.tokens_consumed>' in t
    assert '"cost_usd": <state.cost_usd>' in t and '"peak_context": <state.peak_context>' in t


def test_commit_is_single_global_state_writer():
    t = COMMIT.read_text(encoding="utf-8")
    assert "the only writer of `state.global.json.runs[]`" in t


def test_b4_uses_real_tokens():
    t = COMMIT.read_text(encoding="utf-8")
    assert "P75(runs.tokens_consumed)" in t and "runs without `tokens_consumed` are ignored" in t


def test_task_commit_trailer_wording():
    t = COMMIT.read_text(encoding="utf-8")
    assert "also carry it" not in t and TRAILER_PHRASE in t
    assert "Never write FAD-Ticket-Closure in a task commit" in ADAPTER.read_text(encoding="utf-8")


def test_step4_only_publishes():
    t = COMMIT.read_text(encoding="utf-8")
    s4 = section(t, "### Step 4", "\n### Step 5")
    assert "read `<run_folder>/ac-review.md`" in s4
    assert "# Acceptance Criteria Review" not in s4 and "fad-tramo" in s4
    assert '{"phase":"ac-review","event":"missing"}' in s4
    assert "No acceptance criteria found." in s4
    assert "DO run the AC review (Step 4)" not in t


def test_step_2_3_add_has_no_pathspec():
    t = COMMIT.read_text(encoding="utf-8")
    s2 = section(t, "### Step 2", "\n### Step 3")
    assert "git -C <repo_path> add -A" in s2
    assert "git -C <repo_path> reset -q -- docs/superpowers/plans/.controller-state.json" in s2
    assert s2.index("add -A") < s2.index("reset -q")
    assert ":(exclude)" not in s2
    assert "git add -A --" not in t
    assert "fails" in s2 and "git-ignored" in s2          # note on the reason
    # Step 1.4 keeps its read-only exclude
    assert ("(`git status --porcelain -- . ':(exclude)docs/superpowers/plans/.controller-state.json'`)") in t


def test_run_entry_carries_cost_source():
    t = COMMIT.read_text(encoding="utf-8")
    entry = section(t, "Build the `run_entry`", "3. **Lesson harvesting**")
    assert '"cost_source": "<state.cost_source>"' in entry
    assert entry.index('"cost_usd"') < entry.index('"cost_source"') < entry.index('"peak_context"')
    assert "copied as is from `state.cost_source`" in entry
    assert "`transcript`, `estimate` or `unavailable`" in entry


def test_commit_records_jira_status_after_transition():
    text = COMMIT.read_text(encoding="utf-8")
    step5 = text.split("### Step 5")[1].split("### Step 6")[0]
    assert "state.jira_status" in step5


def test_commit_no_a2_cross_repo_signal():
    t = COMMIT.read_text(encoding="utf-8")
    assert "| A2 |" not in t
    assert "Cross-repo contract" not in t


def test_commit_active_and_wait_seconds():
    t = COMMIT.read_text(encoding="utf-8")
    assert "active_seconds" in t
    assert "wait_seconds" in t
    assert "changes without a task" in t.lower()
    assert "⚠ Changes without a task: <files>" in t
    assert '"pr_urls": null' in t
    b4 = [l for l in t.splitlines() if l.startswith("| B4 |")][0]
    assert "active_seconds" in b4 and "wall_seconds" in b4
    assert "human wait" in b4


def test_commit_unchanged_closure_add_all():
    s2 = section(COMMIT.read_text(encoding="utf-8"), "### Step 2", "\n### Step 3")
    assert "unmatched_changes" in s2
    assert s2.index("unmatched_changes") < s2.index("add -A")


def test_step_2_3_unmatched_excludes_checkpoint():
    s2 = section(COMMIT.read_text(encoding="utf-8"), "### Step 2", "\n### Step 3")
    item3 = s2.split("3. **Changes without a task")[1].split("\n4. ")[0]
    # the controller checkpoint is dropped from the listing, same as in Step 1.4
    assert "Discard the path `docs/superpowers/plans/.controller-state.json`" in item3
    assert "same as in Step 1.4" in item3
    # porcelain parsing strips the XY prefix, uses the new path for renames and counts ?? with its path
    assert "`XY ` prefix" in item3
    assert "` -> `" in item3
    assert "`??`" in item3
    assert "literally" in item3


def test_times_computed_before_closure_comment():
    t = COMMIT.read_text(encoding="utf-8")
    assert t.index("Compute wall_seconds and active_seconds") < t.index("### Step 6")
    assert "if `completed_at` is already in `state.json`" in t


def test_closure_variants_show_times_and_never_pr():
    s = section(COMMIT.read_text(encoding="utf-8"), "### Step 6", "\n### Step 7")
    assert s.count("Time: active <h:mm:ss> · human wait <h:mm:ss>") == 3
    assert "Time: no data" in s
    assert "never includes PR URLs" in s


def test_commit_and_pr_write_phase_marks():
    assert 'fad_tramo.py" phase-done --key <KEY> --run <run_id> --phase commit' in COMMIT.read_text(encoding="utf-8")
    assert 'fad_tramo.py" phase-done --key <KEY> --run <run_id> --phase pr' in CREATE_PR.read_text(encoding="utf-8")


def test_fad_comments_are_not_duplicated():
    for f in (COMMIT, CREATE_PR):
        assert "already has a comment starting with `[FAD - " in f.read_text(encoding="utf-8")


def test_manual_pr_commands_use_the_body_file_of_each_repo():
    for f in (COMMIT, ROOT / "skills" / "fad-next-ticket" / "SKILL.md"):
        t = f.read_text(encoding="utf-8")
        assert "pr-body.md" not in t, f
        assert "--body-file <run_folder>/pr-body-<repo_id>.md" in t, f
    assert "<run_folder>/pr-body-<repo_id>.md" in CREATE_PR.read_text(encoding="utf-8")


def test_ac_review_counts_come_from_state():
    assert "state.ac_review" in section(COMMIT.read_text(encoding="utf-8"), "### Step 7", "\n### Step 8")


def test_commit_replaces_existing_run_entry_instead_of_appending():
    t = COMMIT.read_text(encoding="utf-8")
    assert "replace that entry with `run_entry` instead of appending" in t


def test_closure_commit_uses_absolute_message_path():
    s2 = section(COMMIT.read_text(encoding="utf-8"), "### Step 2", "\n### Step 3")
    assert 'commit --allow-empty -F "<absolute run_folder>/commit-message-<repo_id>.txt"' in s2
    assert "SKIP_VERSION_SYNC=1 git -C" in s2
    assert "Never chain the commit and the push in one command" in s2


def test_push_requires_closure_commit():
    s3 = section(COMMIT.read_text(encoding="utf-8"), "#### Path A", "\n#### Path B")
    assert s3.index("FAD-Ticket-Closure: <ticket_key>") < s3.index("git push origin")
    assert "do not push" in s3 and "commit_failed" in s3


def test_single_jira_read_before_first_comment():
    t = COMMIT.read_text(encoding="utf-8")
    s4 = section(t, "### Step 4", "\n### Step 5")
    assert s4.index("mcp__Atlassian__getJiraIssue") < s4.index("mcp__Atlassian__addCommentToJiraIssue")
    assert "`jira_status_before`" in s4 and "`unknown`" in s4
    assert "`jira_status_before`" in section(t, "### Step 5 ", "\n### Step 5.5")


def test_phase_done_commands():
    assert '--phase commit --jira-status-before "$(cat "<run_folder>/jira-status-before.txt")"' in COMMIT.read_text(encoding="utf-8")
    for f in (COMMIT, CREATE_PR):
        assert "phase_unverified" in f.read_text(encoding="utf-8")


def test_commit_failed_stops_every_path_before_step_4():
    t = COMMIT.read_text(encoding="utf-8")
    s3 = section(t, "### Step 3", "\n#### Path A")
    assert "`commit_failed`" in s3
    assert "Do not run Steps 4 to 7" in s3


def test_paths_b_and_d_continue_only_without_commit_failed():
    t = COMMIT.read_text(encoding="utf-8")
    assert "If no repo has `commit_failed`" in section(t, "#### Path B", "\n#### Path C")
    assert "If no repo has `commit_failed`" in section(t, "#### Path D", "\n### Step 4")
