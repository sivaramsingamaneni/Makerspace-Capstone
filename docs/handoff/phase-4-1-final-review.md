# Makerspace V2 — Step 40.12.1: Phase 4.1 Final Review (READ-ONLY)

**Mode:** Strictly read-only review. No source edits, migrations, DB writes, permission syncs, frontend changes, commits, pushes, merges, or branch switches performed.  
**Branch:** `feature/phase-4-inventory-backend` (uncommitted Phase 4.1 implementation on top of `b722b1538010eab44d2f9e7046784e1436a6a437`).  
**Prior verification baseline (from Step 40.12):** Ruff passed; unit tests `17 passed`; PostgreSQL integration tests `14 passed`; `makerspace_v2_test` at `c4d19f2e8a10`, `27 tables / 0 rows`.

---

## 1. Summary Verdict by Review Area

| # | Review Area | Verdict | Key Finding |
|---|---|---|---|
| 1 | Asset lifecycle (`condition` / `status` / `is_bookable`) | **PARTIAL** | Service-layer invariants are solid and retired/lost assets cannot be restored or booked. **Minor gaps:** (a) `restored_condition` is implemented on service methods only — **not yet exposed** on HTTP schemas/routes (`CompleteMaintenancePayload`, `ResolveDamagePayload`); (b) `GET /api/v1/bookings/bookable-assets` does not filter out `damaged`/`unusable` condition (though booking create/approve reject it). |
| 2 | Inactive-resource protections | **PASS** *(with documented policy deferrals)* | All new outbound activity (`create_request`, `approve_request_item`, `create_direct_allocation`, `create_booking`, `approve_booking`, `register_asset`) blocks inactive resources (`409`). Existing commitments/completion workflows remain permitted. Corrective stock receipts/adjustments, retirement, and `review_extension()` on inactive resources remain intentionally flagged as policy decisions. |
| 3 | Unit immutability (`INV-016`) | **PASS** | `ResourceService.update_resource()` checks `EXISTS (SELECT 1 FROM inventory_movements WHERE resource_id = :id)` while holding the `Resource` `SELECT ... FOR UPDATE` lock shared with `InventoryService.apply_movement()` — race-free under PostgreSQL. |
| 4 | Category hierarchy (`INV-020`) | **PASS** | `CategoryService.set_parent()` acquires transaction-scoped `pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))` before reading the target row or traversing ancestors. `create_category()` inserts a fresh UUID so it cannot create a cycle; `update_category()`/`deactivate_category()` cannot change `parent_id`. |
| 5 | Student-safe catalog (`INV-001`) | **PASS** | All three routes use explicit, standalone allowlisted schemas (`CatalogResourceResponse`, `CatalogCategoryResponse`). No admin fields (`sku`, `location`, `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, `low_stock_threshold`, `is_active`, timestamps) leak. `inventory.browse` is a flat standalone permission and does not imply `inventory.read` or `inventory.manage`. |
| 6 | Permission provisioning (`inventory.browse`) | **PASS** *(action required per env)* | Canonical count is **27**. No automatic startup grant exists. Must be granted explicitly per environment — least-privilege approach documented in Section 4. |
| 7 | Contract, handoff & tests | **PARTIAL** | Section 2.7 of `docs/handoff/frontend-integration-handoff.md` accurately documents the 22 inventory/category/catalog endpoints. One minor gap: `restored_condition` HTTP wiring & `bookable-assets` condition filter + a few targeted regression tests remain open (Section 5). |

---

## 2. Detailed Source Findings

### 2.1 Asset Lifecycle (`INV-003`)
- `backend/app/services/guards.py:17-18, 106-109` — `NON_OPERATIONAL_CONDITIONS = frozenset({"damaged", "unusable"})`, `RESTORABLE_CONDITIONS = frozenset({"new", "good", "fair"})`, and `assert_asset_bookable()` rejects non-operational conditions with `ConflictError` (`409`).
- `backend/app/services/assets.py:214-235` — `update_asset_metadata()` rejects terminal `retired`/`lost` assets (`409`), rejects marking an `available` asset as `damaged`/`unusable` (`409`), and rejects `is_bookable=True` with non-operational conditions (`409`).
- `backend/app/services/returns.py:158-163` — `record_return(return_condition="good")` rejects returning a `damaged`/`unusable` serialized asset directly to `available` (`409`).
- `backend/app/services/maintenance.py:255-282` and `backend/app/services/damage.py:213-240` — both accept optional `restored_condition`, keep damaged/unusable assets non-available unless `restored_condition` is supplied, and explicitly exclude `("available", "retired", "lost")` from restoration.
- **Discrepancy 1 (deliberate deferral, needs wiring before UI uses it):** `restored_condition` is **not** present anywhere in `backend/app/schemas/*.py` or `backend/app/api/*.py`. Until added to `CompleteMaintenancePayload` and `ResolveDamagePayload` (and passed through by the API routes), a damaged/unusable asset cannot be restored to `available` over HTTP.
- **Discrepancy 2 (minor read-filter gap):** `GET /api/v1/bookings/bookable-assets` (`backend/app/api/bookings.py:86-91`) checks `Resource.is_active`, `ResourceAsset.is_bookable`, `usage_mode`, and `status == "available"`, but does **not** filter `ResourceAsset.condition.notin_(("damaged", "unusable"))`.

### 2.2 Inactive Resources (`INV-004`)
- **Verified blocked (`409`):**
  - `RequestService.create_request()` (`backend/app/services/requests.py:286`)
  - `RequestService.approve_request_item()` (`backend/app/services/requests.py:85`)
  - `AllocationService.create_direct_allocation()` (`backend/app/services/allocations.py:246`)
  - `BookingService.create_booking()` (`backend/app/services/bookings.py:102`)
  - `BookingService.approve_booking()` (`backend/app/services/bookings.py:177`)
  - `AssetService.register_asset()` (`backend/app/services/assets.py:125`)
- **Preserved completion/reconciliation workflows:** `checkout_request_item()`, `cancel_request()`, `expire_due_reservations()`, `record_return()`, `create_damage_report()`, `resolve_damage_report()`, `schedule_maintenance()`, `complete_maintenance()`.
- **Uncovered / policy-dependent paths to confirm:**
  - `ResourceService.record_stock_receipt()` / `record_stock_adjustment()` and `AssetService.retire_asset()` (not blocked — corrective vs new-stock policy unresolved).
  - `BookingService.request_extension()` / `review_extension()` (allows extending an already-active booking even if the parent resource was deactivated after approval).

### 2.3 Unit Immutability (`INV-016`)
- `backend/app/services/resources.py:347-363` — checks `InventoryMovement` existence while holding the `Resource` `SELECT ... FOR UPDATE` row lock (`resources.py:299-301`). Because `InventoryService.apply_movement()` (`inventory.py:45-62`) acquires the exact same row lock before inserting a movement, concurrent first-movement and unit-change requests are strictly serialized.

### 2.4 Category Hierarchy (`INV-020`)
- `backend/app/services/categories.py:245-252` — `set_parent()` calls `SELECT pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))` before loading `category` or traversing ancestors.
- No other method mutates `parent_id` (`create_category()` assigns a new UUID and cannot introduce a cycle).

### 2.5 Student-Safe Catalog (`INV-001`)
- `backend/app/schemas/workflows.py:432-475` — `CatalogCategoryResponse` (`id`, `name`, `slug`, `description`, `parent_id`) and `CatalogResourceResponse` (`id`, `category_id`, `name`, `description`, `resource_type`, `usage_mode`, `unit_of_measure`, `requires_approval`, `in_stock`, `available_qty`) are standalone models with no nested objects and zero admin/internal fields (`sku` and `location` explicitly omitted).
- `backend/app/api/inventory.py:92-212` — all three routes require `PERM_INVENTORY_BROWSE` (`inventory.browse`), filter `is_active == True`, search `name` only (not `sku`/`location`), and return `404` on inactive detail.

---

## 3. Recommended Least-Privilege Provisioning for `inventory.browse`

- **Admin role:** Already handled by existing explicit `backend/app/cli/sync_permissions.py` (which adds missing canonical permissions to `admin` only).
- **Student / borrower role:** **Do not** auto-assign on startup or reuse `sync_permissions.py` (which grants all 27 permissions). Grant **only** `inventory.browse` via an explicit, idempotent operator step/SQL targeting the designated non-admin role (e.g., `student`), separate from `requests.create` and `bookings.create`. Never grant `inventory.read` or `inventory.manage` to student roles.

---

## 4. Remaining Decisions & Missing Tests

**Open decisions:**
1. Expose `restored_condition` on `CompleteMaintenancePayload` and `ResolveDamagePayload`?
2. Should `location` be exposed on `CatalogResourceResponse`? (Currently omitted.)
3. Should corrective stock receipts, adjustments, retirement, or booking extensions be allowed or blocked on inactive resources?
4. Phase 4.2 choices: `expected_revision` optional vs mandatory (`INV-002`) and dedicated `idempotency_records` table vs movement-key reuse (`INV-005`).

**Minor missing regression tests (non-blocking for Phase 4.2):**
- HTTP-level test for `record_return(return_condition="good")` on a `damaged` serialized asset (`409`).
- Attempted restoration of a `retired`/`lost` asset via `complete_maintenance` / `resolve_damage_report`.
- `BookingService.approve_booking()` against a resource deactivated after the booking was submitted (`409`).
- `GET /api/v1/bookings/bookable-assets` condition filter test (once filter is added).

---

## 5. Readiness Recommendation

**READY FOR PHASE 4.2** (with the two minor non-blocking follow-ups — exposing `restored_condition` on HTTP payloads and filtering `condition` in `list_bookable_assets` — tracked to land alongside Phase 4.2 or 4.3).
