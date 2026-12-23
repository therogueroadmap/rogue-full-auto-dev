# PROJ-40: Add pagination to GET /payments

## Acceptance Criteria
- AC1: `GET /payments?page=0&size=20` returns a paginated response with `content`, `totalElements`, `totalPages`, and `number` fields.
- AC2: Default page size is 20; maximum enforced is 100 (requests above 100 clamp to 100).
- AC3: Response time for a 10k-row table stays under 200ms (covered by existing benchmark suite).
