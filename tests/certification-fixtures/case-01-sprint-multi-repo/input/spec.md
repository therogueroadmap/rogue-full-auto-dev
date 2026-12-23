# Sprint SP-1 — Payments MVP

## PROJ-10: Create payments table migration

### Acceptance Criteria
- AC1: A Flyway migration script `V1__create_payments_table.sql` exists under `resources/db/migration/`.
- AC2: The `payments` table has columns: `id` (BIGINT PK auto-increment), `amount` (DECIMAL 15,2 NOT NULL), `currency` (VARCHAR 3 NOT NULL), `status` (VARCHAR 20 NOT NULL DEFAULT 'PENDING'), `created_at` (TIMESTAMP NOT NULL).
- AC3: Running `mvn flyway:migrate` on a clean schema creates the table without errors.

## PROJ-11: REST endpoint POST /payments

### Acceptance Criteria
- AC1: `POST /payments` with a valid `{ amount, currency }` body returns `201 Created` with the persisted payment object including `id` and `status: PENDING`.
- AC2: Missing required fields returns `400 Bad Request` with a validation error body.
- AC3: The endpoint is covered by an integration test that rolls back after each test method.

## PROJ-12: Flutter payments screen

### Acceptance Criteria
- AC1: The payments screen is reachable from the home screen via the "Make a Payment" button.
- AC2: Filling in amount and currency and tapping "Send" calls `POST /payments` and navigates to a confirmation screen on success.
- AC3: A network error displays an error snackbar; the form remains intact.
