# Synthetic Plan — Touches web-a and web-b

> Used by E2E-3 to verify Phase 6 (frontend tier loop) handles 2+ frontends correctly.

**Goal:** Modify both frontends to demonstrate the tier loop's parallel-by-declaration-order behavior.

**Architecture:** Trivial — one task per repo, no inter-repo dependencies.

**Tech Stack:** React+Vite (web-a) and Angular (web-b).

---

## Dependency Map

| Task | Depends On | Level |
|---|---|---|
| Task 1: Modify web-a | none | 0 |
| Task 2: Modify web-b | none | 0 |

**Parallel groups:**
- **Level 0 (parallel):** Task 1, Task 2

---

### Task 1: Modify web-a

**Depends on:** none
**Level:** 0
**Files:**
- Modify: `fake-project/web-a/src/App.tsx:10-15`

(Synthetic — the actual edit is irrelevant; what we verify is that the orchestrator dispatches an implementer for this repo in Phase 6 frontend tier.)

### Task 2: Modify web-b

**Depends on:** none
**Level:** 0
**Files:**
- Modify: `fake-project/web-b/src/app/app.component.ts:1-20`

(Synthetic — same note.)
