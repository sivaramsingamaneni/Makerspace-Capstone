# Makerspace V2 — Step 40.11.4: Phase 4 Inventory Backend Contract Alignment Audit

**Status:** READ-ONLY AUDIT — no source changes, migrations, DB writes, commits, or pushes performed.  
**Owner:** Sivaram (backend / infrastructure only).  
**Audited branch:** `feature/phase-4-inventory-backend`  
**Verified HEAD commit:** `b722b1538010eab44d2f9e7046784e1436a6a437`  
**Base (`origin/develop`):** `eb34825371b4e278d4b5d96dee3f4f4a4db82452` (`merge-base` == `origin/develop`; zero divergence).  
**Specification note:** The Step 40.11.3 specification document is **not present** in this repository (`docs/` contains only `phase-7.*` audits and `docs/handoff/frontend-integration-handoff.md`). All requirements below are audited against the actual backend source and the INV IDs enumerated in the Step 40.11.4 request. `INV-018`, `INV-019`, `INV-021`, `INV-022`, and `INV-023` are explicitly marked *Unverified — Step 40.11.3 text not in repo*.

---

## 1. Repository State Verification (Verified Facts)

- `git fetch origin` succeeded; working tree is clean on `feature/phase-4-inventory-backend` tracking `origin/feature/phase-4-inventory-backend`.
- `HEAD == origin/feature/phase-4-inventory-backend == b722b1538010eab44d2f9e7046784e1436a6a437` (exact match with audited commit).
- Linear ancestry: `eb34825` (`origin/develop`, merged PR #4) → `0851777` (cherry-picked `add222e` permission sync) → `b722b15` (Phase 4 Tasks 1–6).
- Local `develop` was not touched. No frontend files, `.env`, V1, Docker resources, or databases were modified.

---

## 2. P0 Audit Findings (Verified Source Traces)

### INV-001 — Safe Student Catalog & Detail Projection
- **Current state:** **Missing** for general catalog; **supported only for bookable machines** via `GET /api/v1/bookings/bookable-assets` (`backend/app/api/bookings.py:72-120`), which requires `bookings.create` and joins `Resource` (`Resource.is_active.is_(True)`, `ResourceAsset.is_bookable.is_(True)`, `usage_mode IN ('onsite_only','both')`, `status == 'available'`), returning `BookableAssetResponse` without internal `notes`.
- **Gap:** `GET /api/v1/inventory/resources` and `GET /api/v1/inventory/resources/{resource_id}` (`backend/app/api/inventory.py:85-184`) require `PERM_INVENTORY_READ`. Students do not hold `inventory.read` and have no read-only catalog route to browse `take_away`/`both` consumables or tools when building a `ResourceRequest`.
- **Recommendation:** Add a narrow student-safe catalog endpoint (e.g., `GET /api/v1/catalog/resources` and `GET /api/v1/catalog/resources/{resource_id}` or under `/api/v1/requests/catalog`) gated by `requests.create` (or authenticated session — see Open Decisions). Return an explicit allowlist: `id`, `category_id`, `name`, `description`, `resource_type`, `usage_mode`, `unit_of_measure`, `location`, `available_qty` (or boolean `in_stock`), `requires_approval`. Exclude `sku` (optional policy), `low_stock_threshold`, `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, and inactive rows (`is_active == True` only). **Do not** grant students `inventory.read`.

### INV-002 — Stale Physical-Count Prevention & Revision Semantics
- **Current state:** **Missing.**
- **Evidence:** `Resource` (`backend/app/models/catalog.py:97-244`) has `updated_at` (`DateTime(timezone=True)`), **no** monotonic integer `revision` / `version` column. `ResourceService.record_stock_receipt()` and `record_stock_adjustment()` (`backend/app/services/resources.py:420-571`) acquire `SELECT ... FOR UPDATE` inside `InventoryService.apply_movement()` (`backend/app/services/inventory.py:45-62`), so concurrent database writes are serialized — **but** a client submitting a physical-count adjustment based on an earlier `GET /resources/{id}` response cannot detect that stock changed in between.
- **Recommendation:** Add a non-null `inventory_revision` (`INTEGER` or `BIGINT`, default `0`) column on `resources` (requires **Alembic migration**), incremented atomically inside `InventoryService.apply_movement()` whenever any counter changes. Accept optional `expected_revision: int | None` (or make it required for `consumable_adjustment` / `admin_correction`) on `POST /receipts` and `POST /adjustments`, returning `409 Conflict` when `resource.inventory_revision != expected_revision`. Return `inventory_revision` on `InventoryResourceResponse`. **Do not** rely on `updated_at` (timestamp resolution / metadata edits cause false conflicts).

### INV-003 — Condition / Status / Bookability Consistency Across Workflows
- **Current state:** **Partially supported; real gaps verified.**
- **Verified gaps:**
  1. `AssetService.update_asset_metadata()` (`backend/app/services/assets.py:217-294`) allows setting `condition = "damaged"` or `"unusable"` on an `available`, `is_bookable = True` asset **without** changing `status` or `is_bookable` (lines 258-264).
  2. `ReturnService.record_return()` (`backend/app/services/returns.py:139-145`) sets `asset.condition = "damaged"` for `return_condition="damaged"`, and sets `asset.status = "available"` for `return_condition="good"` (line 158) **without** clearing or validating `asset.condition` (so a previously `"damaged"` asset returned `"good"` can end up `status="available", condition="damaged"`).
  3. `MaintenanceService.complete_maintenance()` (`backend/app/services/maintenance.py:249-265`) and `DamageReportService.resolve_damage_report()` (`backend/app/services/damage.py:194-212`) restore `asset.status = "available"` **without** updating `asset.condition` from `"damaged"` / `"unusable"` back to `"good"` / `"fair"`.
  4. `assert_asset_bookable()` (`backend/app/services/guards.py:85-112`) checks `is_bookable`, `usage_mode`, and `status == "available"`, but does **not** check `asset.condition` (`"damaged"` / `"unusable"`).
- **DB check constraints:** `resource_assets` (`backend/app/models/catalog.py:255-296`) has independent CHECKs on `status` and `condition`, no cross-column constraint.
- **Recommendation:** Fix at the service layer first (no migration required unless hardening at DB level later):
  - `update_asset_metadata()`: reject `condition IN ('damaged', 'unusable')` when `status == 'available'` (force use of damage/maintenance workflow) or forbid setting `is_bookable = True` when `condition IN ('damaged', 'unusable')`.
  - `complete_maintenance()` / `resolve_damage_report()`: accept optional/required `restored_condition: Literal['new','good','fair']` when restoring an asset to `available`; block restoration if `asset.condition` remains `'damaged'`/`'unusable'`.
  - `assert_asset_bookable()`: reject `condition IN ('damaged', 'unusable')` with `409 Conflict` as defense-in-depth.

### INV-004 — Inactive-Resource Behavior Across All Workflows
- **Current state:** **Partially supported; major gaps verified.**
- **Call-path trace:**
  | Workflow | File / Function | Checks `Resource.is_active`? |
  |---|---|---|
  | Request creation | `RequestService.create_request()` (`requests.py:290-291`) | **Yes** (`409` if inactive) |
  | Request approval | `RequestService.approve_request_item()` (`requests.py:72-80`) | **No** |
  | Checkout (request-backed) | `AllocationService.checkout_request_item()` (`allocations.py:130-150`) | **No** |
  | Direct allocation | `AllocationService.create_direct_allocation()` (`allocations.py:238-252`) | **No** |
  | Booking creation | `BookingService.create_booking()` (`bookings.py:92-95`) | **No** (`assert_asset_bookable` only receives `ResourceAsset`, not `Resource`!) |
  | Booking approval | `BookingService.approve_booking()` (`bookings.py:155-169`) | **No** |
  | Stock receipt | `ResourceService.record_stock_receipt()` (`resources.py:420-520`) | **No** |
  | Stock adjustment | `ResourceService.record_stock_adjustment()` (`resources.py:522-571`) | **No** (note: write-offs/corrections on inactive stock may legitimately remain allowed by policy) |
  | Asset registration | `AssetService.register_asset()` (`assets.py:114-126`) | **No** |
  | Damage report intake | `DamageReportService.create_damage_report()` (`damage.py:61-65`) | **No** (historical reporting may legitimately remain allowed) |
  | Maintenance scheduling | `MaintenanceService.schedule_maintenance()` (`maintenance.py:75-79`) | **No** |
- **Recommendation:** Decide per-workflow policy (see Section 5 & Section 7), then consistently block *new outbound commitments* (request approval, direct allocation, booking creation/approval, asset registration, stock receipt) when `resource.is_active == False`, while keeping *inbound/cleanup workflows* (returns, damage reports, maintenance completion, loss write-off, admin correction, reservation expiry/cancellation) allowed so deactivated stock can be reconciled cleanly.

### INV-005 — Durable Asset Registration & Retirement Idempotency
- **Current state:** **Partially supported (conflicts with `409`, does NOT replay `200`).**
- **Evidence:** Both `AssetService.register_asset()` (`backend/app/services/assets.py:108-112, 160-171`) and `AssetService.retire_asset()` (`backend/app/services/assets.py:306-310, 381-392`) pass a scoped `idempotency_key` (`stock_receipt:<key>` / `retirement_disposal:<key>`) to `InventoryService.apply_movement()`, which stores it uniquely in `inventory_movements.idempotency_key` (`VARCHAR(100) UNIQUE`).
  - **Gap 1:** When a client retries `POST /resources/{id}/assets` or `POST /assets/{id}/retire` with the **same** `idempotency_key`, `register_asset()` checks `dup_tag` first (`409`), `retire_asset()` checks `asset.status == "retired"` first (`409`), and `apply_movement()` raises `DuplicateOperationError` (`409`). Neither endpoint performs an exact-match replay returning `200 OK` with `replayed: true` like `POST /receipts` and `POST /adjustments` do.
  - **Gap 2:** In `register_asset()`, if two concurrent identical requests hit the DB at once, the unique constraint on `asset_tag` / `serial_number` / `idempotency_key` raises `IntegrityError`, caught as a generic `409`.
  - **Gap 3:** `inventory_movements.idempotency_key` does **not** record the HTTP actor or request body hash separately; matching relies on comparing movement columns (`resource_id`, `movement_type`, `quantity`, `on_hand_delta`, `reason`, `reference_type`, `reference_id`).
- **Recommendation:** See Section 5 for the full architectural comparison between reusing `inventory_movements.idempotency_key` vs a dedicated `idempotency_records` table.

### INV-006 — Canonical Permission Definitions & Effective Enforcement
- **Current state:** **Supported in code; operational gap exists on pre-existing DBs.**
- **Evidence:** `backend/app/core/permissions.py` defines 26 canonical dot-separated permissions (`inventory.read` and `inventory.manage` in `WORKFLOW_PERMISSIONS`). `ALL_CANONICAL_PERMISSIONS` in `backend/app/services/bootstrap.py:27-36` unions all 6 tuples (26 total, unique). Every Phase 4 mutation endpoint enforces `require_permission(PERM_INVENTORY_MANAGE)` + `require_csrf`; every read endpoint enforces `require_permission(PERM_INVENTORY_READ)`.
- **Operational fact:** Existing local `admin` role in any database seeded prior to Phase 4 will be missing `inventory.manage` (and previously `documents.read`/`documents.manage`) until an operator explicitly runs `backend/app/cli/sync_permissions.py`. **No automatic startup sync exists (by design).**

---

## 3. Dependent P1 Audit Findings

| ID | Summary | Status | Source Evidence |
|---|---|---|---|
| **INV-007** | Direct asset detail (`GET /api/v1/inventory/assets/{asset_id}`) | **Missing** | `inventory.py` only has `GET /assets` and `GET /resources/{resource_id}/assets` (note: stale typo was removed from handoff doc). |
| **INV-008** | Resource filters & exact totals (`usage_mode`, `requires_approval`, etc.) | **Partial** | `GET /resources` (`inventory.py:85-128`, `resources.py:114-184`) supports `resource_type`, `is_active`, `category_id`, `low_stock_only`, `q`, `sort_by`, `sort_order`. Missing `usage_mode` and `requires_approval` filters. Totals are exact (`COUNT(Resource.id)`). |
| **INV-009** | Asset filters & parent metadata (`q`, `condition`, `category_id`, parent `resource_name`/`sku`) | **Partial** | `_query_assets()` (`inventory.py:482-530`) supports `resource_id`, `status`, `is_bookable`, `usage_mode`. Missing `condition`, `category_id`, `q`, and parent resource metadata fields on `InventoryAssetResponse`. |
| **INV-010** | Resource reactivation (`POST /resources/{id}/reactivate` or `PATCH`) | **Missing** | `ResourceService` only has `deactivate_resource()` (`resources.py:390-418`). |
| **INV-011** | Category dependency & reactivation policies | **Missing** | `CategoryService.deactivate_category()` (`categories.py:194-224`) deactivates unconditionally (even if active child categories or active resources exist). No `reactivate_category()`. |
| **INV-012** | Movement enrichment (resource `name`/`sku`, `asset_tag`, actor `full_name`) | **Missing** | `InventoryMovementResponse` (`workflows.py:259-279`) returns only raw UUIDs (`resource_id`, `asset_id`, `actor_id`). |
| **INV-013** | Movement joined search (`q` across resource name/SKU, asset tag, reason) | **Missing** | `list_inventory_movements()` (`inventory.py:410-478`) has no `q` parameter and does not join `resources`/`resource_assets`/`users`. |
| **INV-014** | Privileged asset `notes` exposure | **Missing** | `InventoryAssetResponse` (`workflows.py:317-334`) intentionally excludes `notes` for all callers (including `inventory.manage`). No privileged detail endpoint exists. |
| **INV-015** | Exact out-of-stock metrics | **Missing** | `reports.py:49-73` computes `low_stock_count` (`available_qty <= low_stock_threshold`), **not** `out_of_stock_count` (`available_qty == 0`). `GET /resources` has `low_stock_only`, not `out_of_stock_only`. |
| **INV-016** | Unit (`unit_of_measure`) immutability after movements | **Missing** | `ResourceService.update_resource()` (`resources.py:350-355`) allows modifying `unit_of_measure` freely even when `inventory_movements` rows already exist (corrupting historical meaning of `quantity`!). |
| **INV-017** | Active category & ancestor validation | **Missing** | `ResourceService.create_resource()` / `update_resource()` (`resources.py:225-230, 315-320`) and `CategoryService.create_category()` / `set_parent()` check only that the category **exists**, not `is_active == True` (nor ancestor chain `is_active`). |
| **INV-020** | Concurrent hierarchy cycle prevention | **Partial (Race Exists!)** | `CategoryService.set_parent()` (`categories.py:227-287`) locks **only** `category_id` (`with_for_update()`), NOT the target `parent_id` or ancestor rows! Two concurrent moves `A -> B` and `B -> A` can deadlock or both pass the cycle check and commit a 2-node cycle. |

---

## 4. Complete Contract Decision Matrix (INV-001–INV-023)

| ID | Current Impl & Location | Status | Safe to Adopt? | Route / Schema / Perm Change | Migration? | Key Tests Needed | Dependencies | Priority / Phase |
|---|---|---|---|---|---|---|---|---|
| **INV-001** | Only `GET /bookings/bookable-assets` (`api/bookings.py:72`) | Missing (general catalog) | Yes | Add `GET /api/v1/catalog/resources` & `/{id}` (`requests.create`, student-safe allowlist) | No | Auth, inactive hidden, no stock/threshold leak | `requests` | **P0** / 4.1 |
| **INV-002** | `resources` has no revision col (`models/catalog.py:97`) | Missing | Yes | Add `inventory_revision` col + `expected_revision` on receipts/adjustments (`409` on mismatch) | **Yes** | Concurrent stale-count `409`, replay ordering | `InventoryService` | **P0** / 4.2 |
| **INV-003** | Uncoupled `status`/`condition`/`is_bookable` (`assets.py:258`, `returns.py:145`, `maintenance.py:255`, `damage.py:194`, `guards.py:85`) | Partial | Yes | Enforce cross-field rules + `restored_condition` on maintenance/damage restore | No (optional DB CHECK later) | Matrix of condition × status × bookable | `damage`, `maintenance`, `returns`, `bookings` | **P0** / 4.1 |
| **INV-004** | Only `create_request()` checks `is_active` (`requests.py:290`) | Partial | Yes | Check `Resource.is_active` in outbound services per policy matrix | No | Every workflow × inactive resource | `requests`, `allocations`, `bookings`, `assets`, `resources` | **P0** / 4.1 |
| **INV-005** | Scoped key in `inventory_movements` only; returns `409` (`assets.py:108,306`) | Partial | Yes | Add exact-match replay (`200`, `replayed=true`) + conflict `409`; consider durable idempotency table | **Optional** (recommended for cross-endpoint durability) | Concurrent duplicate reg/retire, conflicting reuse | `InventoryService` | **P0** / 4.2 |
| **INV-006** | 26 canonical perms (`core/permissions.py`, `bootstrap.py:27`) | Supported | Yes | Run `sync_permissions.py` operationally per env | No | Already covered (`test_bootstrap_admin.py`) | Ops/CLI | **P0** / Ops |
| **INV-007** | Not implemented | Missing | Yes | Add `GET /api/v1/inventory/assets/{asset_id}` (`inventory.read`) | No | `200`, `404`, `403`, notes hidden | `inventory.py` | **P1** / 4.3 |
| **INV-008** | Missing `usage_mode`, `requires_approval` filters (`resources.py:114`) | Partial | Yes | Add optional query params to `GET /inventory/resources` | No | Filter combos + exact `total` | `resources.py` | **P1** / 4.3 |
| **INV-009** | Missing `condition`, `category_id`, `q`, parent metadata (`inventory.py:482`) | Partial | Yes | Join `Resource` in `_query_assets()`, add filters + optional `resource_name`/`sku` | No | Joined filter + search escaping | `inventory.py` | **P1** / 4.3 |
| **INV-010** | Only `deactivate_resource()` (`resources.py:390`) | Missing | Yes | Add `POST /api/v1/inventory/resources/{id}/reactivate` (`inventory.manage`) | No | Active category check, idempotent, audit | `INV-017` | **P1** / 4.3 |
| **INV-011** | Unconditional `deactivate_category()` (`categories.py:194`) | Missing | Policy needed | Add dependency check (active children/resources) + `POST /categories/{id}/reactivate` | No | Blocked deactivate + reactivate ancestor check | `INV-017` | **P1** / 4.3 |
| **INV-012** | Raw UUIDs only in `InventoryMovementResponse` (`workflows.py:259`) | Missing | Yes | Left-join `resources`, `resource_assets`, `users` for display labels | No | Single-query no-N+1, PII minimal (`full_name` only) | `inventory.py` | **P1** / 4.4 |
| **INV-013** | No `q` on `/movements` (`inventory.py:410`) | Missing | Yes | Add escaped `q` across resource name/SKU, asset tag, reason | No | Escaped `%`/`_` search + pagination | `INV-012` | **P1** / 4.4 |
| **INV-014** | `notes` excluded everywhere (`workflows.py:317`) | Missing | Yes | Add `GET /inventory/assets/{id}/admin` or privileged `InventoryAssetDetailResponse` (`inventory.manage`) | No | `inventory.read` cannot see `notes`; `inventory.manage` can | `INV-007` | **P1** / 4.3 |
| **INV-015** | Only `low_stock_count` (`reports.py:62`) | Missing | Yes | Add `out_of_stock_count` to `InventorySummary` + `out_of_stock_only` on `GET /resources` | No | `available == 0` vs `<= threshold` | `reports.py`, `resources.py` | **P1** / 4.4 |
| **INV-016** | `unit_of_measure` freely editable (`resources.py:350`) | Missing | Yes | Block `unit_of_measure` change (`409`) if any `inventory_movements` row exists | No | Edit allowed at 0 movements, blocked after 1 | `resources.py` | **P1** / 4.1 |
| **INV-017** | Only checks existence, not `is_active` (`resources.py:225`, `categories.py:265`) | Missing | Yes | Require active category & active ancestor chain on create/move/reactivate | No | Inactive parent/grandparent rejected (`409`/`422`) | `INV-020` | **P1** / 4.3 |
| **INV-018** | *Not in repo* | Unverified | Pending spec | Pending Step 40.11.3 text | Unknown | Pending | Pending | Pending |
| **INV-019** | *Not in repo* | Unverified | Pending spec | Pending Step 40.11.3 text | Unknown | Pending | Pending | Pending |
| **INV-020** | Locks only `category_id` (`categories.py:249`) | Partial | Yes | Lock all affected categories or use transaction-scoped PG advisory lock on hierarchy moves | No | 2-thread `A->B` vs `B->A` race test | `categories.py` | **P1** / 4.1 |
| **INV-021** | *Not in repo* | Unverified | Pending spec | Pending Step 40.11.3 text | Unknown | Pending | Pending | Pending |
| **INV-022** | *Not in repo* | Unverified | Pending spec | Pending Step 40.11.3 text | Unknown | Pending | Pending | Pending |
| **INV-023** | *Not in repo* | Unverified | Pending spec | Pending Step 40.11.3 text | Unknown | Pending | Pending | Pending |

---

## 5. Special Architecture Reviews

### 5.1 Durable Inventory Revision (`INV-002`)
- **Option A — `resources.inventory_revision BIGINT NOT NULL DEFAULT 0` (Recommended):** Single migration, zero extra table, incremented inside `InventoryService.apply_movement()` on the already-locked `Resource` row. Zero contention overhead, immune to metadata-only `updated_at` bumps, exact monotonic integer for optimistic concurrency (`If-Match` or `expected_revision`).
- **Option B — Compare `updated_at`:** Rejected — microsecond collisions on fast writes, breaks when metadata (`location`, `name`) is edited, unreliable across JSON float formatting.
- **Option C — In-memory version cache:** Rejected — fails across restarts and multiple workers.

### 5.2 Durable Idempotency (`INV-005`)
- **Option A — Reuse `inventory_movements.idempotency_key`:** Already durable and unique in PG, no migration needed. Limitation: does **not** record `actor_id` scope or request payload SHA-256 hash; cannot distinguish two different users supplying the same key or handle non-movement endpoints.
- **Option B — Dedicated `idempotency_records` table (Recommended for Phase 4.2):** Columns `(id, actor_id, method, route_key, idempotency_key, request_hash, response_status, response_body JSONB, created_at, expires_at)` with `UNIQUE (actor_id, route_key, idempotency_key)`. Provides atomic cross-worker durability, exact actor+operation scoping, safe replay ordering (`idempotency lookup BEFORE business-rule checks like dup_tag / already_retired`), and deterministic TTL cleanup. Requires one Alembic migration and `SELECT, INSERT` runtime grant.
- **Replay ordering rule:** Always resolve idempotency **before** mutable-state guards (`dup_tag`, `asset.status == "retired"`, `expected_revision`) so legitimate retries succeed with `200 OK, replayed: true` instead of failing with `409`.

### 5.3 Resource Deactivation with Positive Stock & Active Dependencies (`INV-004`)
- Distinguish **soft-deactivation policy**: allow deactivating with positive stock (to freeze new requests/bookings while preserving history) **OR** block while `reserved_qty > 0` / `allocated_qty > 0` / active bookings exist.
- Either way, **outbound commitments** (request approval, direct allocation, booking creation/approval, asset registration, stock receipt) must check `resource.is_active == True`, while **inbound/reconciliation** (returns, expiry/cancel, damage reports, maintenance completion, write-off/admin correction) stay permitted.

### 5.4 Condition Restoration (`INV-003`)
- Keep `status` (lifecycle availability) and `condition` (physical health) synchronized in service transactions inside `lock_assets()` → `lock_resources()` (or consistent `lock_resources()` → `lock_assets()` order).
- Require explicit `restored_condition` (`new`/`good`/`fair`) when `complete_maintenance(inspection_outcome="passed")` or `resolve_damage_report(restore_asset_if_clear=True)` restores an asset whose current `condition` is `damaged`/`unusable`.

### 5.5 Concurrent Category Moves & Cycle Prevention (`INV-020`)
- Because arbitrary multi-hop cycles cannot be prevented by locking only `category_id` (and locking rows bottom-up during traversal risks deadlocks), acquire a **transaction-scoped PostgreSQL advisory lock** (`SELECT pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))`) inside `CategoryService.set_parent()` (and `deactivate_category()` / `create_category()` when checking active ancestors).
- Zero schema migration, zero deadlocks, strictly serializes rare hierarchy mutations while reads remain lock-free.

### 5.6 Historical Quantity Integrity & Unit Immutability (`INV-016`)
- Before changing `unit_of_measure` in `ResourceService.update_resource()`, check `EXISTS (SELECT 1 FROM inventory_movements WHERE resource_id = :id)`. If true, raise `ConflictError` (`409`). Changing from `kg` to `g` after movements exist would silently rescale historical ledger quantities by 1000×.

### 5.7 Student-Safe Catalog Allowlists (`INV-001`)
- Never grant `inventory.read` to students.
- Expose a dedicated read-only endpoint returning only safe catalog fields (`id`, `category_id`, `name`, `description`, `resource_type`, `usage_mode`, `unit_of_measure`, `location`, `in_stock` / `available_qty`, `requires_approval`).

---

## 6. Explicit Unresolved Policy Decisions (Needs Sivaram / Product Sign-Off)

1. **Missing Step 40.11.3 text:** Confirm definitions of `INV-018`, `INV-019`, `INV-021`, `INV-022`, and `INV-023` before finalizing scope.
2. **INV-001 permission & fields:** Gate student catalog by `requests.create` vs any authenticated session? Include exact `available_qty` or only `in_stock` boolean? Include `sku`?
3. **INV-002 enforcement level:** Make `expected_revision` **optional** (backward-compatible) or **mandatory** on `consumable_adjustment` / `admin_correction`?
4. **INV-004 deactivation policy:** Can a resource with `reserved_qty > 0`, `allocated_qty > 0`, or active bookings be deactivated, or must it be drained first?
5. **INV-011 category deactivation policy:** Block deactivation when active child categories or active resources exist, or cascade?
6. **INV-014 asset notes access:** Expose `notes` via a separate `/assets/{id}/admin` route or conditionally on `GET /assets/{id}` when caller holds `inventory.manage`?
7. **INV-005 idempotency storage:** Upgrade to dedicated `idempotency_records` table (1 migration) or reuse `inventory_movements.idempotency_key` (no migration, weaker actor/payload scoping)?

---

## 7. Recommended Implementation Sequence

1. **Phase 4.1 (No Migration — P0 Safety Fixes):**
   - `INV-003` condition/status/bookability guards across `assets.py`, `returns.py`, `maintenance.py`, `damage.py`, `guards.py`.
   - `INV-004` inactive-resource checks across outbound services (`requests.py`, `allocations.py`, `bookings.py`, `assets.py`, `resources.py`).
   - `INV-016` `unit_of_measure` immutability after movements.
   - `INV-020` `pg_advisory_xact_lock` in `CategoryService.set_parent()`.
   - `INV-001` student-safe catalog endpoints (`requests.create`).
2. **Phase 4.2 (Single Alembic Migration — Durable Concurrency & Idempotency):**
   - `INV-002` `resources.inventory_revision` + `expected_revision` handling.
   - `INV-005` durable `idempotency_records` table (or replay-first hardening) for `register_asset` and `retire_asset`.
3. **Phase 4.3 (No Migration — Catalog & Lifecycle Polish):**
   - `INV-007` `GET /inventory/assets/{asset_id}`, `INV-014` privileged notes view.
   - `INV-008` / `INV-009` remaining resource/asset filters + parent metadata.
   - `INV-010` / `INV-011` / `INV-017` reactivation + active-category/ancestor validation.
4. **Phase 4.4 (No Migration — Reporting & Ledger UX):**
   - `INV-012` / `INV-013` movement display enrichment + joined escaped `q` search.
   - `INV-015` exact `out_of_stock_count` + `out_of_stock_only`.

*(Do not overwrite existing sections of `docs/handoff/frontend-integration-handoff.md` until Phases 4.1–4.4 are implemented and approved.)*

---

## 8. Frontend Handoff Notes for Saketh (Advisory Only)

- Current implemented endpoints on `feature/phase-4-inventory-backend` (`b722b15`) are safe to review **as documented in Section 2.7 of `docs/handoff/frontend-integration-handoff.md`**, with these caveats:
  - Do **not** assume `POST /resources/{id}/assets` or `POST /assets/{id}/retire` replay `200 OK` on retry yet (currently `409`).
  - Do **not** assume `GET /inventory/assets/{asset_id}` exists yet (use `GET /inventory/assets` or `GET /inventory/resources/{resource_id}/assets`).
  - Do **not** use `inventory.read` endpoints in student views; await the Phase 4.1 student catalog endpoint.
  - Note `expected_revision` / `inventory_revision` will be introduced in Phase 4.2 once policy is confirmed.

---

## 9. Step 40.15.1 — Phase 4.3 Policy & Contract Reconciliation Addendum (READ-ONLY)

**Status:** Reconciliation only — zero source edits performed in Step 40.15.1. Baseline reflects Phase 4.1 + 4.2 (`d5e2a8c1f409`) + 4.3 uncommitted implementation on `feature/phase-4-inventory-backend`.

### 9.1 Adopted Policy Decisions & Affected Paths (Not Yet Implemented Where Noted)

| # | Policy Decision | Current Implementation | Affected Service / API Paths | Gap to Close |
|---|---|---|---|---|
| **P1** | **Inactive resources:** Permit physical counts & explicitly authorized corrective adjustments; block routine receipts & ordinary stock adjustments; preserve existing commitments & history. | Outbound workflows blocked (`409`). `record_stock_receipt()`, `record_stock_adjustment()`, and `record_physical_count()` are all currently allowed on inactive resources. | `ResourceService.record_stock_receipt()` (`POST /inventory/resources/{id}/receipts`), `ResourceService.record_stock_adjustment()` (`POST /inventory/resources/{id}/adjustments`), `ResourceService.record_physical_count()` (`POST /inventory/resources/{id}/physical-counts`) | Block `POST /receipts` on inactive resources (`409`). Allow `POST /physical-counts` and explicitly authorized `admin_correction` / `loss_write_off` (block ordinary `consumable_adjustment` on inactive resources, or require explicit flag). |
| **P2** | **Resource deactivation:** Allow soft deactivation with positive stock; never auto-dispose stock or cancel commitments; preserve completion & reconciliation workflows. | **Already matches** (`ResourceService.deactivate_resource()` sets `is_active=False` with no cascade; completion/reconciliation workflows stay allowed). | `POST /inventory/resources/{id}/deactivate` | None — matches contract. |
| **P3** | **Booking extensions:** Block approval of new extensions after resource deactivation; preserve existing bookings & allow normal checkout/completion. | `BookingService.review_extension()` (`backend/app/services/bookings.py`) does **not** check parent `Resource.is_active` when `approve=True`. | `BookingService.review_extension()` (`POST /bookings/extensions/{id}/review`) | When `approve=True`, load parent `Resource` under the asset lock and call `require_active_resource(parent_resource)`. |
| **P4** | **Category lifecycle:** Block deactivation while active child categories or active resources depend on it; add explicit reactivation only after validating active ancestors; never cascade deactivation/deletion. | `CategoryService.deactivate_category()` deactivates unconditionally. No `reactivate_category()` endpoint exists. | `CategoryService.deactivate_category()` (`POST /inventory/categories/{id}/deactivate`), new `POST /inventory/categories/{id}/reactivate` | Add dependency checks (`SELECT ... WHERE parent_id = :id AND is_active` + `WHERE category_id = :id AND is_active`) → `409`; add `/reactivate` checking active ancestor chain under `pg_advisory_xact_lock`. |

### 9.2 Verified Contract & Permission Discrepancies

1. **`GET /api/v1/inventory/assets/{asset_id}/admin` permission mismatch:**
   - **Current:** Checks only `require_permission(PERM_INVENTORY_MANAGE)`.
   - **Required:** Must require **both** `inventory.read` **and** `inventory.manage` (`require_permission(PERM_INVENTORY_READ)` + `require_permission(PERM_INVENTORY_MANAGE)`).
   - **Impact:** A custom role with only `inventory.manage` could read privileged `notes` without `inventory.read`. Easy 1-line fix in Phase 4.3.1.
2. **Negative `available_qty` impossibility & out-of-stock reconciliation:**
   - **Verified DB constraint:** `ck_resources_reserved_plus_unavailable_le_on_hand` (`backend/app/models/catalog.py:133-136`) enforces `reserved_qty + unavailable_qty <= on_hand_qty` on every write.
   - **Conclusion:** Negative `available_qty` is **impossible** in PostgreSQL; `available_qty <= 0` and `available_qty == 0` are logically equivalent. Updating predicates to `== 0` is optional cosmetic clarity.
3. **Missing `stock_status` enum filter on `GET /api/v1/inventory/resources`:**
   - **Current:** Exposes boolean `low_stock_only` and `out_of_stock_only`.
   - **Gap:** Does **not** expose a single `stock_status` query param (`in_stock` | `low_stock` | `out_of_stock`).
4. **Unverified external IDs (`INV-018`, `INV-019`, `INV-021`, `INV-022`, `INV-023`):**
   - Step 40.11.3 / v1.0 specification text is still absent from this repository. No requirements are invented and no completion is claimed.
5. **Handoff accuracy (`docs/handoff/frontend-integration-handoff.md`):**
   - Section 2.7 accurately matches current implemented code (25 endpoints), including `201`/`200` replay behavior on receipts, adjustments, physical counts, asset registration, and retirement.
   - **Note:** Update `/assets/{asset_id}/admin` permission text, `POST /categories/{id}/reactivate`, and `stock_status` **only after** those Phase 4.3.1 code changes land.

### 9.3 Updated INV-001–INV-023 Matrix (Post Phase 4.3.1 / Step 40.16)

- **Complete (verified in code + PG tests):** `INV-001`, `INV-002`, `INV-003`, `INV-004`, `INV-005`, `INV-006`, `INV-007`, `INV-008`, `INV-009`, `INV-010`, `INV-011`, `INV-012`, `INV-013`, `INV-014`, `INV-015`, `INV-016`, `INV-017`, `INV-020`.
- **Unverified (spec text missing from repo):** `INV-018`, `INV-019`, `INV-021`, `INV-022`, `INV-023`.

### 9.4 Frontend Integration Implications for Saketh

- Treat `/api/v1/inventory/catalog/*` (`inventory.browse`) as the student-facing browse surface; never call `/inventory/resources` from student screens.
- Expect `inventory_revision` as a string (`"0"`, `"1"`, …) on `InventoryResourceResponse`; pass it back as `expected_revision` (required on `POST /physical-counts`).
- Expect HTTP `200` with `replayed: true` on exact idempotent retries of receipts, adjustments, physical counts, asset registration, and retirement.
- Once Phase 4.3.1 lands: handle `409 Conflict` when approving booking extensions on inactive resources, posting routine receipts/ordinary adjustments on inactive resources, or deactivating categories with active children/resources.

### 9.5 Remaining Open Decisions Requiring Sivaram

1. Confirm whether `INV-010` (`POST /resources/{id}/reactivate`) should be implemented in Phase 4.3.1 (checking active category + ancestor chain).
2. Confirm exact definition of `stock_status` filter values (e.g., `in_stock` = `available > threshold`, `low_stock` = `0 < available <= threshold`, `out_of_stock` = `available == 0`).
3. Confirm whether ordinary `consumable_adjustment` is blocked on inactive resources while `admin_correction`, `loss_write_off`, and `physical-counts` remain permitted.
4. Provide or formally retire external spec IDs `INV-018`, `INV-019`, `INV-021`, `INV-022`, and `INV-023`.

