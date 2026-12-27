# Makerspace V2 — Step 40.11.6: Phase 4 Inventory Source Verification (READ-ONLY)

**Mode:** Strictly read-only static source audit. No `git fetch`, checkout, branch switch, stash, reset, edit, dependency install, migration, service startup, database connection, permission sync, commit, or push performed.  
**Owner:** Sivaram (backend / infrastructure only).  
**Important scope note:** This report reflects **static source inspection only**. No tests were executed during Step 40.11.6, so no runtime verification is claimed here.  
**Specification limitation:** The supplied v1.0 specification, approved Section 13 target, and V01–V12 checklist text are **not** stored inside this repository (`docs/handoff/` contains only `frontend-integration-handoff.md`, `phase-4-inventory-contract-review.md`, and `phase-4-inventory-contract-source-verification.md`). Where an item's exact Section 13 wording cannot be confirmed from repo files, it is marked `UNVERIFIED` rather than assumed.

---

## 1. Baseline Git State & Safety Confirmation

- **Current branch:** `feature/phase-4-inventory-backend` (tracking local ref `origin/feature/phase-4-inventory-backend`).
- **Inspected commit SHA:** `b722b1538010eab44d2f9e7046784e1436a6a437` (`Implement Phase 4 inventory backend APIs and ledger enhancements`).
- **Local remote-tracking ref:** `origin/feature/phase-4-inventory-backend` → `b722b1538010eab44d2f9e7046784e1436a6a437`.
- **Staleness disclaimer:** Because `git fetch` is strictly forbidden in Step 40.11.6, `origin/feature/phase-4-inventory-backend` and `origin/develop` (`eb34825371b4e278d4b5d96dee3f4f4a4db82452`) reflect **local remote-tracking state only** and could be stale relative to GitHub.
- **Local `develop`:** `add222e` (`ahead 1, behind 9` relative to local `origin/develop`; `add222e` was cherry-picked onto `feature/phase-4-inventory-backend` as `0851777`).
- **Local `main`:** `8a2b5e0` (`Initial commit`).
- **Untracked files prior to this report:** `docs/handoff/phase-4-inventory-contract-review.md` and `docs/handoff/phase-4-inventory-contract-source-verification.md` (prior read-only audit reports).
- **Safety confirmations:** No `.env` read, no secrets printed, no V1/V2 DB touched, no Docker or frontend files modified, no Git mutations performed.

---

## 2. V01–V12 Evidence Matrix

*(Inspected commit: `b722b1538010eab44d2f9e7046784e1436a6a437`. Because the external V01–V12 checklist prose is not in the repo, each row maps to the core Phase 4 contract area and marks exact external wording alignment accordingly.)*

