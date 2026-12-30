# Makerspace V2 — Step 40.11.4.2: Final Wire-Contract Source Verification

**Mode:** READ-ONLY source inspection. Zero source edits, formatting, migrations, DB connections, permission syncs, commits, pushes, or branch switches performed.  
**Branch:** `feature/phase-4-inventory-backend` (tracks `origin/feature/phase-4-inventory-backend`)  
**Verified HEAD commit:** `b722b1538010eab44d2f9e7046784e1436a6a437` (exact match with expected audited commit).  
**Base (`origin/develop`):** `eb34825371b4e278d4b5d96dee3f4f4a4db82452`.  
**Working tree:** Only prior read-only report `?? docs/handoff/phase-4-inventory-contract-review.md` present before this file was created.  
**External spec note:** The external reconciliation document defining labels `W02`–`W18` is **not** present in this repository. Each W-ID row below records verified repository facts mapped strictly to the 9 numbered contract items in this request; any wording unique to the external document is explicitly marked *Unresolved (external doc not in repo)*.

---

## 1. Authoritative `AssetStatus` Enum & API Serialization

- **Verified source:** `backend/app/models/catalog.py:30-38` (`ASSET_STATUSES`), enforced by DB `CheckConstraint("status IN (...)", name="valid_status")` at `backend/app/models/catalog.py:271-276`.
- **Exact 7 values:** `"available"`, `"reserved"`, `"allocated"`, `"maintenance"`, `"damaged"`, `"lost"`, `"retired"`.
- **Terminal statuses (service constant):** `TERMINAL_ASSET_STATUSES = frozenset({"retired", "lost"})` (`backend/app/services/assets.py:33`).
- **API serialization:** Serialized as plain JSON `str` on `InventoryAssetResponse.status` (`backend/app/schemas/workflows.py:326`). No Python `Enum` class named `AssetStatus` exists in `backend/app/`.
- **Default:** `status="available"` (`server_default=text("'available'")`, `backend/app/models/catalog.py:317-321`). `AssetService.register_asset()` hardcodes `status="available"` (`backend/app/services/assets.py:148`).
- **Proposed change (not implemented):** Optional `Literal[...]` typing on response/query schemas if strict OpenAPI enum generation is desired.

## 2. Resource, Asset, Category & Movement Enum Values and Defaults

| Domain | Constant / Location | Exact Values | Default |
|---|---|---|---|
| Resource type | `RESOURCE_TYPES` (`models/catalog.py:28`) | `"asset"`, `"reusable_tool"`, `"consumable"` | Required (no default) |
| Serialized resource types | `SERIALIZED_RESOURCE_TYPES` (`services/assets.py:30`) | `{"asset", "reusable_tool"}` | N/A |
| Usage mode | `USAGE_MODES` (`models/catalog.py:29`) | `"take_away"`, `"onsite_only"`, `"both"` | `"take_away"` (`catalog.py:173`, `workflows.py:224`) |
| Bookable usage modes | `BOOKABLE_USAGE_MODES` (`services/guards.py:16`) | `("onsite_only", "both")` | N/A |
| Asset condition | `ASSET_CONDITIONS` (`models/catalog.py:39`) | `"new"`, `"good"`, `"fair"`, `"damaged"`, `"unusable"` | `"good"` (`catalog.py:325`, `workflows.py:348`) |
| Registration conditions | `REGISTRATION_CONDITIONS` (`services/assets.py:31`) | `{"new", "good", "fair"}` | `"good"` |
| Asset `is_bookable` | `models/catalog.py:329-333` | `bool` | `False` |
| Resource `requires_approval` | `models/catalog.py:209-213` | `bool` | `True` |
| Resource `is_active` | `models/catalog.py:215-219` | `bool` | `True` |
| Resource `unit_of_measure` | `models/catalog.py:175-180` | `String(30)` | `"unit"` |
| Category `is_active` | `models/catalog.py:67-71` | `bool` | `True` |
| Movement types (all 13) | `MOVEMENT_TYPES` (`models/inventory.py:24-38`) | `"stock_receipt"`, `"pool_reservation"`, `"reservation_release"`, `"checkout_allocation"`, `"physical_return"`, `"consumable_issue"`, `"consumable_adjustment"`, `"damage_mark_unavailable"`, `"maintenance_start"`, `"maintenance_complete"`, `"loss_write_off"`, `"retirement_disposal"`, `"admin_correction"` | Required |
| Adjustment movement types | `ADJUSTMENT_MOVEMENT_TYPES` (`services/resources.py:33-35`) | `{"consumable_adjustment", "admin_correction", "loss_write_off"}` | Required |

