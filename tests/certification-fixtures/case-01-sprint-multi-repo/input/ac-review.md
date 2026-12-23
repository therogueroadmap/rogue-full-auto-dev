# AC Review — Sprint SP-1

## PROJ-10
- AC1: PASS — `V1__create_payments_table.sql` present in `resources/db/migration/`.
- AC2: PASS — all required columns found in migration script.
- AC3: PASS — CI pipeline ran `mvn flyway:migrate` clean.

## PROJ-11
- AC1: PASS — endpoint returns 201 with persisted object.
- AC2: PASS — 400 validation error confirmed via unit test.
- AC3: PASS — integration test uses `@Transactional` rollback.

## PROJ-12
- AC1: PASS — navigation from home confirmed in manual smoke.
- AC2: PASS — POST called and confirmation screen reached.
- AC3: PASS — error snackbar shown on mocked network failure.