| ID | Contract Area (inferred from Phase 4 inventory scope) | Status | Exact Source File & Lines | Evidence & Notes |
|---|---|---|---|---|
| **V01** | Canonical permissions (`inventory.read`, `inventory.manage`) & admin sync CLI | **MATCH** *(code)* | `backend/app/core/permissions.py:19-20, 52-60`; `backend/app/services/bootstrap.py:27-36, 72-120` | 26 canonical dot-separated perms. All Phase 4 reads require `inventory.read`; all mutations require `inventory.manage` + CSRF. Pre-existing DBs require manual `sync_permissions.py`. |
| **V02** | Category CRUD, soft-deactivation, and hierarchy cycle prevention | **PARTIAL** | `backend/app/services/categories.py:92-287`; `backend/app/api/inventory.py` | CRUD, `set_parent()` multi-hop cycle check, and idempotent soft-deactivate exist. **Gaps:** `set_parent()` locks only `category_id` (concurrent 2-node cycle race); no `Category.is_active` check on ancestor assignment; no dependency check on deactivate; no reactivate endpoint. |
| **V03** | Resource CRUD, filters, search, allowlisted sorting, and soft-deactivation | **PARTIAL** | `backend/app/services/resources.py:114-418`; `backend/app/api/inventory.py:85-254` | Supports `resource_type`, `is_active`, `category_id`, `low_stock_only`, escaped `q`, allowlisted `sort_by`/`sort_order`, initial stock `0`, `extra="forbid"` metadata PATCH, soft-deactivate. **Gaps:** missing `usage_mode`/`requires_approval`/`out_of_stock_only` filters, missing `reactivate`, `unit_of_measure` editable after movements, `Category.is_active` not checked. |
| **V04** | Student-safe catalog & detail projection | **MISSING** | `backend/app/api/bookings.py:72-120`; `backend/app/api/inventory.py:85-184` | Only `GET /api/v1/bookings/bookable-assets` (`bookings.create`) exists for bookable machines. No general student-safe catalog for `take_away`/`both` consumables/tools exists. |
| **V05** | Consumable stock receipts & adjustments (locking, snapshots, validation) | **MATCH** *(minus revision)* | `backend/app/services/resources.py:420-571`; `backend/app/services/inventory.py:75-199` | Uses `InventoryService.apply_movement()` (`SELECT ... FOR UPDATE`), validates sign/type/reason/reference-pair, rejects negative/over-reserved stock (`409`), `extra="forbid"` blocks snapshot overrides. |
| **V06** | Stale physical-count prevention (`inventory_revision` / `expected_revision`) | **MISSING** | `backend/app/models/catalog.py:97-244` | `Resource` has no integer `inventory_revision` column (only `updated_at`). Requires 1 Alembic migration. |
| **V07** | Individual asset registration, metadata update & soft retirement | **PARTIAL** | `backend/app/services/assets.py:92-415`; `backend/app/schemas/workflows.py:317-382` | Enforces `qty=1`, unique tag/serial, bookability CHECKs, `stock_receipt`/`retirement_disposal` movements, no `status` edit in PATCH, retirement blocked by alloc/booking/maint/damage. **Gaps:** `register_asset()` does not check `Resource.is_active`; retries return `409` (no `200` replay); `GET /assets/{id}` and privileged `notes` view missing. |
| **V08** | Condition / status / bookability consistency across workflows | **CONFLICT** | `services/assets.py:258-264`; `services/returns.py:145,158`; `services/maintenance.py:255`; `services/damage.py:194`; `services/guards.py:85-112` | `update_asset_metadata()` permits `condition="damaged"/"unusable"` while `status="available"` and `is_bookable=True`. Restore paths do not clear/validate `condition`. `assert_asset_bookable()` does not inspect `condition`. |
| **V09** | Inactive-resource guards across all operational workflows | **PARTIAL** | `services/requests.py:290-291` *(checked)*; `requests.py:72`, `allocations.py:130,238`, `bookings.py:92,155`, `assets.py:114`, `resources.py:420` *(unchecked)* | Only `RequestService.create_request()` blocks inactive resources. All other outbound paths lack `Resource.is_active` checks. |
| **V10** | Durable idempotency semantics (body key, actor/payload scoping, replay) | **PARTIAL** | `services/inventory.py:20-31`; `services/resources.py:55-82, 451-482`; `services/assets.py:108-112, 306-310` | Receipts/adjustments replay `200, replayed=true` on exact match and `409` on mismatch via `inventory_movements.idempotency_key`. No `Idempotency-Key` header, no actor/request-hash column, and asset reg/retire return `409` instead of replaying. |
| **V11** | Movement ledger API (filters, pagination, enrichment, append-only) | **PARTIAL** | `backend/app/api/inventory.py:410-480`; `backend/app/schemas/workflows.py:259-279` | Inclusive `from_time`/`to_time`, paired refs, `asset_id`, `actor_id`, `movement_type` validation, `created_at DESC, id ASC`, `limit 1-100`, excludes `idempotency_key`, DB append-only. **Gaps:** no enrichment (`name`/`sku`/`asset_tag`/`full_name`), no joined `q` search, no naive-timestamp UTC validator. |
| **V12** | Reporting & out-of-stock metrics / exact Section 13 external checklist parity | **UNVERIFIED** *(missing `out_of_stock`)* | `backend/app/api/reports.py:49-115` | `reports.py` computes `low_stock_count` (`available <= threshold`), **not** `out_of_stock_count` (`available == 0`). Full comparison against external Section 13 text is `UNVERIFIED` because that document is not in the repo. |

---

## 3. Actual Implementation Facts Verified in Source