- **Cross-field DB constraints:**
  - `consumable` requires `usage_mode = 'take_away'` (`catalog.py:137-140`).
  - Non-consumables require integer quantities on `resources` (`catalog.py:141-150`) and `inventory_movements` (`inventory.py:113-126`).
  - `consumable_issue` / `consumable_adjustment` require `resource_type = 'consumable'` (`inventory.py:76-80`).
  - `is_bookable = true` requires `usage_mode IN ('onsite_only', 'both')`; `is_bookable = false` requires `max_booking_duration_minutes IS NULL` (`catalog.py:263-270`).

## 3. Decimal Serialization, Precision, Threshold Defaults & Nullable Fields

- **DB precision:** All quantity & threshold columns on `resources` (`catalog.py:182-208`) and `inventory_movements` (`inventory.py:157-166`) are PostgreSQL `NUMERIC(14, 3)`.
- **Wire serialization:** Pydantic v2 serializes `Decimal` fields **as JSON strings** by default (confirmed by existing tests asserting `Decimal(resp.json()["on_hand_qty"]) == Decimal("10.500")`). No custom `@field_serializer` overrides `Decimal` serialization in `backend/app/schemas/workflows.py`.
- **Threshold default:** `Resource.low_stock_threshold` is **`NOT NULL`**, DB default `0`, Python default `Decimal("0")` (`catalog.py:203-208`), request default `Decimal(0)` (`workflows.py:228`). Note: `InventoryResourceResponse.low_stock_threshold` is typed `Decimal | None = None` (`workflows.py:209`) for backward compatibility, even though the DB column is non-null.
- **Nullable fields (verified):**
  - `Category`: `description`, `parent_id`.
  - `Resource`: `description`, `location`. (Response schema also marks `sku`, `low_stock_threshold`, `created_at`, `updated_at` optional with defaults for backward compatibility even though DB columns are `NOT NULL`.)
  - `ResourceAsset`: `serial_number`, `max_booking_duration_minutes`, `location`, `purchased_at`, `notes` (excluded from API response).
  - `InventoryMovement`: `asset_id`, `reference_type`, `reference_id`, `idempotency_key` (excluded from API response).

## 4. Ledger `from_time` / `to_time` Comparison Semantics

- **Verified source:** `backend/app/api/inventory.py:424-465` (`list_inventory_movements`).
- **Bounds:** **Both inclusive** — `InventoryMovement.created_at >= from_time` (`inventory.py:460-461`) and `InventoryMovement.created_at <= to_time` (`inventory.py:462-463`).
- **Validation:** Rejects `from_time > to_time` with `422 Unprocessable Content` (`inventory.py:432-436`). Equal `from_time == to_time` is valid and returns rows at that exact timestamp.
- **Ordering:** `created_at DESC, id ASC` (`inventory.py:471`).
- **Unresolved:** Timezone normalization for naive ISO timestamps (passed directly to psycopg/PostgreSQL `TIMESTAMPTZ` comparison; no explicit UTC validator on the query parameter).

## 5. Mutation Response Shapes & Body-Based Idempotency Behavior

