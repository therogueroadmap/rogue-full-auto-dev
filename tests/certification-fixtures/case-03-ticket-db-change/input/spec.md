# PROJ-30: Add refund_reason column to payments table

## Acceptance Criteria
- AC1: A Flyway migration `V2__add_refund_reason_to_payments.sql` adds a nullable `refund_reason` VARCHAR(255) column to the `payments` table.
- AC2: The `Payment` entity has a `refundReason` field annotated with `@Column(nullable = true)`.
- AC3: `PATCH /payments/{id}/refund` accepts an optional `reason` field and persists it.
- AC4: Existing rows without a refund reason have NULL in the new column (no data loss on migration).