- **Enums & defaults:**
  - `RESOURCE_TYPES = ("asset", "reusable_tool", "consumable")` (`catalog.py:28`); `USAGE_MODES = ("take_away", "onsite_only", "both")` default `"take_away"` (`catalog.py:29, 173`).
  - `ASSET_STATUSES = ("available", "reserved", "allocated", "maintenance", "damaged", "lost", "retired")` default `"available"` (`catalog.py:30-38, 317-321`). Plain `str` on API wire.
  - `ASSET_CONDITIONS = ("new", "good", "fair", "damaged", "unusable")` default `"good"` (`catalog.py:39, 325`). Registration restricts to `{"new", "good", "fair"}` (`assets.py:31`).
  - `MOVEMENT_TYPES`: 13 values (`models/inventory.py:24-38`). Adjustments restrict to `{"consumable_adjustment", "admin_correction", "loss_write_off"}` (`resources.py:33-35`).
  - `Resource.requires_approval` default `True`, `is_active` default `True`, `unit_of_measure` default `"unit"`, `low_stock_threshold` `NOT NULL DEFAULT 0` (`catalog.py:175-219`).
- **Decimal & nullability:** All quantity columns are PostgreSQL `NUMERIC(14, 3)`, serialized as JSON strings by Pydantic v2. `InventoryResourceResponse` types `sku`, `low_stock_threshold`, `created_at`, `updated_at` optional/nullable (`workflows.py:209`) even though DB columns are `NOT NULL`.
- **Permissions:** Flat check via `require_permission()`; `inventory.manage` does **not** imply `inventory.read`, yet mutation responses return `InventoryResourceResponse`/`InventoryMovementResponse`/`InventoryAssetResponse` without checking `inventory.read`. `ResourceAsset.notes` and `InventoryMovement.idempotency_key` are excluded from all responses.
- **Filters:**
  - `GET /resources`: `limit` (1–100), `offset`, `resource_type`, `is_active`, `category_id`, `low_stock_only`, escaped `q`, `sort_by` (6 allowlisted cols), `sort_order` (`asc`/`desc`).
  - `GET /assets` & `GET /resources/{id}/assets`: `limit`, `offset`, `resource_id`, `status`, `is_bookable`, `usage_mode` (no `condition`, `category_id`, `q`).
  - `GET /movements`: `limit`, `offset`, `resource_id`, `asset_id`, `movement_type`, `actor_id`, inclusive `from_time`/`to_time`, paired `reference_type`/`reference_id`.
  - `GET /categories`: `limit`, `offset`, `is_active`, `parent_id`, `root_only`, escaped `q`.
- **Error shapes:** `backend/app/main.py` registers **zero** custom global exception handlers. Domain errors map to `HTTPException(detail=str(exc))` → `{"detail": "..."}` (`401`/`403`/`404`/`409`/`422`). Pydantic validation errors return FastAPI's standard `{"detail": [...]}` (`422`).
- **Transaction boundaries:** Services (`InventoryService`, `ResourceService`, `AssetService`, `CategoryService`) never commit independently; FastAPI routes call `db.commit()` once per request and `db.rollback()` on mapped exceptions. All 11 counter mutation call sites across 7 modules funnel exclusively through `InventoryService.apply_movement()` (`services/inventory.py:173-176`).
- **Idempotency:** JSON body field `idempotency_key` only (no HTTP header). Scoped as `<operation>:<raw_key>` (max 100 chars). Receipts/adjustments replay `200, replayed=true` on exact match and `409` on mismatch; asset registration/retirement return `409` on retry.

---

## 4. Differences vs Target Contract

1. No general student-safe catalog endpoint (`INV-001` / `V04`).
2. No `resources.inventory_revision` optimistic concurrency column (`INV-002` / `V06`).
3. Uncoupled `condition` / `status` / `is_bookable` checks (`INV-003` / `V08`).
4. Missing `Resource.is_active` enforcement on 6+ outbound workflows (`INV-004` / `V09`).
5. No `200` replay or actor/request-hash scoping for asset registration/retirement (`INV-005` / `V10`).
6. No `GET /inventory/assets/{asset_id}`, privileged `notes` view, resource/category reactivation, category deactivation dependency guard, active-category/ancestor checks, `unit_of_measure` immutability after movements, movement enrichment/joined `q`, or `out_of_stock_count` (`INV-007`–`INV-017`).
7. Unlocked ancestor traversal in `CategoryService.set_parent()` (`INV-020`).

---

## 5. Missing Acceptance Tests *(Definitions vs Executed)*