| Endpoint | Success Status | Response Schema | `idempotency_key` Location | Duplicate Retry Behavior |
|---|---|---|---|---|
| `POST /inventory/resources/{id}/receipts` | `201` (new) / `200` (exact replay) | `StockOperationResponse {resource, movement, replayed}` | JSON body (`StockReceiptPayload.idempotency_key`, max 100) | Exact match → `200, replayed=true`; mismatch → `409` (`resources.py:451-482`, `inventory.py:270-325`) |
| `POST /inventory/resources/{id}/adjustments` | `201` (new) / `200` (exact replay) | `StockOperationResponse {resource, movement, replayed}` | JSON body (`StockAdjustmentPayload.idempotency_key`, max 100) | Same exact-replay vs `409` conflict semantics (`resources.py:522-571`, `inventory.py:338-395`) |
| `POST /inventory/resources/{id}/assets` | `201` | `AssetOperationResponse {asset, resource, movement}` | JSON body (`CreateAssetPayload.idempotency_key`, max 100) | **No replay** — returns `409` via `dup_tag` / `DuplicateOperationError` / `IntegrityError` (`assets.py:128-171`) |
| `POST /inventory/assets/{id}/retire` | `200` | `AssetOperationResponse {asset, resource, movement}` | JSON body (`RetireAssetPayload.idempotency_key`, max 100) | **No replay** — returns `409` via `asset.status == "retired"` / `DuplicateOperationError` (`assets.py:322-415`) |
| `POST /inventory/resources` | `201` | `InventoryResourceResponse` | None | Duplicate SKU → `409` |
| `PATCH /inventory/resources/{id}` | `200` | `InventoryResourceResponse` | None | No idempotency key |
| `POST /inventory/resources/{id}/deactivate` | `200` | `InventoryResourceResponse` | None | Idempotent no-op (`resources.py:399-400`) |
| `PATCH /inventory/assets/{id}` | `200` | `InventoryAssetResponse` | None | Terminal `retired`/`lost` → `409` |
| `POST /inventory/categories/{id}/deactivate` | `200` | `CategoryResponse` | None | Idempotent no-op (`categories.py:210-211`) |

- **No endpoint reads an `Idempotency-Key` HTTP header**; all idempotency keys are JSON body fields prefixed by `format_idempotency_key(operation, raw_key)` (`services/inventory.py:20-31`).
- **Actor/request-hash scoping:** **Not stored** in `inventory_movements`. Exact replay checks `(resource_id, movement_type, quantity, on_hand_delta, reason, reference_type, reference_id)` (`services/resources.py:66-79`).

## 6. Asset Registration & Retirement Blockers

- **Registration blockers (`AssetService.register_asset()`, `backend/app/services/assets.py:92-171`):**
  - Inactive/missing actor (`require_active_user`).
  - Blank or >64-char `asset_tag`; >100-char `serial_number`; blank or >2000-char `reason`.
  - `condition` not in `{"new", "good", "fair"}`.
  - Scoped `stock_receipt:<key>` length > 100.
  - Missing resource (`404`) or `resource_type == "consumable"` (`422`).
  - `is_bookable=True` with `usage_mode == "take_away"` (`422`); `is_bookable=False` with `max_booking_duration_minutes != None` (`422`); `max_booking_duration_minutes <= 0` (`422`).
  - Duplicate `asset_tag` (`409`) or duplicate non-null `serial_number` (`409`).
  - **NOT currently checked:** `Resource.is_active == True`.
- **Retirement blockers (`AssetService.retire_asset()`, `backend/app/services/assets.py:310-415`):**
  - Inactive/missing actor; blank `reason`; scoped `retirement_disposal:<key>` length > 100.
  - Missing asset (`404`).
  - `asset.status == "retired"` (`409`) or `asset.status != "available"` (`409`).
  - Any `ResourceAllocation` with `status IN ('active', 'partially_returned')` (`409`).
  - Any `MachineBooking` with `status IN ('pending', 'approved', 'checked_in')` (`409`).
  - Any `MaintenanceRecord` with `status IN ('planned', 'in_progress')` (`409`).
  - Any `DamageReport` with `status IN ('open', 'investigating', 'repairing')` (`409`).
  - `InventoryService.apply_movement()` also blocks if `on_hand_after < 0` or `reserved + unavailable > on_hand_after` (`409`).

