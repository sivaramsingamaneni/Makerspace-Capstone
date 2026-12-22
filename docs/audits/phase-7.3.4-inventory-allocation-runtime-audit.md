# Phase 7.3.4 — Inventory & Allocation Runtime Integrity Audit

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Scope:** Read-only audit of `catalog.py`, `inventory.py`, `requests.py`, `bookings.py`, migration `b6da89723292`, and existing `tests/integration/` tests prior to implementing runtime inventory & allocation PostgreSQL integration tests on `makerspace_v2_test`.  
**No models, migrations, databases, Docker resources, `.env`, dependencies, or Git state were modified.**

---

## 1. Existing Schema & Model Structure

| Table | Model | Key Role |
| :--- | :--- | :--- |
| `resources` | `Resource` ([catalog.py](file:///d:/Makerspace-Capstone/backend/app/models/catalog.py)) | Single authoritative source of truth for current aggregate counters (`on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, `low_stock_threshold`). All `NUMERIC(14,3)`. |
| `resource_assets` | `ResourceAsset` ([catalog.py](file:///d:/Makerspace-Capstone/backend/app/models/catalog.py)) | Individually tracked serialized physical units (`asset` or `reusable_tool` only). FK-locked to `(resource_id, resource_type, usage_mode)`. |
| `resource_requests` | `ResourceRequest` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Take-away request header (`requester_id`, optional `project_id`, status, `needed_from`/`needed_until`). |
| `resource_request_items` | `ResourceRequestItem` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Pool-level reservation line items (`requested_qty`, `approved_qty`, `allocated_qty`, `released_qty`, `reservation_expires_at`, `expired_at`). |
| `request_reviews` | `RequestReview` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Append-only review/approval decisions; DB-blocked self-review (`reviewer_id <> requester_id`). |
| `resource_allocations` | `ResourceAllocation` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Checkout/issue records (`allocation_source`: `'request'` \| `'direct_staff'`; optional `request_item_id`, `project_id`, `asset_id`; `allocated_qty`, `returned_qty`, `lost_qty`; optional unique `idempotency_key`). |
| `resource_returns` | `ResourceReturn` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Partial/full return records (`allocation_id`, `resource_id`, `resource_type`, optional `asset_id`, `returned_qty`, `return_condition`, `verified_unopened`/`verified_by`/`verified_at`, optional unique `idempotency_key`). |
| `inventory_movements` | `InventoryMovement` ([inventory.py](file:///d:/Makerspace-Capstone/backend/app/models/inventory.py)) | Append-only movement ledger with positive `quantity`, 8 `*_before`/`*_after` counter snapshots, `actor_id` (`NOT NULL`), non-empty `reason`, optional paired `(reference_type, reference_id)`, optional unique `idempotency_key`. |
| `machine_bookings` | `MachineBooking` ([bookings.py](file:///d:/Makerspace-Capstone/backend/app/models/bookings.py)) | Separate onsite booking workflow (`excl_no_overlapping_active_bookings`). Never touches `resources` counters or `inventory_movements`. |

---

## 2. PostgreSQL-Enforced Constraints (Verified in Migration `b6da89723292`)

### A. Resource Quantity Management (`resources`)
- `ck_resources_on_hand_qty_non_negative`, `reserved_qty_non_negative`, `allocated_qty_non_negative`, `unavailable_qty_non_negative`, `low_stock_threshold_non_negative`
- `ck_resources_reserved_plus_unavailable_le_on_hand`: `reserved_qty + unavailable_qty <= on_hand_qty`
- `ck_resources_valid_resource_type`: `'asset'`, `'reusable_tool'`, `'consumable'`
- `ck_resources_valid_usage_mode`: `'take_away'`, `'onsite_only'`, `'both'`
- `ck_resources_consumable_take_away_only`: `resource_type <> 'consumable' OR usage_mode = 'take_away'`
- `ck_resources_non_consumable_integer_qty`: `trunc(...)` check on all 5 quantity columns when `resource_type <> 'consumable'`
- `uq_resources_id_resource_type`, `uq_resources_id_type_usage`, `uq_resources_sku`

### B. Pool-Level Reservations (`resource_request_items`, `request_reviews`)
- Composite FKs:
  - `fk_request_items_request_requester`: `(request_id, requester_id) → resource_requests(id, requester_id)` (`RESTRICT`)
  - `fk_request_items_resource_type` & `fk_request_items_resource_type_usage` (`RESTRICT`)
- `ck_resource_request_items_take_away_usage_mode_only`: `usage_mode IN ('take_away', 'both')`
- `requested_qty > 0`, `approved_qty >= 0`, `allocated_qty >= 0`, `released_qty >= 0`
- `approved_qty <= requested_qty`, `allocated_qty + released_qty <= approved_qty`
- `non_consumable_integer_qty` on all 4 quantity columns
- `uq_request_items_request_resource` (`UNIQUE (request_id, resource_id)`)
- `ix_resource_request_items_active_expiry` (partial index on `reservation_expires_at` for active reserved statuses)
- `request_reviews`: `fk_request_reviews_request_requester`, `fk_request_reviews_item_request`, `ck_request_reviews_no_self_review` (`reviewer_id <> requester_id`)

### C. Checkout & Allocation (`resource_allocations`)
- Composite FKs (all `RESTRICT`):
  - `fk_allocations_request_item_res_type_owner`: `(request_item_id, resource_id, resource_type, allocated_to) → resource_request_items(id, resource_id, resource_type, requester_id)`
  - `fk_allocations_resource_type`, `fk_allocations_resource_type_usage`
  - `fk_allocations_asset_resource`: `(asset_id, resource_id) → resource_assets(id, resource_id)`
- `source_matches_request_item`: `request` requires `request_item_id IS NOT NULL`; `direct_staff` requires `request_item_id IS NULL`
- `direct_staff_requires_reason`: `direct_staff` requires non-empty `notes`
- `take_away_usage_mode_only`: `usage_mode IN ('take_away', 'both')`
- `consumable_no_serialized_asset`: `resource_type <> 'consumable' OR asset_id IS NULL`
- `serialized_asset_qty_one`: `asset_id IS NULL OR allocated_qty = 1`
- `allocated_qty > 0`, `returned_qty >= 0`, `lost_qty >= 0`, `returned_qty + lost_qty <= allocated_qty`
- `non_consumable_integer_qty` on `allocated_qty`, `returned_qty`, `lost_qty`
- Partial unique index `uq_active_asset_allocation`: `(asset_id) WHERE asset_id IS NOT NULL AND status IN ('active', 'partially_returned')`
- `uq_resource_allocations_idempotency_key` (nullable `UNIQUE`)

### D. Returns (`resource_returns`)
- Composite FKs (all `RESTRICT`):
  - `fk_returns_allocation_res_type`: `(allocation_id, resource_id, resource_type) → resource_allocations(id, resource_id, resource_type)`
  - `fk_returns_allocation_asset`: `(allocation_id, asset_id) → resource_allocations(id, asset_id)`
  - `fk_returns_asset_resource`: `(asset_id, resource_id) → resource_assets(id, resource_id)`
- `returned_qty > 0`, `serialized_asset_qty_one`, `non_consumable_integer_qty`
- `consumable_no_serialized_asset`: `resource_type <> 'consumable' OR asset_id IS NULL`
- `consumable_unused_return_only`: `resource_type <> 'consumable' OR return_condition = 'unused_consumable'`
- `unused_consumable_requires_verification`: requires `verified_unopened = TRUE`, `verified_by IS NOT NULL`, `verified_at IS NOT NULL`
- `uq_resource_returns_idempotency_key` (nullable `UNIQUE`)

### E. Inventory Movement Ledger (`inventory_movements`)
- 13 explicit movement types (`ck_inventory_movements_valid_movement_type`)
- `ck_inventory_movements_consumable_movement_requires_con_95df` *(PostgreSQL 63-byte truncated name of `consumable_movement_requires_consumable_type`)*
- `quantity > 0`, `consumable_no_serialized_asset`, `serialized_asset_qty_one`
- Non-negative before/after snapshots for all 4 counters
- `snapshot_reserved_plus_unavailable_le_on_hand` on both `before` and `after`
- `at_least_one_counter_changed` (no-op rows rejected)
- `non_consumable_integer_qty` on `quantity` and all 8 snapshot columns
- `reason_non_empty`, `reference_pair_consistency`, `uq_inventory_movements_idempotency_key`

---

## 3. Findings & Risk Classification

| ID | Severity | Area | Finding / Scenario | Owner |
| :--- | :--- | :--- | :--- | :--- |
| **F1** | **High** | Cross-table consistency | PostgreSQL does **not** automatically synchronize `resources.*_qty` with `resource_request_items`, `resource_allocations`, `resource_returns`, or `inventory_movements`. Concurrent writes without `SELECT ... FOR UPDATE` on `resources` can lose updates or drift counters. | **Service layer** (`FOR UPDATE` in deterministic ascending `resource_id` order) |
| **F2** | **High** | `MATCH SIMPLE` on `resource_returns.asset_id` | Because `asset_id` is nullable, PostgreSQL skips `fk_returns_allocation_asset` when `asset_id IS NULL`. An asset-less return row could be inserted for a serialized allocation unless blocked in service logic. | **Service layer** (validate `allocation.asset_id is None` when return `asset_id is None`) |
| **F3** | **High** | `SUM(resource_returns.returned_qty)` vs. `resource_allocations` | PostgreSQL enforces `returned_qty + lost_qty <= allocated_qty` on `resource_allocations`, **not** against the sum of rows in `resource_returns`. Two concurrent partial returns without locking `resource_allocations` could insert excessive return rows. | **Service layer** (`FOR UPDATE` on `resource_allocations` + update counters atomically) |
| **F4** | **Medium** | `return_condition = 'lost'` vs. `returned_qty` | `resource_returns` uses `returned_qty` for lost quantities too. Incrementing `allocation.returned_qty` instead of `allocation.lost_qty` (or restoring `resources.on_hand_qty`) would corrupt inventory. | **Service layer** + reconciliation tests |
| **F5** | **Medium** | Snapshot delta vs. `quantity` | `inventory_movements` verifies non-negativity, non-zero change, and `reserved + unavailable <= on_hand`, **not** that `after - before == ±quantity` for each movement variant. | **Service layer** (single centralized `apply_movement()` helper) |
| **F6** | **Medium** | `request`-backed `allocation.project_id` | `resource_allocations.project_id` is not FK-locked to `resource_requests.project_id`. Service logic must copy `request.project_id` during checkout. | **Service layer** |
| **F7** | **Medium** | Append-only ledger privilege enforcement | `inventory_movements`, `audit_logs`, and `request_reviews` lack `updated_at`, but the current DB role still has `UPDATE`/`DELETE` rights until restricted runtime roles are provisioned in a later phase. | **Ops / DB role phase** |
| **F8** | **Low** | PostgreSQL 63-byte constraint name truncation | `ck_inventory_movements_consumable_movement_requires_consumable_type` is stored as `ck_inventory_movements_consumable_movement_requires_con_95df` in PostgreSQL 15. Tests and error parsers must match the actual DB name. | **Awareness / test helper** |
| **F9** | **Low** | Unchecked `resource_assets.status` vs. `resources` counters | Pool-level approvals keep `resource_assets.status = 'available'` while incrementing `resources.reserved_qty`; reconciliation assertions must use `COUNT(status='reserved') <= reserved_qty` (not strict `=`). | **Reconciliation tests & service layer** |
| **F10** | **Low** | `resource_allocations.idempotency_key` scope | Uniqueness is table-wide, so service callers must prefix keys by operation type. | **Service convention** |

---

## 4. Behaviours Requiring Transactional Service Logic

1. **Pool-level approval (`resource_request_items`):** Lock `resources` (`FOR UPDATE`, ordered by `id ASC`) and `resource_request_items`; verify `available_qty >= approve_qty` and `approved_qty + approve_qty <= requested_qty`; increment `resources.reserved_qty` (leaving `on_hand_qty` unchanged); insert `request_reviews`, `inventory_movements` (`pool_reservation`), `audit_logs`, and `notifications` atomically.
2. **48h reservation expiry:** `FOR UPDATE SKIP LOCKED` sweep using the inactive non-loginable `system` user as `actor_id`; decrement `resources.reserved_qty`, increment `released_qty`, set `expired_at`, emit `reservation_release`.
3. **Take-away checkout (request-backed & `direct_staff`):** Lock `resources`, `resource_request_items` (if request-backed), and `resource_assets` (if serialized); decrement `reserved_qty` (request-backed only), decrement `on_hand_qty`, increment `allocated_qty` (non-consumables only), mark serialized `resource_assets.status = 'allocated'`, emit `checkout_allocation` or `consumable_issue`.
4. **Partial/full return:** Lock `resource_allocations`, `resources`, and `resource_assets` (if serialized); reject asset-less returns for serialized allocations; enforce `return_qty <= allocated_qty - returned_qty - lost_qty`; increment `returned_qty` or `lost_qty` (for `'lost'`); update counters and asset status; emit `physical_return`, `damage_mark_unavailable`, or `loss_write_off`.
5. **Concurrent booking / maintenance / checkout interactions:** Always lock `resource_assets` (`FOR UPDATE`) to serialize cross-table checks.

---

## 5. Proposed Runtime Integration Test Cases (for `tests/integration/test_postgres_inventory_allocation_integrity.py`)

### Group 1 — Pool-Level Reservations & Reviews (`resource_requests`, `resource_request_items`, `request_reviews`)
1. Valid pool-level request + item approval flow (without assigning `resource_assets`).
2. `approved_qty > requested_qty` rejected (`23514`, `ck_resource_request_items_approved_le_requested`).
3. `allocated_qty + released_qty > approved_qty` rejected (`23514`, `ck_resource_request_items_allocated_plus_released_le_approved`).
4. Duplicate `(request_id, resource_id)` rejected (`23505`, `uq_request_items_request_resource`).
5. `onsite_only` resource rejected on `resource_request_items` (`23514`, `ck_resource_request_items_take_away_usage_mode_only`).
6. Fractional qty rejected for `asset`/`reusable_tool` request items; fractional qty accepted for `consumable`.
7. Self-review blocked on `request_reviews` (`23514`, `ck_request_reviews_no_self_review`).
8. `request_reviews.request_item_id` belonging to a different `request_id` rejected (`23503`, `fk_request_reviews_item_request`).

### Group 2 — Allocations (`resource_allocations`)
9. `allocation_source = 'request'` with `request_item_id = NULL` rejected (`23514`, `ck_resource_allocations_source_matches_request_item`).
10. `allocation_source = 'direct_staff'` with non-null `request_item_id` rejected (`23514`).
11. `direct_staff` with blank/missing `notes` rejected (`23514`, `ck_resource_allocations_direct_staff_requires_reason`).
12. `request`-backed allocation with mismatched `allocated_to != requester_id` or mismatched `resource_id` rejected (`23503`, `fk_allocations_request_item_res_type_owner`).
13. `onsite_only` resource rejected on `resource_allocations` (`23514`, `ck_resource_allocations_take_away_usage_mode_only`).
14. Double active allocation of the same `asset_id` rejected (`23505`, `uq_active_asset_allocation`); allowed once first allocation reaches `'returned'`.
15. `returned_qty + lost_qty > allocated_qty` rejected (`23514`, `ck_resource_allocations_returned_plus_lost_le_allocated`).
16. Duplicate `idempotency_key` on `resource_allocations` rejected (`23505`, `uq_resource_allocations_idempotency_key`).

### Group 3 — Returns & Consumables (`resource_returns`)
17. Return with mismatched `resource_id`/`resource_type` vs. allocation rejected (`23503`, `fk_returns_allocation_res_type`).
18. Return with mismatched `asset_id` vs. allocation's `asset_id` rejected (`23503`, `fk_returns_allocation_asset`).
19. Return with `asset_id IS NOT NULL` and `returned_qty > 1` rejected (`23514`, `ck_resource_returns_serialized_asset_qty_one`).
20. Consumable allocation and return with `asset_id IS NOT NULL` rejected (`23514`, `consumable_no_serialized_asset`).
21. Consumable return with `return_condition = 'good'` or `'lost'` rejected (`23514`, `ck_resource_returns_consumable_unused_return_only`).
22. `unused_consumable` return missing `verified_unopened = TRUE`, `verified_by`, or `verified_at` rejected (`23514`, `ck_resource_returns_unused_consumable_requires_verification`).
23. Valid verified fractional `unused_consumable` return accepted.
24. Duplicate `idempotency_key` on `resource_returns` rejected (`23505`).

### Group 4 — Inventory Movement Ledger (`inventory_movements`)
25. Valid consumable fractional `consumable_issue` and `consumable_adjustment` movements accepted (`asset_id IS NULL`).
26. `asset_id IS NOT NULL` with `quantity > 1` rejected (`23514`, `ck_inventory_movements_serialized_asset_qty_one`).
27. `reserved_after + unavailable_after > on_hand_after` rejected (`23514`, `ck_inventory_movements_snapshot_reserved_plus_unavailable_le_on_hand`).
28. Half-populated `(reference_type, reference_id)` rejected (`23514`, `ck_inventory_movements_reference_pair_consistency`).
29. Blank/whitespace `reason` rejected (`23514`, `ck_inventory_movements_reason_non_empty`).

---

## 6. Recommended Test Implementation Order

1. Group 1 (pool-level reservations & review integrity)
2. Group 2 (allocation source, ownership, double-allocation, idempotency)
3. Group 3 (returns, exact asset match, verified consumable returns)
4. Group 4 (inventory ledger snapshot & consumable rules)
5. *(Separate later phase)* Multi-connection concurrency tests (`SELECT ... FOR UPDATE`, concurrent booking approvals, concurrent partial returns) once transactional service functions exist.

---

## 7. Summary

The database schema in `b6da89723292` cleanly enforces all single-row invariants, composite FK consistency, pool-level reservation boundaries, and serialized vs. consumable separation. No schema changes are required before implementing the Phase 7.3.5 runtime integration tests against `makerspace_v2_test`. All cross-table counter synchronization, `MATCH SIMPLE` null checks, and concurrent locking belong in the upcoming service layer.