**Important:** **Zero tests were executed in Step 40.11.6.** Existing test **definitions** verified on disk include:
- `tests/integration/test_postgres_category_apis.py` (`test_category_crud_hierarchy_permissions_and_soft_deactivate`)
- `tests/integration/test_postgres_resource_apis.py` (`test_resource_crud_filters_sorting_permissions_and_soft_deactivate`)
- `tests/integration/test_postgres_stock_apis.py` (`test_stock_receipts_adjustments_idempotency_concurrency_and_append_only`)
- `tests/integration/test_postgres_asset_apis.py` (`test_asset_registration_metadata_update_and_retirement`)
- `tests/integration/test_postgres_movement_ledger_apis.py` (`test_movement_ledger_filters_validation_pagination_and_read_only`)
- `tests/integration/test_postgres_bootstrap_admin.py` (2 tests)

**Missing test definitions (not yet written):**
- Student-safe catalog allowlist & inactive exclusion (`INV-001`).
- Stale `expected_revision` `409` & concurrent physical count conflict (`INV-002`).
- Condition × status × bookability matrix across metadata PATCH, return, damage, maintenance, and booking (`INV-003`).
- Inactive-resource rejection matrix across approval, checkout, direct allocation, booking, receipt, and asset registration (`INV-004`).
- Asset registration/retirement idempotent `200` replay, conflicting reuse, and concurrent duplicate request race (`INV-005`).
- Direct `GET /assets/{id}` & privileged `notes` isolation (`INV-007`, `INV-014`).
- `unit_of_measure` edit blocked after movement (`INV-016`).
- Active category/ancestor validation & concurrent 2-thread `A→B` vs `B→A` cycle race (`INV-017`, `INV-020`).
- Movement enrichment / joined `q` search & exact `out_of_stock_count` (`INV-012`, `INV-013`, `INV-015`).

---

## 6. Implementation Gaps by Priority & Dependency

- **P0 — No Migration (Safety & Access):** `INV-003` (condition/status/bookability), `INV-004` (inactive-resource guards), `INV-001` (student catalog endpoints).
- **P0 — Migration Required (Concurrency & Durability):** `INV-002` (`resources.inventory_revision`), `INV-005` (durable `idempotency_records` table or replay hardening).
- **P1 — No Migration (Integrity & Lifecycle):** `INV-016` (`unit_of_measure` immutability), `INV-020` (`pg_advisory_xact_lock` in `set_parent()`), `INV-017` (active category/ancestor checks), `INV-010`/`INV-011` (reactivation + dependency checks), `INV-007`/`INV-014` (asset detail + privileged `notes`), `INV-008`/`INV-009` (remaining filters + parent metadata).
- **P1 — No Migration (Ledger & Reporting UX):** `INV-012`/`INV-013` (movement enrichment + joined `q`), `INV-015` (exact `out_of_stock_count`).

---

## 7. Unresolved Policy Decisions (Requires Sivaram's Input)

1. Provide the missing v1.0 spec / Section 13 / V01–V12 text in-repo (or confirm wording for `V12`).
2. `INV-001`: Gate student catalog on `requests.create` vs any authenticated session; expose `available_qty` vs `in_stock` boolean; include `sku`?
3. `INV-002`: Should `expected_revision` be optional or mandatory on `consumable_adjustment` / `admin_correction`?
4. `INV-004` / `INV-011`: Block deactivation when active stock/reservations/allocations/bookings or active child categories/resources exist?
5. `INV-005`: Adopt a dedicated `idempotency_records` table (1 migration) or reuse `inventory_movements.idempotency_key`?
6. `INV-014`: Expose asset `notes` via a separate `/assets/{id}/admin` route or conditionally when caller holds `inventory.manage`?
7. `V11`: Should naive ISO timestamps on `/movements` be rejected (`422`) or normalized to UTC?

---

## 8. Recommended Implementation Sequence

1. **Phase 4.1 (No Migration):** `INV-003`, `INV-004`, `INV-016`, `INV-020`, `INV-001`.
2. **Phase 4.2 (1 Alembic Migration):** `INV-002` (`inventory_revision`) + `INV-005` (durable idempotency).
3. **Phase 4.3 (No Migration):** `INV-007`, `INV-014`, `INV-008`, `INV-009`, `INV-017`, `INV-010`, `INV-011`.
4. **Phase 4.4 (No Migration):** `INV-012`, `INV-013`, `INV-015`.
5. **Phase 4.5 (Docs & Verification):** Update `docs/handoff/frontend-integration-handoff.md` and run full unit + PostgreSQL integration suite once approved.