## 7. Permission Checks & Exposure of Read-Protected Fields in Mutation Responses

- Every Phase 4 read route enforces `require_permission(PERM_INVENTORY_READ)`.
- Every Phase 4 write route enforces `require_permission(PERM_INVENTORY_MANAGE)` + `require_csrf`.
- `require_permission()` performs a flat set-membership check against the user's DB permissions; `inventory.manage` does **not** implicitly grant `inventory.read`.
- **Verified discrepancy / nuance:** Mutation endpoints (`POST /resources`, `PATCH /resources/{id}`, `POST /resources/{id}/deactivate`, `POST /resources/{id}/receipts`, `POST /resources/{id}/adjustments`, `POST /resources/{id}/assets`, `POST /assets/{id}/retire`) return `InventoryResourceResponse` (stock counters), `InventoryMovementResponse` (ledger snapshots), and/or `InventoryAssetResponse` without checking `inventory.read`. For a custom role granted only `inventory.manage`, these mutation responses return the same non-secret operational fields as `inventory.read` endpoints.
- **Hidden fields preserved:** `ResourceAsset.notes` and `InventoryMovement.idempotency_key` are excluded from **all** responses (including `inventory.manage`).

## 8. Cross-Module Inventory Counter Mutation Paths (for `inventory_revision`)

**Single choke point verified** by full-tree search of `backend/app/**/*.py`: **zero** services mutate `resources.{on_hand,reserved,allocated,unavailable}_qty` outside `InventoryService.apply_movement()` (`backend/app/services/inventory.py:173-176`), except initial zero-value construction in `ResourceService.create_resource()` (`services/resources.py:256-259`).

All 9 call sites that must participate in `inventory_revision` (automatically covered if incremented inside `apply_movement()`):
1. `backend/app/services/resources.py:451` — `ResourceService._apply_stock_operation()` (`stock_receipt`, `consumable_adjustment`, `admin_correction`, `loss_write_off`).
2. `backend/app/services/assets.py:161` — `AssetService.register_asset()` (`stock_receipt`).
3. `backend/app/services/assets.py:409` — `AssetService.retire_asset()` (`retirement_disposal`).
4. `backend/app/services/requests.py:100` — `RequestService.approve_request_item()` (`pool_reservation`).
5. `backend/app/services/requests.py:190` — `RequestService.expire_due_reservations()` (`reservation_release`).
6. `backend/app/services/requests.py:443` — `RequestService.cancel_request()` (`reservation_release`).
7. `backend/app/services/allocations.py:172` — `AllocationService.checkout_request_item()` (`consumable_issue` / `checkout_allocation`).
8. `backend/app/services/allocations.py:280` — `AllocationService.create_direct_allocation()` (`consumable_issue` / `checkout_allocation`).
9. `backend/app/services/returns.py:178` — `ReturnService.record_return()` (`loss_write_off`, `damage_mark_unavailable`, `consumable_adjustment`, `physical_return`).
10. `backend/app/services/damage.py:211` — `DamageReportService.resolve_damage_report()` (`maintenance_complete`).
11. `backend/app/services/maintenance.py:253` — `MaintenanceService.complete_maintenance()` (`maintenance_complete`).

*(11 call sites across 7 service modules, all funneled through `InventoryService.apply_movement()`.)*

## 9. Category Hierarchy & Resource-Assignment Locking Behavior

