# Phase 7.3.4 — Inventory & Allocation Runtime PostgreSQL Test Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (initial Makerspace V2 schema)
**Test File:** `tests/integration/test_postgres_inventory_allocation_integrity.py`

## 1. Summary

All runtime PostgreSQL 15 integration tests for inventory, pool-level reservations, request reviews, allocations, returns, consumables, and the inventory movement ledger passed cleanly against the isolated `makerspace_v2_test` database.

| Suite | Result |
| --- | --- |
| `tests/integration` (full suite) | **69 passed in 1.21s** (13 booking + 24 foundation + 32 inventory/allocation) |
| `tests/backend` (unit/metadata/DDL) | **66 passed, 1 warning in 1.48s** (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** |
| Leftover rows on `makerspace_v2_test` | **0 rows across all 14 checked tables** |

No models, migrations, services, `.env` files, Docker resources, dependencies, database roles, or Git history were modified. The only test fix required during execution was updating the expected constraint name in Case 27 to match PostgreSQL 15's 63-byte identifier truncation (see Section 4).

## 2. Implemented Tests (`test_postgres_inventory_allocation_integrity.py`)

31 test functions producing **32 executed pytest items** (`test_21` is parametrized for `good` and `lost`):

### Group 1 — Pool Reservations and Reviews (Cases 1–8)
1. `test_01_valid_pool_level_request_and_approval_flow` — Valid pool-level take-away request, item, and approval flow without selecting individual physical assets.
2. `test_02_request_item_rejects_approved_gt_requested` — Rejects `approved_qty > requested_qty` (`23514`).
3. `test_03_request_item_rejects_allocated_plus_released_gt_approved` — Rejects `allocated_qty + released_qty > approved_qty` (`23514`).
4. `test_04_request_item_rejects_duplicate_request_resource` — Rejects duplicate `(request_id, resource_id)` rows (`23505`).
5. `test_05_request_item_rejects_onsite_only_resource` — Rejects `onsite_only` resource in `resource_request_items` (`23514`).
6. `test_06_request_item_integer_vs_fractional_quantity_rules` — Rejects fractional quantities for non-consumables and accepts fractional quantities for consumables.
7. `test_07_request_review_rejects_self_review` — Rejects self-review when reviewer matches request owner (`23514`).
8. `test_08_request_review_rejects_item_from_different_request` — Rejects review referencing a `request_item_id` belonging to a different request (`23503`).

### Group 2 — Allocations (Cases 9–16)
9. `test_09_allocation_request_source_requires_request_item_id` — Rejects `source = 'request'` without `request_item_id` (`23514`).
10. `test_10_allocation_direct_staff_forbids_request_item_id` — Rejects `source = 'direct_staff'` with `request_item_id` populated (`23514`).
11. `test_11_allocation_direct_staff_requires_non_empty_notes` — Rejects `source = 'direct_staff'` with blank/missing reason notes (`23514`).
12. `test_12_allocation_request_backed_rejects_wrong_owner_or_resource` — Rejects request-backed allocation with mismatched `allocated_to` or `resource_id` (`23503`).
13. `test_13_allocation_rejects_onsite_only_resource` — Rejects allocation of an `onsite_only` resource (`23514`).
14. `test_14_double_active_asset_allocation_rejected_until_returned` — Rejects duplicate active allocation of the same serialized asset (`23505`), then allows re-allocation after the first is closed/returned.
15. `test_15_allocation_rejects_returned_plus_lost_gt_allocated` — Rejects `returned_qty + lost_qty > allocated_qty` (`23514`).
16. `test_16_allocation_rejects_duplicate_idempotency_key` — Rejects duplicate `idempotency_key` on `resource_allocations` (`23505`).

### Group 3 — Returns, Consumables, and F2 Characterization (Cases 17–24 + F2)
17. `test_17_return_rejects_mismatched_resource_or_type` — Rejects return referencing wrong `resource_id` or `resource_type` (`23503`).
18. `test_18_return_rejects_mismatched_asset_vs_allocation` — Rejects return with a different non-null `asset_id` than its allocation (`23503`).
19. `test_19_return_rejects_serialized_asset_qty_gt_one` — Rejects `returned_qty != 1` when `asset_id IS NOT NULL` (`23514`).
20. `test_20_consumable_allocation_and_return_reject_serialized_asset` — Rejects serialized `asset_id` for consumable allocations and returns (`23503` / `23514`).
21. `test_21_consumable_return_rejects_non_unused_condition[good]` & `[lost]` — Rejects non-`unused_consumable` return conditions for consumables (`23514`).
22. `test_22_unused_consumable_return_requires_verification_fields` — Rejects `unused_consumable` return missing verification fields (`23514`).
23. `test_23_valid_verified_fractional_unused_consumable_return_accepted` — Accepts valid verified fractional unused consumable return.
24. `test_24_return_rejects_duplicate_idempotency_key` — Rejects duplicate `idempotency_key` on `resource_returns` (`23505`).
- **F2 Characterization:** `test_f2_match_simple_allows_null_asset_return_for_serialized_allocation` — Explicitly demonstrates that PostgreSQL's default `MATCH SIMPLE` behavior on composite FK `fk_returns_allocation_asset` skips validation when `resource_returns.asset_id IS NULL`, allowing an asset-less return row against a serialized allocation.

### Group 4 — Inventory Movement Ledger and F5 Characterization (Cases 25–29 + F5)
25. `test_25_valid_consumable_fractional_issue_and_adjustment_accepted` — Accepts valid fractional `consumable_issue` and `consumable_adjustment` movements.
26. `test_26_inventory_movement_rejects_serialized_asset_qty_gt_one` — Rejects `quantity != 1` for serialized asset movements (`23514`).
27. `test_27_inventory_movement_rejects_reserved_plus_unavailable_gt_on_hand_after` — Rejects `reserved_after + unavailable_after > on_hand_after` (`23514`, truncated constraint `ck_inventory_movements_snapshot_reserved_plus_unavailab_65d3`).
28. `test_28_inventory_movement_rejects_half_populated_reference_pair` — Rejects half-populated `(reference_type, reference_id)` (`23514`).
29. `test_29_inventory_movement_rejects_blank_reason` — Rejects blank/whitespace-only movement reason (`23514`).
- **F5 Characterization:** `test_f5_logically_incorrect_snapshot_delta_accepted_by_db` — Explicitly demonstrates that PostgreSQL CHECK constraints enforce snapshot non-negativity, `reserved + unavailable <= on_hand`, non-zero change, and integer rules for non-consumables, **not** mathematical delta equivalence (`after - before == ±quantity`).

## 3. Known Database Limitations Characterized

| Finding | Behavior Observed in PostgreSQL 15 | Required Service-Layer Control |
| --- | --- | --- |
| **F2 (`MATCH SIMPLE`)** | `fk_returns_allocation_asset` skips the FK check when `resource_returns.asset_id IS NULL`. | Return service must reject asset-less returns whenever the parent `resource_allocations.asset_id IS NOT NULL`. |
| **F4 (Lost-item accounting)** | `resource_returns.returned_qty` carries the lost count when `return_condition = 'lost'`. | Return service must increment `resource_allocations.lost_qty` (not `returned_qty`) and must not restore `resources.on_hand_qty`. |
| **F5 (Snapshot delta math)** | Database accepts logically inconsistent `before`/`after` deltas as long as snapshot invariants hold and at least one counter changes. | Inventory ledger service must compute and persist `*_after` snapshots atomically from locked `resources` rows inside the same transaction. |

## 4. PostgreSQL 63-Byte Identifier Truncation Notes

PostgreSQL 15 truncates constraint names exceeding 63 bytes via SQLAlchemy's deterministic hash suffix:

- `ck_inventory_movements_snapshot_reserved_plus_unavailable_le_on_hand` (68 chars) → **`ck_inventory_movements_snapshot_reserved_plus_unavailab_65d3`** (verified in Case 27).
- `ck_inventory_movements_consumable_movement_requires_consumable_type` (68 chars) → **`ck_inventory_movements_consumable_movement_requires_con_95df`** (previously verified in foundation suite).

No schema or migration changes were made.

## 5. Deferred Service-Layer Responsibilities (Not Yet Tested)

- Concurrent stock and allocation safety (`SELECT ... FOR UPDATE` row locking and race-condition tests).
- Cross-row return aggregation (`SUM(resource_returns.returned_qty)` vs `resource_allocations.allocated_qty`).
- **F4** lost-item accounting transitions (`lost` → `lost_qty`, no restock).
- **F6** copying `project_id` on request-backed allocations from the parent `resource_requests` row.
- **F7** append-only database role privileges restricting `UPDATE`/`DELETE` on `inventory_movements` and `audit_logs`.
- Automated reservation expiry (48-hour default) and booking no-show sweeps (15-minute grace period).

## 6. Post-Test Cleanup Verification

Read-only count verification on `makerspace_v2_test` (`makerspace_v2_test_user`) confirmed **0 rows** remain in:
`resource_requests`, `resource_request_items`, `request_reviews`, `resource_allocations`, `resource_returns`, `inventory_movements`, `machine_bookings`, `booking_extensions`, `booking_events`, `users`, `resources`, `resource_assets`, `categories`, and `projects`.
