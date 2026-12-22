# Phase 7.3.13 — Group D: Project & User Ownership Consistency Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — zero schema/migration changes required)

---

## 1. Files Created / Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| [guards.py](file:///d:/Makerspace-Capstone/backend/app/services/guards.py) | Created | Centralized `require_active_user()` (**X17** — distinguishes missing vs. inactive, supports `allow_system_user_id`) and `require_open_project()` (**X16**). |
| [projects.py](file:///d:/Makerspace-Capstone/backend/app/services/projects.py) | Created | `ProjectService` (`create_project`, `transfer_lead`, `add_member`, `add_planned_resource`, `complete_project`, `cancel_project`). |
| [categories.py](file:///d:/Makerspace-Capstone/backend/app/services/categories.py) | Created | `CategoryService.set_parent()` preventing direct and multi-hop category cycles (**X20**). |
| [requests.py](file:///d:/Makerspace-Capstone/backend/app/services/requests.py) | Modified | Reuses `require_active_user()` and guards `approve_request_item()` with `require_open_project()` when `project_id` is set. |
| [allocations.py](file:///d:/Makerspace-Capstone/backend/app/services/allocations.py) | Modified | Reuses `require_active_user()` and guards request-backed and direct allocations with `require_open_project()`. |
| [returns.py](file:///d:/Makerspace-Capstone/backend/app/services/returns.py) | Modified | Reuses centralized `require_active_user()`. |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exports `CategoryService`, `ProjectService`, `require_active_user`, and `require_open_project`. |
| [test_group_d_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_group_d_services.py) | Created | 3 unit test functions covering `require_active_user`, `require_open_project`, and `ProjectService` input guards. |
| [test_postgres_group_d_services.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_d_services.py) | Created | 5 PostgreSQL runtime tests including concurrent two-session project lead transfer (`ThreadPoolExecutor`). |

---

## 2. Implementation Details

- **X7 — Project lead & active membership consistency (`ProjectService`):**
  - `create_project()` creates the `Project` row and matching active `ProjectMember(role='lead', is_active=True)` atomically inside the caller's transaction.
  - `transfer_lead()` locks the `Project` row and all active `ProjectMember` rows (`FOR UPDATE`), closes the old lead membership (and any existing active row for the incoming lead) with `is_active=False, left_at=now` to preserve history, updates `projects.lead_id`, and inserts the new active `lead` membership.
  - `add_member(..., role='lead')` is rejected to prevent bypassing `transfer_lead()`.
- **X16 — Terminal project lifecycle guards:**
  - `require_open_project()` blocks `completed`/`cancelled` projects on `add_member`, `add_planned_resource`, `transfer_lead`, `RequestService.approve_request_item`, `AllocationService.checkout_request_item`, and `AllocationService.create_direct_allocation`.
  - `complete_project()` verifies zero `active`/`partially_returned` allocations and zero `approved`/`checked_in` bookings before setting `status = 'completed'` and `completed_at`.
- **X17 — Centralized active-user guard:**
  - `require_active_user()` raises `NotFoundError` for missing users, `InactiveUserError` for inactive human users, and allows the explicit `allow_system_user_id` exception for background/system operations.
  - Replaced duplicated `_require_active_user()` helpers across Group A services (`requests.py`, `allocations.py`, `returns.py`) without altering Group A behavior.
- **X20 — Multi-hop category cycle prevention:**
  - `CategoryService.set_parent()` locks the target category (`FOR UPDATE`), rejects direct self-parenting (`A → A`), and walks ancestor `parent_id` links upward with a `visited` set to reject 2-hop, 3-hop, and arbitrary cycles.

All services operate in the caller's transaction, call `record_audit_log()` / `emit_notification()` as appropriate, and never commit independently.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 3 new Group D tests) | **79 passed in 3.26s** (76 prior + 3 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration/test_postgres_group_d_services.py` | **5/5 passed in 0.53s** | 0 |
| `tests/integration` (complete suite) | **146 passed in 3.17s** (141 prior + 5 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### New PostgreSQL Tests Added (`test_postgres_group_d_services.py`)
1. `test_project_create_and_lead_transfer_sync_and_history` (X7 — creation, promotion of existing member, history preservation, rejecting `add_member(role='lead')` and same-lead transfer).
2. `test_terminal_project_guards_and_completion_blockers` (X16 — completion blocked by open allocation and approved booking; completed project blocks members, planned resources, and allocations).
3. `test_inactive_human_user_rejected_and_system_exception` (X17 — inactive human rejected; explicit system-user exception permitted).
4. `test_category_cycle_prevention_direct_and_multi_hop` (X20 — rejects `A→A`, `A→B→A`, `A→B→C→A`; allows valid hierarchy).
5. `test_concurrent_project_lead_transfers_keep_single_active_lead` (X7 concurrency — two independent sessions leave exactly 1 active lead matching `projects.lead_id`).

---

## 4. Database Identity, Cleanup & Safety Confirmation

- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker resources, dependencies, DB roles, and Git pushes/merges.
- **Scope boundary:** Stopped after producing the report; did not begin Group B, C, E, or G.
