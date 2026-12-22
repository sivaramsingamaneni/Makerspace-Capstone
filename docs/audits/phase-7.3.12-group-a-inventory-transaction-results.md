# Phase 7.3.12 — Group A: Inventory & Allocation Transaction Integrity Results

**Date:** 2026-12-22
**Branch:** `develop`
**Priority:** P0
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — zero schema/migration changes required)

---

## 1. Files Created / Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| [errors.py](file:///d:/Makerspace-Capstone/backend/app/services/errors.py) | Created | Domain exception hierarchy (`ServiceError`, `NotFoundError`, `ValidationError`, `InactiveUserError`, `ConflictError`, `InsufficientStockError`, `DuplicateOperationError`). |
| [inventory.py](file:///d:/Makerspace-Capstone/backend/app/services/inventory.py) | Created | `InventoryService.apply_movement()`, `lock_resources()` (deterministic ascending ID order), `available_quantity()`, `format_idempotency_key()`. |
| [requests.py](file:///d:/Makerspace-Capstone/backend/app/services/requests.py) | Created | `RequestService.approve_request_item()` (pool-level reservation + 48h default expiry) and `expire_due_reservations()` (`FOR UPDATE SKIP LOCKED`). |
| [allocations.py](file:///d:/Makerspace-Capstone/backend/app/services/allocations.py) | Created | `AllocationService.checkout_request_item()` (copies `request.project_id`) and `create_direct_allocation()`. |
| [returns.py](file:///d:/Makerspace-Capstone/backend/app/services/returns.py) | Created | `ReturnService.record_return()` (serialized `asset_id` guard, partial returns, damaged handling, `lost` → `lost_qty` routing). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exports all Group A services, helpers, and domain exceptions. |
| [test_group_a_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_group_a_services.py) | Created | 3 focused unit test functions covering validation, idempotency prefixing, counter bounds, and no-auto-commit behavior. |
| [test_postgres_group_a_services.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_a_services.py) | Created | 7 PostgreSQL runtime tests including **3 true two-session concurrency tests** using `ThreadPoolExecutor(max_workers=2)`. |

---

## 2. Service Architecture & Locking Strategy

All services use the caller's SQLAlchemy `Session`, call `record_audit_log()` and `emit_notification()` within the **same transaction**, **never commit independently**, and **never swallow exceptions**.

| Service | Lock Order (`SELECT ... FOR UPDATE`) | Key Integrity Rules Enforced |
| :--- | :--- | :--- |
| **`InventoryService`** | `resources` (`ORDER BY id ASC`) | Validates movement type, positive qty, non-empty reason, consumable/integer rules, paired references, operation-prefixed `idempotency_key`, non-negative counters, `reserved + unavailable <= on_hand`, non-zero change, exact before/after snapshots (**X1**, **X12**, **F10**). |
| **`RequestService`** | `resource_request_items` → `resources` (`ORDER BY id ASC`) | Blocks inactive reviewer & self-review; enforces `available_qty >= approve_qty`; updates `approved_qty`, `reserved_qty`, 48h `reservation_expires_at`, `RequestReview`, `pool_reservation` movement, audit log & notification. Expiry sweep uses `FOR UPDATE SKIP LOCKED` with `system_actor_id` (**X1**). |
| **`AllocationService`** | `resource_request_items` → `resources` → `resource_assets` | Blocks inactive staff/recipient, `onsite_only` resources, duplicate idempotency keys (prefixed `checkout_request:` / `checkout_direct:`), double active asset allocations, and excessive checkout qty. Unconditionally copies `request.project_id` (**X10**, **X17**, **F10**). |
| **`ReturnService`** | `resource_allocations` → `resources` → `resource_assets` | Blocks asset-less returns for serialized allocations (**X2a / F2**), cross-checks `remaining` against both allocation counters and `SUM(resource_returns.returned_qty)` (**X2b / F3**), enforces verified unopened consumables, never marks damaged assets `available`. |

### Lost-Item Accounting Verification (**P0 / X11 / F4**)
When `return_condition = 'lost'`:
- Increments `resource_allocations.lost_qty` (does **NOT** increment `returned_qty`).
- Leaves `resources.on_hand_qty` unchanged (does **NOT** restore stock or increase available quantity).
- Decrements `resources.allocated_qty`.
- Transitions serialized `resource_assets.status` to `'lost'`.
- Emits `InventoryMovement` with `movement_type = 'loss_write_off'`.
- Verified in `test_returns_normal_partial_excessive_damaged_and_lost_routing`.

---

## 3. True Two-Session Concurrency Test Results

All three concurrency tests used two independent SQLAlchemy `Session(pg_engine)` connections inside `ThreadPoolExecutor(max_workers=2)` on `makerspace_v2_test`, with unconditional fixture cleanup in `finally`:

| Test | Scenario | Result | Final DB State |
| :--- | :--- | :--- | :--- |
| `test_concurrent_reservations_cannot_over_reserve` | 2 sessions compete to approve 1 unit each when `on_hand_qty = 1`. | `["ok", "rejected"]` | `on_hand_qty = 1`, `reserved_qty = 1` |
| `test_concurrent_direct_allocations_same_asset_only_one_succeeds` | 2 sessions compete to allocate the same serialized asset. | `["ok", "rejected"]` | `on_hand_qty = 0`, `allocated_qty = 1`, `asset.status = 'allocated'` |
| `test_concurrent_returns_cannot_exceed_allocated_qty` | 2 sessions compete to return 1 unit each on a 1-unit allocation. | `["ok", "rejected"]` | `returned_qty = 1`, `status = 'returned'`, `on_hand_qty = 2`, `allocated_qty = 0` |

---

## 4. Complete Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 3 new Group A test modules) | **76 passed in 1.70s** (73 prior + 3 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration/test_postgres_group_a_services.py` | **7/7 passed in 0.74s** | 0 |
| `tests/integration` (complete suite) | **141 passed in 2.93s** (134 prior + 7 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### Database Identity & Safety Confirmation
- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker resources, dependencies, DB roles, and Git pushes/merges.

---

## 5. Deferred Scenarios (Out of Scope for Group A)

- Group B: Booking & maintenance conflict prevention (`X3`, `X4a`, `X4b`, `M8`).
- Group C: Damage report & post-maintenance inspection state guards (`X5`, `X6`, `X13`, `M6`).
- Group D: Project lifecycle, lead sync, and category cycle guards (`X7`, `X16`, `X20`).
- Group E: Least-privilege runtime DB role blocking `UPDATE`/`DELETE` on `audit_logs`/`inventory_movements` (`X8`).
- Remaining Group F: Audit payload allowlist, canonical notification enums, and polymorphic reference existence validation (`X14a`, `X14b`, `X15`, `N6`).
- Group G: Optional schema cleanup migration (`X18`, `X19`, `X23`).
- Note: `RequestService.approve_request_item` and `AllocationService` do not yet enforce terminal project write guards (`X16`) — deferred to Group D.