- `CategoryService.create_category()` (`services/categories.py:92-125`): **No lock** on `parent_id` or `slug`; relies on DB unique constraint (`slug`) and FK (`parent_id`).
- `CategoryService.update_category()` (`services/categories.py:155-190`): `SELECT ... FOR UPDATE` on target `category_id` only.
- `CategoryService.deactivate_category()` (`services/categories.py:194-224`): `SELECT ... FOR UPDATE` on target `category_id` only; no child/resource checks or locks.
- `CategoryService.set_parent()` (`services/categories.py:227-287`): `SELECT ... FOR UPDATE` on `category_id` **only**; ancestor chain is traversed with plain unlocked `SELECT`s (`categories.py:263-265`). **Verified race:** concurrent `set_parent(A, B)` and `set_parent(B, A)` can both pass cycle validation and commit a 2-node cycle.
- `ResourceService.create_resource()` / `update_resource()` (`services/resources.py:225-230, 315-320`): `update_resource()` locks the `Resource` row (`with_for_update()`), but both check `Category` with an unlocked `SELECT Category.id`. Neither checks `Category.is_active`.
- Global resource/asset lock ordering verified: `allocations.py` and `assets.py:retire_asset()` lock `resources` **before** `resource_assets` (matching deadlock-free order).

---

## 10. Verification Matrix (W02, W04, W05, W07, W09, W10, W12, W13, W15, W17, W18)

| W-ID | Verified Contract Item | Source Location | Status | Discrepancy / Unresolved |
|---|---|---|---|---|
| **W02** | `AssetStatus` enum (7 values) & string serialization | `models/catalog.py:30-38`, `schemas/workflows.py:326` | Verified | No Python `Enum` class; plain `str`. External W02 wording unresolved. |
| **W04** | Resource/asset/category/movement enum constants & defaults | `models/catalog.py:28-39,173-219,317-333`, `models/inventory.py:24-38` | Verified | External W04 wording unresolved. |
| **W05** | `NUMERIC(14,3)` decimal-as-string serialization & `low_stock_threshold` non-null default `0` | `models/catalog.py:182-208`, `schemas/workflows.py:209` | Verified | Response schema types `low_stock_threshold` as nullable though DB is `NOT NULL`. |
| **W07** | Ledger `from_time` / `to_time` inclusive bounds, `422` on inversion, `created_at DESC, id ASC` | `api/inventory.py:424-471` | Verified | Naive timestamp timezone handling unresolved. |
| **W09** | Mutation response shapes & body-only `idempotency_key` | `api/inventory.py:270-395`, `schemas/workflows.py:287-382` | Verified | No `Idempotency-Key` header support; `inventory_movements` lacks actor/payload hash. |
| **W10** | Registration/retirement return `409` on retry (no `200` replay) | `services/assets.py:128-171, 322-415` | Verified (Gap) | Differs from receipts/adjustments which replay `200, replayed=true`. |
| **W12** | Asset registration blockers (type, bookability, condition, tag/serial uniqueness) | `services/assets.py:92-171` | Verified | Missing `Resource.is_active` check. |
| **W13** | Asset retirement blockers (status, alloc, booking, maint, damage, stock) | `services/assets.py:310-415` | Verified | Blocks `pending` bookings too (stricter than `excl_no_overlapping_active_bookings`). |
| **W15** | Flat `inventory.manage` / `inventory.read` checks; mutation responses return counters | `core/permissions.py:19-20`, `api/inventory.py` | Verified | `inventory.manage` alone receives `inventory.read`-shaped mutation payloads; `notes` & `idempotency_key` stay hidden. |
| **W17** | All 11 counter mutation call sites flow through `InventoryService.apply_movement()` | `services/inventory.py:173-176` + 7 modules | Verified | Single choke point confirmed; zero bypassing writes exist. |
| **W18** | Category `set_parent()` locks only target row; unlocked ancestor traversal | `services/categories.py:249-269` | Verified (Gap) | Concurrent 2-node cycle race confirmed; `Category.is_active` not checked on assignment. |
