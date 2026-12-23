# Recovery scenarios — manual procedure

This procedure exercises the `--resume` contract of `fad-next-ticket` under simulated mid-flight failures. The four scenarios are defined in `scenarios.yml`.

## Prerequisites

- `feature/fad-n-repos` (or later) is checked out in the plugin.
- The orchestrator supports the `FAD_TEST_FAIL_AT` env var (added in Task 31).
- Test fixtures exist under `tests/e2e/` for the scenarios you want to run:
  - R-1 requires `multi-backend-fixture/` — not provided by this plan. Mark N/A if absent.
  - R-3, R-4, R-5 use `multi-frontend-fixture/` (created by Task 30).

## Procedure

For each scenario in `scenarios.yml`:

1. Open Claude Code, navigate to the fixture directory:
   ```
   cd tests/e2e/<fixture-dir>/
   ```

2. Set the failure-injection env var. The exact value is in `scenarios.yml.setup.first_run_env.FAD_TEST_FAIL_AT`:
   ```bash
   # bash/zsh
   export FAD_TEST_FAIL_AT="phase-5-backend-tier:api-a"

   # PowerShell
   $env:FAD_TEST_FAIL_AT="phase-5-backend-tier:api-a"
   ```

3. Run the first attempt (it will abort intentionally):
   ```
   /fad-next-ticket --dry-run --ticket <SYNTHETIC-KEY>
   ```

4. Verify the orchestrator aborts with the expected marker line:
   ```
   [TEST] FAD_TEST_FAIL_AT=<value> matched. Aborting after recording state.
   ```
   Exit code should be 99.

5. Inspect `.fad/runs/<KEY>/state.json` and confirm it matches `expected_before_resume` from the scenario.

6. Unset the env var:
   ```bash
   # bash/zsh
   unset FAD_TEST_FAIL_AT

   # PowerShell
   Remove-Item Env:\FAD_TEST_FAIL_AT
   ```

7. Run the resume:
   ```
   /fad-next-ticket --resume
   ```

8. Verify the orchestrator completes (or reaches the next failure point if you chained scenarios).

9. Inspect `state.json` and confirm it matches `expected_after_resume` from the scenario.

10. Record pass/fail in your results doc (suggested format: `tests/recovery/results-<YYYY-MM-DD>.md`).

## Acceptance

All 5 scenarios pass, where "pass" means:
- Final state after resume is indistinguishable from a non-interrupted run.
- Zero re-work: no duplicate Jira transitions, no re-implementation, no re-pushes for already-pushed repos.

## Edge case to verify

Per spec Section 8.5 acceptance criterion: if `state.commits[<repo.id>]: <hash>` is recorded but `git log -E --grep '^FAD-Ticket-Closure: <KEY>$' <base>..HEAD` does not find that hash (corrupted state — e.g., the commit was manually reverted between runs), the resume **aborts with a clear message asking for human intervention** rather than silently overwriting.

To trigger this edge case manually:
1. Run scenario R-4 up through the abort step.
2. In the repo's working tree, run `git reset --soft HEAD~1` to undo the commit recorded in `state.commits["web-a"]` (but leave `state.json` untouched).
3. Resume with `/fad-next-ticket --resume`.
4. The orchestrator must detect the mismatch and abort with: *"state.commits.web-a references hash <X> but git log (-E --grep '^FAD-Ticket-Closure: <KEY>$') does not find it. Manual intervention required."*

## Out of scope

- Performance under recovery (covered separately by Layer 4 testing).
- Recovery during the migration itself (`/fad-migrate-config` crash) — explicitly out of MVP per spec Section 8.7.
