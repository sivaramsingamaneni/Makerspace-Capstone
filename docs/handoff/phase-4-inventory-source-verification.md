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


### Provisional W10 wire decisions

Pending joint API freeze, the five inventory mutations require an `Idempotency-Key`
header or legacy `idempotency_key` body field. Keys are trimmed, case-sensitive, and
limited to 128 characters. Missing, blank, oversized, comma-containing, repeated-header,
and mismatched dual keys return HTTP 422. Matching dual keys are accepted.

A key is scoped to the actor and operation. Reuse within that scope with a changed
target or canonical payload returns HTTP 409. Historical ledger evidence without a
provable committed snapshot also returns HTTP 409 for reconciliation. Exact durable
replay returns HTTP 200 with `replayed=true`. The MVP retains durable records
indefinitely. Physical counts use `/physical-counts`, accept compatible integer
revision input, and return canonical decimal-string revisions.

### Candidate W11 operation outcome recovery (Option A — pending joint API freeze)

Authorized backend architecture: schema-free, read-only lookup against the existing
append-only `idempotency_records` table and conservative W10 historical movement
evidence. Zero schema migrations, zero runtime privilege changes, zero mutation-path
changes, and no Redis or advisory locks.

- **Endpoint:** `GET /api/v1/inventory/operations/{operation}/outcome`
- **Required inputs:**
  - Path `operation`: one of the five verified W10 namespaces (`stock_receipt`,
    `stock_adjustment`, `physical_count`, `asset_register`, `asset_retire`).
  - Header `Idempotency-Key`: exactly one valid header (trimmed, case-sensitive,
    1–128 chars, no commas). No request body alternative.
  - Query `target_id`: required UUID. Target type is validated per operation:
    `resource` for `stock_receipt`, `stock_adjustment`, `physical_count`, and
    `asset_register`; `resource_asset` for `asset_retire`.
- **AuthZ:** Authenticated session (`401`) plus both `inventory.read` and
  `inventory.manage` (`403`), enforced before any record lookup. Never accepts
  `actor_id` from client input.
- **Outcomes (`200 OK`, `Cache-Control: no-store` on success and errors):**
  - `committed`: matching durable record exists for `(actor_id, operation, idempotency_key)`
    and target; returns exact stored `original_status` and `original_response`.
  - `unknown`: no conclusive committed record or historical duplicate evidence is
    visible (covers in-flight work, rolled-back execution, interrupted requests, or
    requests never received). **Unknown is NOT definitive failure**, and this
    endpoint provides **no independent definitive non-commit proof**.
  - `legacy_reconciliation_required`: no durable record exists, but conservative
    historical ledger evidence requires reconciliation (`target_type`, `target_id`,
    `original_status`, and `original_response` are `null`).
- **Errors:** `409` on durable target mismatch (no target/payload disclosure);
  `422` on invalid operation, missing/invalid/repeated `Idempotency-Key`, or
  missing/invalid `target_id`.
- **Response minimization:** omits `request_hash`, `actor_id`, internal record IDs,
  outer `replayed` flag, and `created_at` / `recorded_at`.
- **Frontend recovery requirements (joint freeze pending):** establish the minimal
  recovery handle *before* dispatch containing only approved routing metadata
  (no credentials, tokens, CSRF secrets, raw notes, or complete mutation bodies).
  Partition unresolved handles by authenticated actor; hide protected information
  on identity change without automatically destroying the only unresolved recovery
  handle. Never auto-retry uncertain mutations or generate replacement keys.
  Refresh authoritative current inventory reads after confirmed recovery.

### Candidate W04 additive stable error codes (Option B — pending joint API freeze)

All Phase 4 `/api/v1/inventory` error responses preserve FastAPI's existing
`detail` string (or validation array on Pydantic `422` errors), HTTP status codes,
and headers (including `Cache-Control: no-store` on W11 outcome recovery), and add
a flat top-level `"code"` string where a verified semantic code applies. No nested
replacement error envelope is introduced. Non-inventory routes remain unchanged.

- **Implementation:** `ServiceError.code` + `CodedHTTPException` in
  `backend/app/services/errors.py`, registered handler for `CodedHTTPException`
  and inventory-scoped `RequestValidationError` in `backend/app/main.py`, and
  inventory-path-scoped `403` distinctions in `backend/app/api/deps.py`.
- **Candidate code registry:**
  - `409`: `STALE_INVENTORY_REVISION`, `IDEMPOTENCY_KEY_REUSED`,
    `LEGACY_RECONCILIATION_REQUIRED`, `INACTIVE_RESOURCE`, `LIFECYCLE_CONFLICT`,
    `INSUFFICIENT_STOCK`, `DUPLICATE_IDENTIFIER`, `CATEGORY_DEPENDENCY`,
    `UNIT_IMMUTABLE`
  - `422`: `CATEGORY_CYCLE`, `VALIDATION_ERROR`
  - `403`: `PERMISSION_DENIED`, `CSRF_INVALID`, `ORIGIN_REJECTED`
- **401 / 404 / 429 / 5xx:** Preserved without optional `code` fields.
- **W11 compatibility:** `committed`, `unknown`, and
  `legacy_reconciliation_required` remain HTTP `200` outcomes without `code` fields.
  W11 `409` target mismatch emits `IDEMPOTENCY_KEY_REUSED` with generic detail and
  zero target/payload disclosure.
- **IntegrityError handling:** `DUPLICATE_IDENTIFIER` is emitted only when
  PostgreSQL `sqlstate == "23505"` **and** `constraint_name` is in the strict
  internal allowlist (`uq_resources_sku`, `uq_resource_assets_asset_tag`,
  `uq_resource_assets_serial_number`, `uq_categories_slug`). Raw constraint names
  are never exposed. Other unique or integrity errors stay generic HTTP `409`.
- **Inventory path scoping:** `path == "/api/v1/inventory"` or
  `path.startswith("/api/v1/inventory/")` (avoids matching `/api/v1/inventory-other`).
- **Mutation safety distinction (request attempt vs logical operation):**
  - A confirmed `401`, `403`, `404`, `409`, or `422` rejection applies only to
    **that specific HTTP request attempt** — it does **not** prove an earlier
    attempt with the same logical `Idempotency-Key` did not commit.
  - Retain the unresolved recovery handle for any earlier uncertain attempt even
    if a subsequent request is rejected. Never auto-retry uncertain mutations or
    auto-generate replacement keys. Network failures, timeouts, and unexpected
    `5xx` remain uncertain until reconciled via W11 outcome lookup.
- **Validation array structure:** Inventory Pydantic `422` preserves FastAPI's
  `detail` array (`type`, `loc`, `msg`, optional `input`/`ctx`) plus top-level
  `"code": "VALIDATION_ERROR"`. Non-inventory routes remain unchanged.
- **Phase 4.6.3B fixes (Codex P1 & P2):**
  - **P1 — Asset registration integrity fallback:** `_recover_inventory_retry()`
    now delegates `IntegrityError` handling (when no durable winner exists) to
    `_integrity_http_error()`, emitting `409 DUPLICATE_IDENTIFIER` only for
    allowlisted SQLSTATE `23505` business-identifier constraints while keeping
    unknown unique / non-unique integrity errors generic and hiding raw constraint
    names.
  - **P2 — Unexpected W11 `500` `Cache-Control: no-store`:** `_OutcomeRecoveryNoStoreASGI`
    wraps `ServerErrorMiddleware` strictly for `GET /api/v1/inventory/operations/.../outcome`
    so even unexpected `500` responses (normal and debug modes) include
    `Cache-Control: no-store` without swallowing exceptions or changing bodies,
    logging, CORS, or non-W11 routes.


### R01.2 Windows FAISS import containment

FAISS loads when a vector operation needs to read or build an index. App import,
route registration, inventory HTTP, liveness, database readiness, and the
operational assistant branch have no FAISS initialization requirement. An
uninitialized index reports `ready=false` without loading FAISS. A readiness
check of an existing pair requires the native backend to load and the pair to
verify before returning `ready=true`.

A recoverable FAISS import error is logged server-side and translated to the
existing vector-store error. Index status reports `ready=false` with a safe
message. Document search and rebuild return the existing HTTP 503 shape. Python
caches successful imports and a later operation may try again after a failure.
There is no automatic retry loop or substitute retrieval.

The injected import-failure tests verified full-app import, inventory HTTP,
operational-assistant dispatch, and document readiness, search and rebuild.
Recovery to real FAISS also succeeded in a focused run. Three guarded W10
collection probes collected 39 tests each with zero FAISS imports. An earlier
real FAISS operation reproduced the native initializer error after collection
and surfaced the vector-store error.

R01 native root cause remains open. Deferred import alone cannot contain a
native failure that terminates the process. R02 remains separate and unresolved.
The existing concurrent index rebuild test reproduced Windows access denied
during pointer replacement. The pointer protocol is unchanged by R01.2.

### Phase 4.6.3C executed PostgreSQL verification (9/9 passed)

Prior focused unit suites (R01.2, not repeated in Phase 4.6.3C): `94/94` passed
(`27` W04 including P1 fallback & P2 unexpected-500 `no-store`, `39` W10, `23` W11,
`5` security hardening).

Newly executed sequentially against `makerspace_v2_test` (`127.0.0.1:5433`,
`d5e2a8c1f409`, `28` app tables + `alembic_version`, clean read-only gate before and
after every suite, `0` residual rows, append-only runtime privileges unchanged):

- Stage A (`test_postgres_phase_4_2.py`): `3/3` passed (`21.55s`, exit `0`).
- Stage B1 (`test_postgres_stock_apis.py`): `1/1` passed (`6.87s`, exit `0`).
- Stage B2 (`test_postgres_asset_apis.py`): `3/3` passed (`5.81s`, exit `0`),
  including both deterministic PostgreSQL uniqueness races across distinct parent
  resources and request keys (`asset_tag`, `serial_number`) returning `409`
  `DUPLICATE_IDENTIFIER` with zero partial loser effects and exact winner replay.
- Stage B3 (`test_postgres_phase_4_3_1_policies.py`): `1/1` passed (`2.34s`, exit `0`).
- Stage C (`test_postgres_phase_4_1_hardening.py`): `1/1` passed (`1.91s`, exit `0`).

All **14/14** candidate W04 error codes have explicit executed PostgreSQL HTTP
`code` assertions: `LEGACY_RECONCILIATION_REQUIRED`, `STALE_INVENTORY_REVISION`,
`IDEMPOTENCY_KEY_REUSED`, `CSRF_INVALID` (missing, invalid, and invalid-body +
missing-CSRF precedence), `ORIGIN_REJECTED` (and Origin vs CSRF precedence),
`PERMISSION_DENIED` (read and manage revocation), `INSUFFICIENT_STOCK`,
`DUPLICATE_IDENTIFIER` (sequential prechecks and both DB uniqueness races),
`LIFECYCLE_CONFLICT`, `VALIDATION_ERROR`, `CATEGORY_DEPENDENCY`, `CATEGORY_CYCLE`,
`INACTIVE_RESOURCE`, and `UNIT_IMMUTABLE`.

Joint API freeze, frontend acceptance, native R01 root-cause resolution, R02 pointer
replacement fix, and PR merge approval remain pending.

### Phase 4.7.2C executed W14 & remaining inventory PostgreSQL verification (14/14 pytest cases passed)

Executed sequentially against `makerspace_v2_test` (`127.0.0.1:5433`, `d5e2a8c1f409`,
`28` app tables + `alembic_version`, clean read-only gate before and after every
single suite, `0` residual rows, append-only runtime privileges unchanged):

- **Group A1 (`test_postgres_category_apis.py`):** `1/1` passed (`6.65s`, exit `0`) —
  category CRUD, hierarchy checks, soft deactivation, **plus all 12 real PostgreSQL
  W14 advisory-lock concurrency scenarios** (`child-create`, `resource-create`,
  `resource-move`, `resource-reactivate`, `child-reactivate`, `child-move` × both
  serialization orders), each verifying `READ COMMITTED`, `pg_locks` advisory wait,
  `pg_blocking_pids`, `409` + exact W04 code, final states, and single winner audit.
- **Group A2 (`test_postgres_resource_apis.py`):** `1/1` passed (`2.29s`, exit `0`).
- **Group A3 (`test_postgres_movement_ledger_apis.py`):** `1/1` passed (`1.82s`, exit `0`).
- **Group A4 (`test_postgres_phase_4_3.py`):** `1/1` passed (`2.00s`, exit `0`).
- **Group A5 (`test_postgres_reporting_apis.py`):** `1/1` passed (`2.02s`, exit `0`).
- **Group B1 (`test_postgres_phase_4_2.py`):** `3/3` passed (`9.07s`, exit `0`).
- **Group B2 (`test_postgres_stock_apis.py`):** `1/1` passed (`2.76s`, exit `0`).
- **Group B3 (`test_postgres_asset_apis.py`):** `3/3` passed (`3.17s`, exit `0`),
  including both deterministic asset uniqueness races (`asset_tag`, `serial_number`).
- **Group B4 (`test_postgres_phase_4_3_1_policies.py`):** `1/1` passed (`2.09s`, exit `0`).
- **Group B5 (`test_postgres_phase_4_1_hardening.py`):** `1/1` passed (`1.76s`, exit `0`).

**Open limitations & joint decisions (not resolved by this run):**
- **Active ancestor question:** `create_category`, `create_resource`, `update_resource`,
  and `reactivate_resource` validate immediate category activity (inductively valid
  under API-only mutations); full ancestor chain walks run on `reactivate_category`
  and `set_parent`. Pre-existing/imported corrupt hierarchies remain an open decision.
- **Future composed-transaction lock ordering:** future callers composing
  `deactivate_resource()` before `deactivate_category()` in one transaction must
  acquire `makerspace_category_hierarchy` before locking resource rows.
- **W16 predicate discrepancy:** `stock_status="low_stock"` uses
  `available > 0 AND available <= threshold`; legacy `low_stock_only` and
  `reports.py:low_stock_count` use `available <= threshold`.
- **W08 path (`/physical-counts` vs `/physical-count`), W03 `low_stock_threshold`
  nullability & catalog location, W12 `/assets/{id}/admin`, W13 inactive corrective
  policy, W18 consumable precision, W04/W10/W11 final freeze, native R01, R02, and PR
  merge approval** remain pending.

### Phase 4.7.2D W14 active ancestor closure and focused regression

Closed the remaining W14 full-ancestor validation gap (Section 13.5: *"Validate
active ancestors and concurrent assignment/deactivation."*) with a minimal,
defensive helper without altering existing advisory lock ordering, immediate
category messages/codes, metadata-only updates, or inactive historical
same-category links.

- **Implementation:**
  - Added `assert_active_category_ancestors(session, start_parent_id, *, inactive_code, visited=None)`
    in `backend/app/services/category_lock.py`, walking `parent_id` upward via
    scalar `select(Category.id, Category.parent_id, Category.is_active)` after
    `lock_category_hierarchy(session)` (`makerspace_category_hierarchy`) is held
    and immediate-category validation has passed.
  - Seeded `visited` with the immediate category ID (`{parent_row.id}` / `{cat.id}`)
    so existing cycles (including 1-hop self-cycles) terminate cleanly with
    `409 LIFECYCLE_CONFLICT`, missing ancestors fail with `404`, and inactive
    ancestors fail with `409` and the caller's `inactive_code`.
  - Wired into all four assignment paths (existing `reactivate_category()` and
    `set_parent()` already walk full ancestor chains unchanged):
    - `CategoryService.create_category()` (`ERR_CATEGORY_DEPENDENCY`)
    - `ResourceService.create_resource()` (`ERR_LIFECYCLE_CONFLICT`)
    - `ResourceService.update_resource()` only when
      `category_id is not None and category_id != res.category_id`
      (`ERR_LIFECYCLE_CONFLICT`)
    - `ResourceService.reactivate_resource()` (`ERR_LIFECYCLE_CONFLICT`)
- **Unit tests (`tests/backend/test_category_dependency_lock.py`):** `13/13`
  passed (`2.69s`) — `7` existing cases + `6` newly added cases (valid 3-level
  chain, root `None`, inactive grandparent, deeper inactive root, cycle
  termination, all four assignment paths rejecting an inactive grandparent, and
  same-category historical update allowed).
- **PostgreSQL verification (sequential against `makerspace_v2_test`,
  `127.0.0.1:5433`, `d5e2a8c1f409`, `28` app tables + `alembic_version`, `4/4`
  clean read-only DB gates before/after suites, `0` residual rows, append-only
  runtime privileges unchanged):**
  - `test_postgres_category_apis.py`: `2/2` passed (`9.25s`, exit `0`) — existing
    CRUD + `12` W14 concurrency scenarios plus newly added
    `test_inactive_ancestor_chain_blocks_all_four_assignment_paths` (seeding
    corrupt inactive grandparent → active parent and verifying `409`, exact
    codes, grandparent ID in detail, zero partial mutations, zero new
    category/resource audit entries, and full cleanup).
  - `test_postgres_resource_apis.py`: `1/1` passed (`2.49s`, exit `0`).
  - `test_postgres_phase_4_3_1_policies.py`: `1/1` passed (`2.36s`, exit `0`).
- **Focused DB-independent unit regressions (`94/94` passed sequentially):**
  - `test_inventory_error_codes.py`: `27/27` passed (`2.89s`).
  - `test_phase_4_2_idempotency.py` + `test_inventory_http_idempotency.py`:
    `39/39` passed (`2.79s`).
  - `test_inventory_outcome_recovery.py`: `23/23` passed (`3.32s`).
  - `test_security_hardening.py`: `5/5` passed (`2.04s`).
- **Static checks:** backend-wide Ruff (`All checks passed!`) and
  `git diff --check` (exit `0`).
- **Remaining limitations / open items (not resolved by Phase 4.7.2D):**
  - Future composed-transaction callers composing `deactivate_resource()` before
    `deactivate_category()` in one transaction must acquire
    `makerspace_category_hierarchy` before locking resource rows.
  - W03, W08, W12, W13, W16, W18, final W04/W10/W11 joint API freeze, native
    R01, R02, full backend acceptance, and PR #5 merge approval remain open.

### Phase 4.8.2B jointly approved schema, stock metrics and audit reason alignment

Following joint approval of the ten contract decisions and six implementation
clarifications (Phase 4.8.2A), implemented only the bounded W03, W16, and W13
alignment changes. W18 precision/range hardening is explicitly **deferred to
Phase 4.8.2C (Codex)**. PostgreSQL integration tests were prepared only and
**not executed** during Phase 4.8.2B.

- **W03 nullability alignment:**
  - `InventoryResourceResponse` (`backend/app/schemas/workflows.py`):
    `low_stock_threshold: Decimal`, `sku: str`, `created_at: datetime`, and
    `updated_at: datetime` tightened to required non-null (verified `NOT NULL`
    in migration `b6da89723292` and sole producer `_to_resource_resp()`).
  - `LowStockItem` (`backend/app/schemas/reporting.py`): `sku: str` tightened
    to required non-null (sole producer `get_low_stock_report()`); removed
    obsolete `# type: ignore[arg-type]` in `backend/app/api/reports.py`.
  - `CreateResourcePayload`: omitted `low_stock_threshold` defaults to `0`,
    explicit `0` valid, explicit `null` returns `422 VALIDATION_ERROR`.
  - `UpdateResourcePayload`: `low_stock_threshold` is optional-but-non-null
    (`default=None` with `json_schema_extra` popping `default` from OpenAPI so
    it is neither in `required` nor nullable nor carrying a misleading default);
    `backend/app/api/inventory.py` gates forwarding on `model_fields_set`.
    Omitted preserves stored value; explicit `0` updates; explicit `null`
    returns `422 VALIDATION_ERROR` with FastAPI validation array. Nullable
    `description` and `location` clearing remain preserved.
- **W16 exclusive inventory classification vs inclusive replenishment:**
  - Added `_stock_status_condition()` in `backend/app/services/resources.py`
    (reused by `stock_status`, `low_stock_only`, and `out_of_stock_only`),
    removing dead threshold-null checks. `low_stock_only=true` now uses the
    exclusive predicate `available > 0 AND available <= low_stock_threshold`.
    Admin list `is_active` default remains unchanged (`None`).
  - `GET /api/v1/reports/dashboard` `low_stock_count` aligned to the exclusive
    predicate (`is_active=true`, `available > 0`, `available <= threshold`);
    `out_of_stock_count` remains the separate zero-availability class.
  - **Replenishment compatibility preserved (inclusive `available <= threshold`):**
    `GET /api/v1/reports/low-stock`, `GET /api/v1/intelligence/consumables/stock`,
    and `OperationalIntelligenceQAService` restocking answers continue to include
    depleted (`available == 0`) resources when `threshold >= 0`.
- **W13 audit reason consistency:**
  - Populated top-level `AuditLog.reason=clean_reason` (while retaining
    `after_data["reason"]`) across all three `record_audit_log()` call sites in
    `backend/app/services/resources.py`: shared `_apply_stock_operation()`
    (covering `stock_receipt`, `consumable_adjustment`, `admin_correction`,
    `loss_write_off`), `record_physical_count()` zero-difference verification,
    and `record_physical_count()` adjustment. Exact replays return before
    service execution and create zero additional audit entries.
- **Preserved unchanged:** 10-field student catalog allowlist
  (`CatalogResourceResponse`, `inventory.browse`, active-only, name-only search,
  no `location`/`sku`/breakdowns/timestamps), W08 (`/physical-counts`), W12
  (`/assets/{id}/admin`), W04/W10/W11/W14, and conservative MVP legacy
  reconciliation procedure (no override/repair endpoints).
- **Focused unit verification (DB-independent, sequential, all exit `0`):**
  - `tests/backend/test_phase_4_8_2b_alignment.py` (new; rerun after `FURB157`
    lint fix): `12 passed, 1 warning in 2.51s`.
  - `tests/backend/test_inventory_error_codes.py`: `27 passed, 1 warning in 2.58s`.
  - `tests/backend/test_phase_4_2_idempotency.py` +
    `tests/backend/test_inventory_http_idempotency.py`: `39 passed, 1 warning in 2.82s`.
  - `tests/backend/test_inventory_outcome_recovery.py`: `23 passed, 1 warning in 3.53s`.
  - `tests/backend/test_category_dependency_lock.py`: `13 passed in 1.32s`.
  - `tests/backend/test_security_hardening.py`: `5 passed, 1 warning in 2.33s`.
  - Combined latest unit total: `119/119` passed.
  - Static checks: backend-wide Ruff (`All checks passed!`), AST + duplicate-test
    check clean across all 13 changed Python files.
- **Prepared PostgreSQL regression tests (NOT yet executed):**
  - `tests/integration/test_postgres_resource_apis.py` (W03 `POST`/`PATCH` null/omit/zero
    + updated historical `low_stock_only` assertion reflecting approved W16 contract change).
  - `tests/integration/test_postgres_reporting_apis.py` (exclusive dashboard vs
    inclusive `/reports/low-stock`).
  - `tests/integration/test_postgres_phase_4_3_1_policies.py` (W16 full matrix incl.
    inactive, zero-threshold, reserved+unavailable, pagination-independent totals,
    sorting + W13 `AuditLog.reason`).
  - `tests/integration/test_postgres_stock_apis.py` (W13 `AuditLog.reason`, no replay dup).
  - `tests/integration/test_postgres_phase_4_2.py` (zero-diff physical count `AuditLog.reason`,
    no replay dup).
  - `tests/integration/test_postgres_operational_intelligence.py` &
    `tests/integration/test_postgres_intelligence_qa.py` (inclusive depleted restock & AI grounding).
- **W18 deferred to Phase 4.8.2C (not modified):**
  - `ResourceService._validate_threshold()` (`backend/app/services/resources.py`)
    lacks 3-place/finite check (`normalize_decimal_3()`).
  - `normalize_decimal_3()` (`backend/app/services/idempotency.py`) and request
    schemas (`backend/app/schemas/workflows.py`) lack `Numeric(14,3)` upper-bound
    overflow validation (`<= 99999999999.999`).
  - Existing W10 fingerprints and `InventoryService.apply_movement()` remain unchanged.


### W14 category dependency serialization

Section 13.5 and V09 require transaction-safe hierarchy and assignment checks,
strict active dependencies, and no cascade. Category deactivation checks active
direct child categories and active directly assigned resources. Inactive
historical links remain intact. Existing parent validation and public error
semantics are unchanged.

Category reparenting, reactivation, and deactivation already used the shared
PostgreSQL transaction advisory lock. Creation of a child, creation or category
reassignment of a resource, and resource reactivation had activity checks
without that lock. Each can introduce an active dependency concurrent with
category deactivation.

These paths now share the existing `makerspace_category_hierarchy` lock. The
order is advisory lock before any category or resource row lock in the
operation. Checks use scalar database fields, and hierarchy-sensitive row locks
refresh ORM instances. Reparenting flushes its mutation inside the transaction
so subsequent same-session operations see it with autoflush disabled. The lock
is retained through the caller's commit or rollback. Root-only category
creation, category metadata changes, resource metadata updates without a
category field, and resource deactivation do not create active dependencies.
Application sessions use PostgreSQL's default READ COMMITTED isolation. A
caller composing several write services in one transaction must keep the same
lock order.

Focused database-independent checks passed (17 tests). Scoped and backend-wide
Ruff passed. The PostgreSQL category API test prepares 12 cases across both
commit orders for six dependency paths. Independent runtime connections and
savepoints keep the winning HTTP transaction open while an observer confirms
the competing backend is waiting on its advisory lock. The tests check the
existing 409 codes, resulting hierarchy and resource state, and winner-only
audit effects. PostgreSQL execution remains pending.


### Phase 4.8.2C W18 exact inventory quantities

Resource on-hand, reserved, allocated, unavailable and threshold fields and
the movement quantity and eight before/after snapshots use NUMERIC(14,3).
The signed storage range is -99999999999.999 through 99999999999.999.
Physical counts have no separate numeric column. Their observed quantities
must fit the same range, and changed counts persist the resulting balance
and the absolute movement magnitude. The service validates finite values and
up to three significant fractional places. Trailing zeros and otherwise
valid exponent notation remain accepted. Non-consumable stock and thresholds
retain existing integer constraints. No new per-unit precision policy applies.

The request and response schemas are unchanged. Decimal values continue to
serialize as strings in inventory responses. Create threshold omission
defaults to zero. PATCH omission preserves the existing threshold, explicit
null returns 422, and zero and nullable description/location clearing remain
supported.

W10 uses the existing fixed-three-place canonical strings, including signed
zero, and unchanged fingerprint fields, scopes and hashing. Pre-change
digests for all five mutation handlers match the focused tests. Historical
formatter behavior is preserved for lookup even where the old Decimal
context could collapse a tiny nonzero value to zero. Stricter storage
validation runs only for new writes after replay lookup and the legacy
barrier. W11 retrieves stored results as before. Arithmetic and lifecycle
validation are not rerun for committed replay.

The five mutation paths read current locked resource counters. The shared
movement service validates deltas, movement magnitude and all persisted
counter results before changing balances or revision or enqueuing a ledger
row. Asset registration checks its prospective on-hand balance before
inserting the asset. Expected numeric validation uses existing HTTP 422
VALIDATION_ERROR handling. Sign, sufficiency, lifecycle, and transaction
ownership remain unchanged. The same movement invariant covers request
approval/reservation/release/cancellation, allocations/checkout or issue,
returns, damage and maintenance. Those workflows retain their existing
business rules.

For finite valid persisted states, reserved + unavailable <= on-hand is both
a database constraint and a service invariant. Available is therefore
nonnegative, and out-of-stock == 0 and <= 0 select the same finite valid
states. Allocated is not subtracted again. Replenishment rules remain
inclusive. This source verification did not inspect stored data.

Sequential guarded unit runs passed 41 new tests, 119 existing requested
regressions, and 3 shared inventory service tests. Scoped and backend-wide
Ruff passed. Prepared PostgreSQL cases cover exact threshold persistence,
range/scale and null rejection, receipt and correction overflow, asset and
count boundaries, negative adjustment sufficiency, unchanged loser effects,
unknown outcome after rejection, and exact replay after later balance changes.
PostgreSQL verification remains pending.


### Phase 4.8.2E consolidated runtime verification (19/19 PG + 163/163 focused)

Following the independent Phase 4.8.2D W18 review (`0` P0, `0` P1 defects;
six pre-change SHA-256 fingerprint constants independently verified), executed
controlled runtime verification with **zero production source edits**.

- **Narrow test-only additions (no production edits):**
  - `tests/integration/test_postgres_phase_4_2.py`: added zero-diff historical
    rounded replay compatibility (`0.000` committed count replayed with
    `1E-1000030` → `200 replayed=true`, zero extra effects; new key with
    `1E-1000030` → `422 VALIDATION_ERROR` + W11 `unknown`), non-consumable
    fractional physical count (`99999999998.5` → `422 VALIDATION_ERROR`), and
    direct fixture assertions that `reserved_qty == 0` and
    `unavailable_qty == 0` before resetting `cons2_id`/`machine_id` counters.
  - `tests/integration/test_postgres_resource_apis.py`: added `POST /resources`
    threshold rejections for `"0.0001"`, `"100000000000"`, and JSON string
    `"NaN"` (`422 VALIDATION_ERROR`, zero created rows or `resource.created`
    audits).
- **Database safety gates (`20/20` passed, read-only verifier before A1 and
  after every suite):** `makerspace_v2_test` (`127.0.0.1:5433`,
  `inet_server_port()=5432`), roles `makerspace_v2_test_user` /
  `makerspace_v2_test_runtime` (`rolsuper=false`, `rolcreaterole=false`,
  `rolcreatedb=false`, `rolbypassrls=false`, `memberships=[]`), revision
  `d5e2a8c1f409`, `29` public base tables (`28` app tables at `0` rows,
  `alembic_version=1`), and append-only `SELECT, INSERT` only on
  `inventory_movements` and `idempotency_records` (owned by
  `makerspace_v2_test_user`).
- **Group A — Inventory regression (`10/10` suites, `15/15` pytest cases, exit `0`):**
  - `test_postgres_category_apis.py`: `2 passed` (`14.39s`) — CRUD + `12` W14
    advisory-lock concurrency scenarios + corrupt-ancestor closure test.
  - `test_postgres_resource_apis.py`: `1 passed` (`4.96s`) — W03/W16/W18 checks.
  - `test_postgres_movement_ledger_apis.py`: `1 passed` (`3.79s`).
  - `test_postgres_phase_4_3.py`: `1 passed` (`3.84s`).
  - `test_postgres_reporting_apis.py`: `1 passed` (`4.06s`) — exclusive
    dashboard vs inclusive `/reports/low-stock`.
  - `test_postgres_phase_4_2.py`: `3 passed` (`17.77s`) — W10/W11/W13/W18 +
    historical rounded replay + actor prefix isolation.
  - `test_postgres_stock_apis.py`: `1 passed` (`5.24s`) — W13 `AuditLog.reason`.
  - `test_postgres_asset_apis.py`: `3 passed` (`5.68s`) — incl. both
    deterministic asset uniqueness races (`asset_tag`, `serial_number`).
  - `test_postgres_phase_4_3_1_policies.py`: `1 passed` (`4.45s`) — full W16
    matrix + W13 inactive corrections & `AuditLog.reason`.
  - `test_postgres_phase_4_1_hardening.py`: `1 passed` (`3.69s`).
- **Group B — AI & operational intelligence (`2/2` suites, `2/2` pytest cases, exit `0`):**
  - `test_postgres_operational_intelligence.py`: `1 passed` (`2.69s`) —
    depleted (`available=0`) consumable included in restock query.
  - `test_postgres_intelligence_qa.py`: `1 passed` (`2.89s`) — mocked Ollama
    router only; zero external LLM calls; depleted consumable grounded in AI
    restock answer.
- **Group C — Shared workflows (`7/7` suites, `73/73` pytest cases, exit `0`):**
  - `test_postgres_group_a_services.py`: `7 passed` (`1.04s`).
  - `test_postgres_group_b_services.py`: `4 passed` (`1.39s`).
  - `test_postgres_group_c_services.py`: `4 passed` (`3.04s`).
  - `test_postgres_workflow_apis.py`: `1 passed` (`4.77s`).
  - `test_postgres_operations_apis.py`: `1 passed` (`6.16s`).
  - `test_postgres_inventory_allocation_integrity.py`: `32 passed` (`1.72s`).
  - `test_postgres_maintenance_damage_project_integrity.py`: `24 passed` (`1.63s`).
- **Final DB-independent focused unit regression (`8` commands, `163/163` cases, exit `0`):**
  - `test_inventory_numeric_bounds.py`: `41 passed` (`8.11s`).
  - `test_phase_4_8_2b_alignment.py`: `12 passed` (`4.09s`).
  - `test_inventory_error_codes.py`: `27 passed` (`5.18s`).
  - `test_phase_4_2_idempotency.py` + `test_inventory_http_idempotency.py`: `39 passed` (`5.22s`).
  - `test_inventory_outcome_recovery.py`: `23 passed` (`6.91s`).
  - `test_category_dependency_lock.py`: `13 passed` (`2.45s`).
  - `test_security_hardening.py`: `5 passed` (`4.07s`).
  - `test_group_a_services.py`: `3 passed` (`2.54s`).
- **Warnings:** Expected `StarletteDeprecationWarning` (`httpx` with
  `starlette.testclient`) on HTTP `TestClient` suites only; zero test failures
  or skips.
- **Static checks:** Backend-wide Ruff (`All checks passed!`), AST +
  duplicate-test checks clean on the two modified integration files, and
  `git diff --check` exit `0`.
- **Disposition & remaining limitations:** W03, W13, W16, and W18 have runtime
  PostgreSQL acceptance alongside preserved W04/W10/W11/W14. Direct
  numeric-overflow rollback tests were executed on inventory mutations (Group C
  establishes normal shared-workflow regression compatibility, not dedicated
  overflow injection on every non-inventory workflow). `test_postgres_group_e_privileges.py`,
  full backend pytest, consolidated `frontend-integration-handoff.md`, native
  R01, R02, final API freeze, and PR #5 merge approval remain pending.


### Phase 4.8.3D revision validation and parsing precedence

The receipt, adjustment and physical-count handlers shared a revision parser
that used `isdigit()` before calling `int()`. Superscript two passed the
first check but raised `ValueError`. A 5,000-digit decimal string, including
one made entirely of zeros, also raised `ValueError` under the existing
4,300-digit Python limit. Both exceptions bypassed the inventory validation
error mapping. The parser also accepted values above the signed PostgreSQL
BIGINT range.

The corrected parser accepts integers from 0 through 9223372036854775807 and
strings of Unicode decimal digits in that range. Surrounding whitespace and
leading decimal zeros remain supported. Arabic-Indic, fullwidth and mixed
decimal digits retain their prior canonical ASCII revision strings. The
existing interpreter decimal-string length limit is checked before conversion,
and at most 19 significant digits reach `int()`. Unsupported numeric
characters, malformed or fractional strings, negative values, and overflow
return the existing 422 `VALIDATION_ERROR` response. The request schemas and
their existing coercion rules did not change.

Pre-change full-handler fingerprints matched the checked replay requests on
all three routes. Valid stale revisions still return 409
`STALE_INVENTORY_REVISION`; no current-state checks moved ahead of committed
lookup. Focused HTTP tests with database dependency doubles verified that
rejected revisions did not reach lookup, row locks, business writes, audit
logging or outcome persistence. Malformed JSON returned a 422
`VALIDATION_ERROR` array before session resolution. The matching tests with
parsed JSON, invalid fields and missing CSRF returned 403 `CSRF_INVALID`.
No FastAPI parsing or security dependency changed.

Sequential guarded commands used `uv run --no-sync --project backend pytest
-c backend/pyproject.toml <files> -q` with dotenv and database access blocked:

| Files under `tests/backend/` | Collected and passed | Pytest time | Exit |
| --- | ---: | ---: | ---: |
| `test_inventory_revision_validation.py` | 57 | 8.64 s | 0 |
| `test_phase_4_2_idempotency.py`, `test_inventory_http_idempotency.py` | 39 | 3.94 s | 0 |
| `test_inventory_outcome_recovery.py` | 23 | 5.69 s | 0 |
| `test_inventory_error_codes.py` | 27 | 4.39 s | 0 |
| `test_inventory_numeric_bounds.py` | 41 | 4.97 s | 0 |
| `test_security_hardening.py` | 5 | 3.06 s | 0 |

Backend-wide Ruff and `git diff --check` passed. PostgreSQL was not accessed.
A future isolated runtime run should confirm unchanged ledger, audit, revision
and durable-outcome state for the rejected revision cases, plus stale 409 and
stored replay across all three routes. The consolidated frontend handoff was
unchanged by this phase.


### Phase 4.8.3H guarded offline OpenAPI verification

Generated an offline OpenAPI **3.1.0** snapshot in an isolated scratch script
outside the repository (`uv --directory backend run --no-sync python -B`)
without `TestClient`, HTTP requests, ASGI lifespan, Uvicorn, dotenv loading,
database engines/connections, network access, native FAISS/Neo4j/psycopg loads,
or repository writes.

- **Snapshot SHA-256:** `d7932a68a3e86877a7ab6db6a288c28f5d5dbc8c0e683e1fa452a62be926884c` (`399,330` bytes, `99` paths, `146` component schemas; stored outside Git in scratch).
- **Guard counters:** `blocked_env_reads=0`, `blocked_writes=0`, `blocked_db=0`, `blocked_network=0`, `blocked_native_imports=0`; `loaded_prohibited_modules=[]`.
- **Route reconciliation:** `21` top-level `app.routes` entries (`4` built-in docs routes + `17` `_IncludedRouter` wrappers) flattening to **`114`** OpenAPI operations (`28` Inventory + `8` adjacent Inventory-related + `78` other); zero missing `/api/v1` routes against `frontend-integration-handoff.md` (SHA-256 `c1a4b53af3e402a3999706ffafd36ec6eba4dda5e1d3124aca7d991ca611a736`). Confirmed plural `/physical-counts`, continuous W11 `/operations/{operation}/outcome`, and array responses on `/roles` and `/permissions`.
- **Discrepancies:** **`0` P0, `0` P1**; documented `5` P2 and `2` P3 OpenAPI-expressiveness/runtime-overlay limitations (e.g., W11 `Idempotency-Key` `required: false` / `array[string] | null`, defaulted/nullable fields omitted from OpenAPI `required`, unpatterned `Decimal`/`expected_revision` inputs, absent `securitySchemes`/non-`422` errors, plain-string response enums, `201`-only default on replayable mutations, and nullable-but-ignored optional PATCH fields). Zero repository files were modified.


### Phase 4.8.3I targeted PostgreSQL revision acceptance

Added one new integration test function,
`test_phase_4_8_3i_revision_acceptance_matrix`, plus helper
`_business_state_snapshot()` and `_to_arabic_indic()` in
`tests/integration/test_postgres_phase_4_2.py` (no production changes, no edits
to `frontend-integration-handoff.md`, no changes to existing helpers or tests).

- **Pre-execution & post-execution database safety gates (read-only, passed before and after):**
  `127.0.0.1:5433` / `makerspace_v2_test`, owner `makerspace_v2_test_user` and runtime `makerspace_v2_test_runtime` (`rolsuper=false`, `rolcreatedb=false`, `rolcreaterole=false`, `rolbypassrls=false`, zero role memberships on both), migration revision `d5e2a8c1f409`, `29` public base tables, `28` application tables at **`0` rows**, `1` `alembic_version` row, all three append-only tables (`audit_logs`, `inventory_movements`, `idempotency_records`) owned by `makerspace_v2_test_user` with runtime privileges strictly `SELECT, INSERT` (`UPDATE`/`DELETE`/`TRUNCATE` all `False`).
- **Executed command:**
  `uv run --no-sync --project backend pytest -c backend/pyproject.toml tests/integration/test_postgres_phase_4_2.py -q`
- **Result:** **`4` passed, `0` failed, `0` skipped, `0` deselected, `1` warning (`StarletteDeprecationWarning`) in `14.12s` (exit `0`)** — `3` existing pytest cases + **`1`** new pytest case (`test_phase_4_8_3i_revision_acceptance_matrix`).
- **Nested scenario coverage inside the new pytest case** *(not inflated into separate pytest counts)*:
  - **Invalid revisions (`9` scenarios — `3` routes × `3` forms):** superscript `"\u00b2"`, `"9" * (sys.get_int_max_str_digits() + 1)`, and `9223372036854775808` across `receipts`, `adjustments`, and `physical-counts` with fresh keys → `422 VALIDATION_ERROR`, exact unchanged `_business_state_snapshot()` (all 4 resource counters, `inventory_revision`, full movement rows, non-`auth.*` business audit rows, full `idempotency_records` rows), W11 outcome `unknown`.
  - **Valid stale revisions (`6` scenarios — `3` routes × `2` forms):** `"0"` and `"9223372036854775807"` against lower fixture revision with fresh keys → `409 STALE_INVENTORY_REVISION`, exact unchanged `_business_state_snapshot()`, W11 outcome `unknown`.
  - **Committed replay (`3` route cycles, `6` stale replays):** valid commit (`201`, `replayed=false`) → W11 `committed` (`target_type="resource"`, `target_id=cons_id`, `original_status=201`, exact `original_response`) → separate advancing `stock_receipt` → replay with padded ASCII revision (`"  000{rev} "`) and Arabic-Indic Unicode decimal revision (`"\u0660\u0660..."`) → `200`, `{**orig_json, "replayed": true}`, zero additional business effects, unchanged W11 `committed` record.
  - **Zero-difference physical count (`1` cycle, `2` stale replays):** `200`, `no_change=true`, `movement=null`, `replayed=false`, unchanged revision, `inventory.physical_count_verified` audit (`AuditLog.reason` + `after_data.reason`), `expires_at=None`, W11 `committed` (`original_status=200`), separate advancing receipt, then padded ASCII and Arabic-Indic replays returning `200`, `replayed=true` with zero additional effects.
- **Evidence separation:** Historical Phase 4.8.2E (`253/253` targeted) and Phase 4.8.3D (`192/192` overlapping guarded unit runs) remain separate records and are **not** aggregated with this `4`-test PostgreSQL execution.
- **Remaining limitations & release gates:** Transport-only oversized bare JSON integer token edge (identified in Phase 4.8.3F) remains pending for a separate isolated DB-independent check if required; serialized-resource UI exposure policy; joint API freeze; controlled backend branch sync; live frontend acceptance; full backend regression; dedicated `test_postgres_group_e_privileges.py` run; R01/R02 reliability disposition; live Ollama verification; external Downloads spec wording reconciliation; PR #5 approval and merge.

### Phase 4.8.3K-A asset metadata and serialized allocation integrity

**Pre-fix reproduction.** Focused offline regression tests ran before production
changes. Six combined metadata cases covered `damaged` and `unusable` to
`new`, `good`, and `fair`. Six allocation cases covered both unsafe conditions
on direct available assets and on available or reserved request-backed assets.
All 12 failed as expected because the service did not raise `ConflictError`
(`29` deselected, `1.63 s`, exit `1`). Tests used SQLAlchemy model instances
with an in-memory session double. This was service-level reproduction.

**Corrections.** `AssetService.update_asset_metadata()` compares the original
locked condition with the proposed condition before any writes. An unsafe to
operational transition now yields `409 LIFECYCLE_CONFLICT` and directs callers
to the authorized restoration workflow. `_lock_and_claim_asset()` checks
`NON_OPERATIONAL_CONDITIONS` on the locked asset before claiming it. Both direct
allocation and request-backed checkout use the shared helper and retain their
existing HTTP `409` detail response and handler-owned rollback.

**Focused offline execution.** The commands below use a guarded Python runner
on standard input and the existing environment. The runner disables dotenv and
blocks SQLAlchemy pool connections and psycopg connection entry points. It invokes
pytest with `-c backend/pyproject.toml -p no:cacheprovider` and disables plugin
autoload. `$phaseCache` points to writable scratch space outside the repository.

```powershell
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_asset_allocation_integrity.py -k 'rejects_combined_restoration or rejects_unsafe_condition_in_both_callers'
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_asset_allocation_integrity.py tests/backend/test_group_a_services.py tests/backend/test_group_b_services.py tests/backend/test_phase_4_1_hardening.py tests/backend/test_workflow_apis.py tests/backend/test_inventory_error_codes.py
```

The second command passed `81` cases in `4.94 s`, exit `0`, with one existing
`StarletteDeprecationWarning` about `httpx` with `TestClient`. The total includes
`43` new lifecycle cases and `38` existing allocation, booking, schema and W04
cases. The pre-fix failures are recorded separately. Existing W10/W11 unit
tests do not call either changed function. Existing asset metadata integration
cases remain pending PostgreSQL acceptance.

**Preserved behavior.** Metadata tests cover combined and sequential edits,
condition-only and bookability-only attempts, terminal restrictions, omission
and explicit null, permitted condition transitions, clearable fields, and
usage-mode and duration rules. Allocation tests preserve quantity, ownership,
status and active-allocation checks, and confirm operational nonbookable assets
can still be allocated. Rejected tests assert unchanged asset fields, counters,
revision and request-item state where applicable, with no allocation, movement,
business audit or notification writes. Services retain caller-owned transactions.

**Static verification.** Changed-file Ruff lint, AST compilation and
`git diff --check` passed. Ruff format passed for `allocations.py` and the new
test file. `assets.py` has two pre-existing formatting hunks. The formatter
produced the same diff against the exact pre-edit bytes and the updated file.

**Pending acceptance and separate decisions.** PostgreSQL lifecycle acceptance
must verify the real locked reads, rejection without business writes, preserved
valid edits and serialized checkouts, and transaction behavior. Inactive-parent
retirement runtime acceptance and historical non-consumable replay acceptance
remain pending. Damage resolution and maintenance completion restoration
eligibility, active or partially returned allocation checks in authorized
restoration, and restoration lock ordering are deferred. The consumable-only
aggregate mutation policy remains subject to joint confirmation. Dedicated
privilege verification, the isolated frontend integration environment, and
final API freeze remain open.

### Phase 4.8.3K-B aggregate policy and authorized restoration integrity

**Joint decision.** New aggregate receipts, adjustments and physical counts are
consumable-only. Inactive consumable receipts and ordinary consumable adjustments
remain blocked. Inactive consumable admin corrections, loss write-offs and counts
remain eligible. Individual lifecycle movements, inactive-parent retirement,
stored historical replay and W11 remain supported under their existing rules.
Authorized availability restoration is limited to damaged or maintenance assets
with an operational condition, no open allocation, and clear sibling workflows.

**Pre-fix service reproduction.** The guarded offline run selected 40 of 121 cases.
It recorded 32 expected failures, 8 passes, 81 deselections, no skips or warnings,
2.99 s, and exit 1. Twenty-two failures confirmed operations that the new joint
aggregate policy intentionally disallows. Four confirmed restoration with an active
or partially returned allocation, four confirmed restoration from allocated or
reserved status, and two confirmed release of unavailable stock without a hold
attributable to the target asset. The last pair reproduced incorrect attribution.
Repeated calls on the same record were already blocked by terminal workflow status.
All of this evidence is from ORM instances and session doubles.

**Aggregate enforcement and recovery.** `_require_aggregate_consumable()` runs on a
locked, refreshed resource after existing input, inactive-state and revision checks.
Both stock operations and physical counts reject ineligible types with
`422 VALIDATION_ERROR` before movement, audit or durable writes, including zero-difference
counts. Route handlers and fingerprints were preserved. Synthetic pre-policy records
verified HTTP 200 exact replay, stored W11 status and response, changed-payload and
target conflicts, revoked permissions, and legacy reconciliation. The cases cover
receipt, adjustment, changed physical count and zero-difference physical count.

**Restoration and stock effects.** Damage resolution and maintenance completion
may commit workflow status, audit and applicable notification without restoring
availability. The locked asset must be damaged or in maintenance, its retained or
explicitly restored condition must be operational, sibling damage and maintenance
must be clear, and neither active nor partially returned allocations may exist.
Damage intake and maintenance scheduling do not record unavailable stock. A damaged
or maintenance return can record an asset-linked unavailable hold. Release uses the
target's net unavailable delta in the append-only movement ledger, including earlier
releases from either workflow. No recorded hold means a status-only restoration
with no movement or revision increment. A single backed hold produces one existing
`maintenance_complete` movement, releases one unavailable unit and advances revision
once. Unexpected target net values or insufficient parent stock to back the recorded
positive unit holds leave the asset and counters unchanged. This is a safeguard for
inconsistent ledger evidence and does not repair historical data. Pooled completion
does not restore an asset. Terminal status, sibling checks and serialized writers
prevent repeat release. No shared movement arithmetic or transaction ownership changed.

**Lock order and fresh state.** Both linked completion paths read reference IDs, then
lock the parent with PostgreSQL `FOR NO KEY UPDATE`, lock the asset `FOR UPDATE`, and
lock and recheck the report/job. The parent mode conflicts with counter writers and
permits the key-share FK checks used by asset-first intake/scheduling. The prior
asset-before-parent restoration order could conflict with allocation or retirement.
Request-backed allocation can hold its request item before parent/asset. Returns can
hold an allocation before parent/asset. Restoration uses plain reads for open
allocations and siblings and does not wait for those rows' write locks. Intake and
scheduling retain their existing asset-first paths. The phase does not establish
global lock-order safety for other workflow pairs. Asset, parent and workflow
refreshes are targeted at examined entry points before writes to the refreshed rows.
Other lock callers retain the default. These conclusions are source-derived and
were not reproduced with concurrent PostgreSQL transactions.

**Offline commands and results.** The same database- and dotenv-blocking stdin runner
as K-A disables pytest plugin autoload and adds `-c backend/pyproject.toml -p
no:cacheprovider`. `$phaseCache` is writable scratch outside the repository.

```powershell
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_aggregate_restoration_integrity.py -k '(nonconsumable_aggregate_policy and (receipt or admin_correction or loss_write_off or count) and take_away) or restoration_blocked_by_open_allocation or restoration_rejects_ineligible_source_state or restoration_does_not_release_another_units_stock'
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_aggregate_restoration_integrity.py tests/backend/test_historical_nonconsumable_recovery.py tests/backend/test_asset_allocation_integrity.py tests/backend/test_group_a_services.py tests/backend/test_group_b_services.py tests/backend/test_group_c_services.py tests/backend/test_workflow_apis.py tests/backend/test_phase_4_1_hardening.py tests/backend/test_inventory_error_codes.py tests/backend/test_phase_4_2_idempotency.py tests/backend/test_inventory_http_idempotency.py tests/backend/test_inventory_outcome_recovery.py tests/backend/test_inventory_numeric_bounds.py tests/backend/test_inventory_revision_validation.py tests/backend/test_phase_4_8_2b_alignment.py -k 'not test_openapi_inventory_key_scope'
```

The first command is the pre-fix selection documented above. The second command
initially recorded 428 passed, 1 deselected, 0 failed or skipped, 1 existing
Starlette warning, 22.14 s, exit 0. After adding the insufficient aggregate backing
check and covering inactive/stale precedence together, the final run recorded
437 passed, 1 deselected, 0 failed or skipped, 1 existing Starlette warning,
16.46 s, exit 0. These runs overlap and are reported separately. The final run
includes 183 new K-B cases, all 43 K-A cases, and the added no-commit assertion
for explicit null metadata clearing. The earlier K-A edit history shows the
two parametrized usage-mode/duration validation cases were added after the 41-case
pre-fix selection and before the 43-case final suite. Prior recorded totals stand.
Changed-file Ruff lint, AST compilation and `git diff --check` passed. Formatter
output is clean for five files, with only baseline formatting edits in the other
five files.

**Phase 4.8.3L bounded acceptance plan.** Use the isolated test database and runtime
role. Verify the target, grants, head and empty synthetic baseline before execution,
and verify cleanup and unchanged privileges afterward. Treat the following as
planned cases, with no integration test changes or runs in K-B.

1. Extend `tests/integration/test_postgres_phase_4_2.py` for both non-consumable
   types, all usage modes and activity states, receipt, ordinary adjustment,
   positive/negative correction, negative write-off, and changed/zero count.
   Use whole-number inputs and assert the approved 422 or earlier inactive/stale
   error. Preserve the accepted revision scenario. Seed synthetic pre-policy
   receipt, adjustment and changed/zero count snapshots and ledger-only evidence.
   Assert exact replay, W11 original status/body, canonical equivalents,
   changed payload/target, revoked permissions and legacy barriers.
2. Extend `test_postgres_phase_4_3_1_policies.py` and `test_postgres_stock_apis.py`
   only as needed to retain consumable success, inactive corrective exceptions,
   existing reason audit assertions, and aggregate error precedence.
3. Extend `test_postgres_asset_apis.py` for combined/sequential metadata PATCH,
   legitimate edits, and inactive-parent retirement. Check successful retirement,
   exact historical replay, dependency blockers and terminal behavior.
   Extend `test_postgres_workflow_apis.py` for direct and request-backed unsafe
   claims, successful operational nonbookable claims, and existing pooled behavior.
4. Extend `test_postgres_operations_apis.py` for both restoration workflows:
   historically backed holds, status-only cases, active and partially returned
   allocations, closed allocations, sibling blockers, allocated/reserved and
   lost/retired states, pooled workflows and repeating a completed operation.
   Verify successful job/report completion without unintended availability.
   Use separate transactions, a barrier or events, real lock-wait evidence such
   as `pg_blocking_pids`, and bounded lock/future timeouts. Exercise both meaningful
   commit orders for restoration versus allocation and retirement, overlapping
   restorations, and metadata PATCH versus a lifecycle writer. Preload state in
   a second ORM identity map to verify locked refresh after the other transaction
   commits. Include a linked intake/scheduling check for the parent lock mode.
5. Compare all four counters and revision, full asset rows, relevant movement,
   audit and durable rows, allocations/request items, damage/maintenance records,
   and notifications. For cases that close a report/job without restoring
   availability, verify the intended closure and audit independently of no stock
   or asset effects. Use `test_postgres_group_e_privileges.py` for dedicated
   runtime grants, `test_postgres_phase_4_1_hardening.py` for explicit student
   `inventory.browse`, and `test_postgres_reporting_apis.py` for an independent
   `audit.read` boundary without changing W11 permissions.

Real PostgreSQL acceptance, dedicated privileges, the isolated frontend integration
environment and final API freeze remain pending. The frontend handoff and accepted
integration tests were unchanged in this phase.

### Phase 4.8.3L-A PostgreSQL aggregate policy and historical recovery acceptance

**Scope and target.** Bounded runtime acceptance executed exclusively against
`127.0.0.1:5433` / `makerspace_v2_test` (server port `5432`, Alembic revision
`d5e2a8c1f409`, `29` public base tables / `28` application tables at `0` rows).
Owner role `makerspace_v2_test_user` performed read-only gates and synthetic
fixture setup/teardown only; runtime role `makerspace_v2_test_runtime` executed
HTTP mutations and W11 lookups. Only `tests/integration/test_postgres_phase_4_2.py`
and this verification record were modified; production code,
`test_postgres_stock_apis.py`, `test_postgres_phase_4_3_1_policies.py`, and
`docs/handoff/frontend-integration-handoff.md` were unchanged.

**Approved policy matrix enforced in PostgreSQL.**
- Active consumables: receipt, `consumable_adjustment`, `admin_correction`,
  `loss_write_off`, and `physical_count` allowed (retained in Stages A–C).
- Inactive consumables: receipt and `consumable_adjustment` rejected
  (`409 INACTIVE_RESOURCE`); `admin_correction`, `loss_write_off`, and
  `physical_count` allowed (retained in Stage C).
- Both `asset` and `reusable_tool`: all new aggregate receipt, adjustment, and
  physical-count submissions rejected (`422 VALIDATION_ERROR`, message
  `"Aggregate inventory operations..."`) across all `3` usage modes, both
  activity states, and varied individual asset record configurations, except
  where earlier input validation, inactive routine check, integer count check,
  or stale-revision precedence applies.
- Existing `test_phase_4_8_3i_revision_acceptance_matrix`,
  `test_phase_4_2_inventory_revision_and_durable_idempotency`,
  `test_shared_12_char_actor_prefix_isolation`, and
  `test_w11_operation_outcome_recovery` remained intact and passed unchanged.

**New Stage A pytest cases and nested acceptance scenarios.**
- `test_phase_4_8_3l_a_nonconsumable_aggregate_policy_matrix` (`1` pytest case):
  - `84` matrix scenarios (`2` types × `3` usage modes × `2` active states × `7`
    op variants, whole-number stock/inputs, varied linked asset states): `12`
    inactive routine ops returned `409 INACTIVE_RESOURCE`; `72` returned
    `422 VALIDATION_ERROR`.
  - `28` stale-revision precedence scenarios (`expected_revision="3"` vs `4`,
    both types × both active states × `7` ops): `4` inactive routine ops
    returned `409 INACTIVE_RESOURCE`; `24` returned `409 STALE_INVENTORY_REVISION`.
  - `4` fractional non-consumable physical-count scenarios with stale revision
    returned `422 VALIDATION_ERROR` (`"integer counted_quantity"`), preserving
    existing integer-validation precedence.
  - `8` input-validation precedence scenarios (`quantity="0"`, positive
    `loss_write_off`) returned `422 VALIDATION_ERROR` without reaching the
    aggregate guard.
  - Total: `124` nested scenarios; every rejected submission matched exact
    before/after snapshots (`on_hand_qty`, `reserved_qty`, `allocated_qty`,
    `unavailable_qty`, `inventory_revision`, `is_active`, complete
    `ResourceAsset` rows, complete `InventoryMovement` rows, non-`auth.*`
    `AuditLog` rows, complete `IdempotencyRecord` rows) and W11 returned
    `200`, `Cache-Control: no-store`, `outcome="unknown"` with all four nullable
    fields `null` (controlled fresh-key checks only). Zero-difference
    non-consumable counts produced no audit or durable rows.
- `test_phase_4_8_3l_a_historical_nonconsumable_recovery_and_legacy` (`1` pytest case):
  - `8` owner-seeded synthetic historical durable fixtures (`asset` and
    `reusable_tool` × `stock_receipt`, `stock_adjustment`/`admin_correction`,
    `physical_count` with movement, `physical_count` zero-difference), using
    authentic Pydantic response schemas (`replayed=False`), canonical
    `compute_request_hash()` fingerprints, `expires_at=None`, matching ledger
    rows (none for zero-diff), and deactivated/revision-drifted (`10`) target
    resources.
  - Verified W11 `outcome="committed"` before and after replay (exact 6-field
    response, `original_status` `201`/`200`, `original_response` retaining
    `replayed=False`, `Cache-Control: no-store`, zero business side effects).
  - Verified `24` exact replays (`8` fixtures × canonical ASCII, padded
    `"  000{rev} "`, Arabic-Indic Unicode decimal revisions) returning `200`,
    `replayed=true` ahead of both inactive lifecycle state and the
    non-consumable guard, with zero duplicate business effects.
  - Verified changed payload and cross-target `POST` / W11 `GET` return
    `409 IDEMPOTENCY_KEY_REUSED` without leaking the real target ID, wrong-actor
    W11 returns `unknown` and wrong-actor `POST` is blocked without recovery,
    separate `inventory.manage` and `inventory.read` revocations return
    `403 PERMISSION_DENIED` on both `POST` and W11 `GET`, and restoring
    permissions permits recovery again.
  - Verified `16` synthetic legacy ledger-only scenarios (`2` types × `8`
    key/operation/activity formats covering unscoped, 12-char, and full 32-char
    actor prefixes for `stock_receipt`, `admin_correction`, `loss_write_off`,
    and `physical_count`) trigger `409 LEGACY_RECONCILIATION_REQUIRED` ahead of
    the aggregate guard and return W11 `outcome="legacy_reconciliation_required"`
    (four nullable fields `null`, `Cache-Control: no-store`) with zero state
    mutation or reconstruction.

**Sequential execution log and initial fixture attempts.**
- Initial Stage A attempt (failed during new fixture setup): `5 passed, 1 failed`
  (`37.35 s`, exit `1`) — typo `on_hand_before=5, on_hand_after=5` violated
  `ck_inventory_movements_at_least_one_counter_changed`. Post-failure read-only
  gate passed (`GATE_STATUS: PASSED`, `0` rows). Fixed to `4, 5`.
- Second Stage A attempt (failed before new assertions): `5 passed, 1 failed`
  (`37.21 s`, exit `1`) — detached ORM access `res_map[rtype].id` after owner
  commit (`DetachedInstanceError`). Post-failure read-only gate passed
  (`GATE_STATUS: PASSED`, `0` rows). Fixed by capturing `res_ids[rtype]`.
- Final sequential accepted run (each using
  `uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider <suite> -v --tb=short`):
  - **Stage A** `tests/integration/test_postgres_phase_4_2.py`: `6 passed, 0 failed, 1 warning, 42.68 s`, exit `0`.
  - **Stage B** `tests/integration/test_postgres_stock_apis.py`: `1 passed, 0 failed, 1 warning, 4.69 s`, exit `0`.
  - **Stage C** `tests/integration/test_postgres_phase_4_3_1_policies.py`: `1 passed, 0 failed, 1 warning, 2.57 s`, exit `0`.
  - Total accepted pytest cases: `8 passed` (`6 + 1 + 1`), `0 failed`, `3`
    existing `StarletteDeprecationWarning` warnings across three invocations.
    Nested scenarios are counted separately and never added to pytest totals.

**Database safety gates.** All `6` read-only gates (`Preflight`,
`Post-Attempt-1`, `Post-Attempt-2`, `Gate A->B`, `Gate B->C`,
`Final Post-Stage-C`) reported `GATE_STATUS: PASSED`: exact owner/runtime
identities, revision `d5e2a8c1f409`, `29` base tables (`alembic_version=1`,
`28` app tables at `0` rows), all `29` tables owned by
`makerspace_v2_test_user`, zero elevated runtime flags or inherited memberships,
and `SELECT`/`INSERT` only (no `UPDATE`/`DELETE`/`TRUNCATE`) on `audit_logs`,
`inventory_movements`, and `idempotency_records`.

**Static verification.** `ruff check`, `py_compile`, and `git diff --check`
passed on `tests/integration/test_postgres_phase_4_2.py`. Whole-file
`ruff format --check` reported pre-existing baseline formatting diffs; no
unrelated code was reformatted.

**Deferred findings (not executed in Phase 4.8.3L-A).**
- Phase 4.8.3L-B: both authorized restoration workflows, metadata PATCH
  integrity, unsafe allocation integrity, actual multi-row ledger aggregation,
  backed/unbacked stock holds, pooled hold attribution inconsistency,
  restoration failure visibility, duplicate stock release prevention,
  inactive-parent retirement, deterministic concurrency, pre-existing
  cross-workflow deadlock hazard (`FOR UPDATE` vs asset-first FK
  `FOR KEY SHARE`), and stale ORM identity-map refresh.
- Phase 4.8.3L-C: dedicated privilege suite
  (`test_postgres_group_e_privileges.py`), explicit student `inventory.browse`
  grants (`test_postgres_phase_4_1_hardening.py`), and independent `audit.read`
  boundary (`test_postgres_reporting_apis.py`).

Final API freeze, live frontend integration, and PR #5 approval remain pending.

### Phase 4.8.3L-B.1 PostgreSQL lifecycle and ledger attribution acceptance

**Verdict: `CORRECTION REQUIRED` (stopped on Stage C Task 7 confirmed integrity defect).**

**Scope and target.** Executed exclusively against `127.0.0.1:5433` /
`makerspace_v2_test` (server port `5432`, revision `d5e2a8c1f409`, `29` base
tables, `28` app tables at `0` rows). Owner role `makerspace_v2_test_user`
performed read-only gates and synthetic setup/teardown only; runtime role
`makerspace_v2_test_runtime` executed HTTP acceptance requests. Production
code, `tests/integration/test_postgres_phase_4_2.py`, and
`docs/handoff/frontend-integration-handoff.md` were unchanged.

**Sequential execution log** (each run used
`uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider <suite> -v --tb=short`):
- **Stage A** `tests/integration/test_postgres_asset_apis.py`: `5 passed, 0 failed, 1 warning, 8.93 s`, exit `0`.
  - Preserved `test_asset_registration_metadata_update_and_retirement` and both `test_concurrent_asset_registration_uniqueness_fallback` cases.
  - Added and passed `test_phase_4_8_3l_b1_metadata_patch_integrity` (`asset` and `reusable_tool`, active/inactive parents, unsafe `damaged`/`unusable` → `new`/`good`/`fair` blocked `409 LIFECYCLE_CONFLICT` across condition-only, combined, condition-first, and bookability-first sequential bypass attempts, terminal `lost`/`retired` edits blocked `409 LIFECYCLE_CONFLICT`, full `_asset_state_snapshot()` unchanged on every rejection, legitimate operational edits, omission/`null` preservation, and nullable field clearing verified).
  - Added and passed `test_phase_4_8_3l_b1_inactive_parent_retirement` (active allocation, pending booking, planned maintenance, and open damage blockers return `409 LIFECYCLE_CONFLICT` with unchanged snapshot; clear retirement on both inactive `asset` and `reusable_tool` succeeds leaving `is_active=false`, asset `retired`, `is_bookable=false`, `max_booking_duration_minutes=null`, `on_hand_qty` `-1`, `inventory_revision` `+1`, one `retirement_disposal` movement, `asset.retired` audit, one durable record with `expires_at=null`, exact `200 replayed=true` replay, W11 `committed` original response with `Cache-Control: no-store`, and new-key repeat blocked `409 LIFECYCLE_CONFLICT`).
- **Stage B** `tests/integration/test_postgres_workflow_apis.py`: `2 passed, 0 failed, 1 warning, 3.59 s`, exit `0`.
  - Preserved `test_requests_allocations_returns_inventory_and_concurrency`.
  - Added and passed `test_phase_4_8_3l_b1_serialized_allocation_integrity` (direct allocation rejects `damaged`/`unusable` `available` assets `409`; request-backed checkout rejects `damaged`/`unusable` `available` and `reserved` assets `409`; full `_workflow_state_snapshot()` unchanged across counters, revision, assets, allocations, request items, movements, non-`auth.*` audits, durable records, and notifications; legitimate operational nonbookable direct/checkout claims succeed `201`; pooled checkout and good return unchanged).
- **Stage C** `tests/integration/test_postgres_operations_apis.py`: `2 passed, 2 failed, 1 warning, 7.59 s`, exit `1` — **STOPPED per Task 7 & Failure Protocol B; no rerun performed.**
  - `test_bookings_damage_maintenance_end_to_end_and_concurrency`: `PASSED`.
  - `test_phase_4_8_3l_b1_real_ledger_attribution_a_to_l`: `PASSED` (real PostgreSQL `NUMERIC(14,3)` aggregation, zero mocks, both workflows and both non-consumable types across scenarios `A`–`L`, repeat-completion `409` duplicate release prevention, and Task 8 diagnostic visibility checks: HTTP `200` closure with exact existing response schema and `AuditLog.after_data["asset_restored"] == False` on unbacked/inconsistent ledger evidence).
  - `test_phase_4_8_3l_b1_restoration_eligibility_and_closure`: `FAILED` (`KeyError: 'maint_no_restore'` at line `986`, a test-dict key typo for `cases['maintenance_no_restore']` during the final closure-without-restore loop; all preceding eligibility assertions passed). Left unedited after stopping on the confirmed integrity defect below.
  - `test_phase_4_8_3l_b1_pooled_attribution_probe` (Task 7, P3-1): **`FAILED — CONFIRMED INTEGRITY DEFECT`**.
    - Synthetic inconsistent historical state (no constraint bypasses; legitimate `damage_mark_unavailable` rows using non-contiguous `0->1` snapshots representing drifted/stale history, not assumed to exist in any operational database): `reusable_tool`, `on_hand_qty=2.000`, `unavailable_qty=1.000`, `inventory_revision=2`, `asset_id=None` net `+1`, `target_asset` (`damaged`/`damaged`) net `+1`, open `DamageReport`.
    - Request: `POST /api/v1/damage-reports/7b93e286-674b-4446-aa37-6fb01a91be95/resolve` (`status="resolved"`, `restore_asset_if_clear=True`, `restored_condition="good"`).
    - Observed HTTP `200 OK` (exact existing schema, no `asset_restored` field):
      - Counters before: `(on_hand=2.000, reserved=0.000, allocated=0.000, unavailable=1.000, rev=2, is_active=True)`.
      - Counters after: `(on_hand=2.000, reserved=0.000, allocated=0.000, unavailable=0.000, rev=3, is_active=True)` — released the remaining unavailable unit, leaving the pooled obligation unbacked.
      - Asset before → after: `('damaged', 'damaged')` → `('available', 'good')`.
      - Movement added (`2 -> 3`): `id=734a6e9e-07ea-4293-bc3a-02955bd655aa`, `maintenance_complete`, `asset_id=60949aa4-321c-4176-81e5-1e0e9308e1a3`, `quantity=1.000`, `unavailable_before=1.000`, `unavailable_after=0.000`, `reference_type='damage_report'`, `reference_id=7b93e286-674b-4446-aa37-6fb01a91be95`.
      - Audit added: `id=546a5f99-c1f9-4760-b136-b4589d58e1a9`, `damage_report.resolved`, `before={'status': 'open'}`, `after={'status': 'resolved', 'asset_restored': True}`, `reason='Probe resolution'`.
    - Root cause in source: `restore_asset_if_eligible()` in `backend/app/services/damage.py:109-118` filters `InventoryMovement.asset_id.is_not(None)` when computing `total_held`, omitting pooled (`asset_id IS NULL`) positive net holds.
    - Not masked, skipped, xfailed, weakened, or marked accepted; no production edits or historical repair performed.

**Restoration diagnostic visibility (Task 8).** Confirmed in Scenarios `H` and `I`: HTTP `200` closure responses match exact existing `DamageReportResponse` / `MaintenanceRecordResponse` schemas without `asset_restored` or diagnostic status; only `AuditLog.after_data["asset_restored"]` records `False`. HTTP `200` closure must not be treated as proof of asset restoration.

**Database safety gates.** All `4` read-only gates (`Preflight`, `Gate A->B`, `Gate B->C`, `Post-Stage-C Failure Gate`) returned `GATE_STATUS: PASSED`: exact owner/runtime identities, revision `d5e2a8c1f409`, `29` base tables (`alembic_version=1`, `28` app tables at `0` rows), full ownership by `makerspace_v2_test_user`, zero elevated flags/memberships, and `SELECT`/`INSERT`-only runtime privileges on `audit_logs`, `inventory_movements`, and `idempotency_records`.

**Static verification.** `ruff check`, `py_compile`, and `git diff --check` passed on all three modified test files. Whole-file `ruff format --check` reported pre-existing baseline formatting diffs; unrelated code was not reformatted.

**Deferred items (not executed).**
- Phase 4.8.3L-B.1 follow-up (after fixing P3-1 in production and the `maint_no_restore` test-dict key typo): re-run Stage C (`test_postgres_operations_apis.py`).
- Phase 4.8.3L-B.2 (concurrency): restoration vs allocation, restoration vs retirement, overlapping concurrent restoration, metadata `PATCH` vs lifecycle changes, dependency insertion races, stale ORM identity-map refresh, pre-existing `FOR UPDATE` vs asset-first FK `FOR KEY SHARE` deadlock hazard, deterministic lock-wait evidence, and both commit orders.
- Phase 4.8.3L-C: `test_postgres_group_e_privileges.py`, explicit student `inventory.browse` (`test_postgres_phase_4_1_hardening.py`), and independent `audit.read` boundary (`test_postgres_reporting_apis.py`).

Final API freeze, live frontend integration, and PR #5 approval remain pending.

### Phase 4.8.3L-B.1a pooled stock attribution correction

**Disposition: ready for bounded PostgreSQL reacceptance.** The failed L-B.1
runtime verdict and its four database safety gates remain historical evidence.
In the mandatory probe, schema-valid, non-contiguous synthetic snapshots recorded
one individual hold plus one NULL-linked hold against unavailable stock of one.
The old aggregate excluded the NULL group and released the only backed unit,
changing the target to available and advancing the revision. The probe models
historical drift and establishes no equivalent state in the operational database.

**Ledger semantics and correction.** Unavailable delta is the exact
`unavailable_after - unavailable_before` from each movement, not the movement
quantity or label. Damaged and maintenance returns can add unavailable stock to
an individual asset or a resource-level allocation without an asset. Damage
intake and maintenance scheduling do not create holds. Existing restoration
releases a unit with its asset ID. A historical NULL-linked row can be pooled or
unattributed and can carry a positive, negative or zero delta. Neither its
movement type nor a positive net supplies individual ownership. A signed
`+1,-1` history in that same resource-level bucket records zero net outstanding.

The shared restoration helper now groups by asset ID including the single NULL
bucket for the locked resource. `HAVING SUM(delta) > 0` filters after grouping.
Summing the remaining positive nets prevents negative balances from offsetting
other buckets. The separate exact target net check remains in place. A net-zero
target can still transition without a release. A backed target net of one releases
one unit, preserving backing for the remaining buckets. Insufficient backing or
an invalid target net preserves the asset, all counters and revision. Otherwise
valid closure still completes and audits `asset_restored=false` when blocked.
The calculation uses existing PostgreSQL NUMERIC snapshots and leaves movement
types, idempotency, schema and transaction ownership unchanged. Parent, asset,
and report/job locking remain as in K-B. No historical ownership or repair is
inferred from these aggregates.

**Guarded offline regression.** Used the existing dotenv- and database-blocked
stdin runner. It sets the backend import path, disables pytest plugin autoload,
and invokes pytest with `-c backend/pyproject.toml -p no:cacheprovider`.
`$phaseCache` points to writable scratch outside the repository.

```powershell
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_aggregate_restoration_integrity.py -k insufficient-pooled-backing
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_aggregate_restoration_integrity.py tests/backend/test_group_c_services.py tests/backend/test_operations_apis.py tests/backend/test_asset_allocation_integrity.py tests/backend/test_inventory_models.py tests/backend/test_inventory_numeric_bounds.py tests/backend/test_group_a_services.py tests/backend/test_group_b_services.py tests/backend/test_workflow_apis.py
```

The pre-fix run collected 207, selected four, and failed all four expected cases
across both workflows and both non-consumable types (203 deselected, 0 passed or
skipped, no warnings, 1.00 s, exit 1). The session double evaluated the grouping
and pre-fix NULL filter against individual Decimal movement snapshots. The final
run collected and executed 310, all passed (0 failed, skipped or deselected,
one existing Starlette TestClient deprecation warning, 3.47 s, exit 0). The
runs overlap. Existing restoration cases and 36 new matrix cases cover backed
and unbacked pool holds, balanced and negative unattributed history, target net
zero, independent asset holds, repeated cycles, and duplicate closure protection.
Ruff lint, scoped formatting, three-file AST compilation and `git diff --check`
passed. Whole-file format warnings in the production and operations files are
outside the changed blocks.

**Prepared PostgreSQL reacceptance.** The operations eligibility test now uses
the defined `maintenance_no_restore` key. The mandatory
`test_phase_4_8_3l_b1_pooled_attribution_probe` retains the original drift history
and is prepared as eight cases spanning both workflows and four ledger histories.
The assertions check the closure response and persisted status, exact blocked
asset/counter/revision/ledger snapshots, business audit, the sole permitted release
where backed, and repeated completion. The actual-ledger A–L cases are unchanged.

For L-B.1b, run only the complete `tests/integration/test_postgres_operations_apis.py`
against the isolated test DB, including the previously passing operations test,
corrected eligibility closure case, A–L and all probe parameters. Reuse full
read-only pre/post gates: exact test DB/port and role identities, expected revision
and table counts, empty synthetic application tables, restricted role flags and
memberships, owner checks and runtime append-only grants. Repeat the post-run
gate on failure and preserve results. The accepted asset and workflow suites
do not call the changed aggregation in their exercised cases. No repeat of
aggregate, revision or historical replay acceptance is required by this diff.

No integration test, database operation, or concurrency acceptance ran in
L-B.1a. The deferred cross-workflow deadlock hazard, dedicated privileges and
release gates remain open.

### Phase 4.8.3L-B.1b PostgreSQL pooled attribution and restoration reacceptance

**Verdict: `POSTGRESQL LIFECYCLE AND LEDGER REACCEPTANCE PASSED`.**
Historical Phase 4.8.3L-B.1 failure evidence and Phase 4.8.3L-B.1a correction
evidence remain preserved above.

**Baseline and target.** Verified branch `feature/phase-4-inventory-backend`,
`HEAD` `093de0c1818da8c9198bce31e5f6e19b111a8f35`, `0` staged changes, `32`
modified tracked + `13` untracked (`45` total), and all `8` expected SHA-256
values matched. Executed exclusively against `127.0.0.1:5433` /
`makerspace_v2_test` (server port `5432`, revision `d5e2a8c1f409`, `29` base
tables, `28` app tables at `0` rows) using `makerspace_v2_test_user` for
read-only gates and synthetic setup/teardown and `makerspace_v2_test_runtime`
for HTTP acceptance. Only this verification record was modified; production
code, all test files, and `docs/handoff/frontend-integration-handoff.md` were
unchanged.

**Exact command and result.**
```powershell
uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider tests/integration/test_postgres_operations_apis.py -v --tb=short
```
- Collected/executed: `11` pytest cases (`0` skipped/deselected).
- Result: **`11 passed, 0 failed, 1 warning, 16.03 s`, exit `0`** (existing
  `StarletteDeprecationWarning` for `httpx` with `TestClient`).
- No fixture corrections or reruns were required.

**Acceptance breakdown.**
- `test_bookings_damage_maintenance_end_to_end_and_concurrency`: `PASSED`.
- `test_phase_4_8_3l_b1_restoration_eligibility_and_closure`: `PASSED`
  (including the corrected `maintenance_no_restore` key case verifying failed
  inspection leaves status `damaged`; covers invalid `restored_condition`
  `422`, unsafe condition without explicit condition, explicit valid condition,
  inactive parent, `active` and `partially_returned` allocation blockers vs
  `returned` closed allocation, sibling `investigating`/`in_progress` blockers,
  ineligible `allocated`/`reserved`, terminal `lost`/`retired` with condition
  preserved, `restore_asset_if_clear=False`, `written_off`, `conditional_hold`,
  and exact existing HTTP response key sets). Minor coverage note:
  eligibility mostly seeds `reusable_tool` (alternating `asset`/`reusable_tool`
  in `explicit_cond`), and closure-without-restore cases seed initial
  `condition="good"`.
- `test_phase_4_8_3l_b1_real_ledger_attribution_a_to_l`: `PASSED` (real
  PostgreSQL `NUMERIC(14,3)` aggregation across both workflows and both
  non-consumable types, scenarios `A`–`L`, duplicate-release prevention `409`,
  and status-only restorations emitting no movement or revision increment).
- `test_phase_4_8_3l_b1_pooled_attribution_probe` (`8` parametrized cases, all
  `reusable_tool`, real `NUMERIC(14,3)` aggregation, zero mocks):
  - `insufficient-pooled-backing` (`damage`, `maintenance`): target `+1`,
    other `0`, `NULL` `+1`, parent `unavailable=1` → workflow closed `200`,
    asset stayed `damaged`/`damaged`, counters/revision/ledger unchanged, no
    release movement, `audit.after_data["asset_restored"] == False`, repeat
    closure `409` (**original confirmed L-B.1 defect reaccepted**).
  - `backed-asset-and-pool` (`damage`, `maintenance`): target `+1`, other `0`,
    `NULL` `+1`, parent `unavailable=2` → exactly one asset-linked
    `maintenance_complete` release (`2 -> 1`), `rev` `2 -> 3`, asset
    `available`/`good`, `asset_restored == True`, pooled backing intact,
    repeat closure `409`.
  - `released-pooled-hold` (`damage`, `maintenance`): target `+1`, other `0`,
    `NULL` net `0` (`+1, -1`), parent `unavailable=1` → released target once
    (`1 -> 0`), `rev` `3 -> 4`, asset `available`/`good`,
    `asset_restored == True`, repeat closure `409`.
  - `negative-pool-cannot-offset-holds` (`damage`, `maintenance`): target `+1`,
    other asset `+1`, `NULL` net `-1`, parent `unavailable=1` → negative `NULL`
    bucket did not offset positive holds; blocked, counters/revision/asset/ledger
    unchanged, `asset_restored == False`, repeat closure `409`.

**Diagnostic visibility limitation retained.** HTTP `200` report/job closure
does not imply successful asset restoration; response schemas remain unchanged
without an `asset_restored` field. Only `AuditLog.after_data["asset_restored"]`
records the outcome. Frontend must refresh authoritative asset and resource
state after workflow closure.

**Database safety gates.** Both read-only runs of
`verify_test_db_readonly_483la.py` (`Preflight` and `Post-Run`) reported
`GATE_STATUS: PASSED`: exact owner/runtime identities, revision `d5e2a8c1f409`,
`29` base tables (`alembic_version=1`, `28` app tables at `0` rows), full
ownership by `makerspace_v2_test_user`, zero elevated runtime flags/memberships,
and `SELECT`/`INSERT`-only privileges on `audit_logs`, `inventory_movements`,
and `idempotency_records`.

**Static verification.** `git diff --check` exited `0` (LF/CRLF warnings only).
No production or test files were edited, so lint/format/AST/offline backend
reruns were not repeated.

**Remaining gates (not executed).** Phase 4.8.3L-B.2 (deterministic
concurrency, restoration vs allocation/retirement, overlapping restoration,
metadata `PATCH` vs lifecycle, dependency insertion races, stale ORM refresh,
pre-existing `FOR UPDATE` vs asset-first FK `FOR KEY SHARE` deadlock hazard,
both commit orders) and Phase 4.8.3L-C (`test_postgres_group_e_privileges.py`,
student `inventory.browse` in `test_postgres_phase_4_1_hardening.py`,
independent `audit.read` boundary in `test_postgres_reporting_apis.py`). Final
API freeze, live frontend integration, and PR #5 approval remain pending.

### Phase 4.8.3L-B.2 deterministic PostgreSQL concurrent transaction acceptance

**Verdict: `CORRECTION REQUIRED` (Tasks 4–9 passed; Task 10 confirmed pre-existing `SQLSTATE 40P01` deadlock hazard across all 3 distinct lock-protocol pairs).**
All prior sequential acceptance and historical failure records remain preserved above.

**Baseline and target.** Verified branch `feature/phase-4-inventory-backend`,
`HEAD` `093de0c1818da8c9198bce31e5f6e19b111a8f35`, `0` staged changes, `32`
modified tracked + `13` untracked (`45` total), and all `8` expected SHA-256
values matched. Executed exclusively against `127.0.0.1:5433` /
`makerspace_v2_test` (server port `5432`, revision `d5e2a8c1f409`, `29` base
tables, `28` app tables at `0` rows). Production code,
`test_postgres_phase_4_2.py`, `test_postgres_asset_apis.py`,
`test_postgres_workflow_apis.py`, and `docs/handoff/frontend-integration-handoff.md`
were unchanged; only `tests/integration/test_postgres_operations_apis.py` and
this verification record were updated.

**Concurrency design.** Reused the W14 `pg_locks` / `pg_blocking_pids()`
observer pattern with independent `READ COMMITTED` runtime connections
(`SET LOCAL lock_timeout = '10s'`, `SET LOCAL statement_timeout = '10s'`,
distinct `pg_backend_pid()` values, `AUTOCOMMIT` owner observer connection, no
server-config changes, no sleep-based race assumptions).

**Test-coordination correction (Failure Protocol A).** Initial Batch 1 run
(`1 passed, 5 failed, 5.62 s`, exit `1`) revealed `_open_rt_tx()` called
`conn.begin()` before creating `Session(bind=conn)`, causing `sess.commit()` to
release only an inner savepoint before `conn.rollback()` undid the transaction,
and `conn.commit()` calls to skip unflushed ORM changes. After a clean
read-only safety gate (`GATE_STATUS: PASSED`), `_open_rt_tx()` was corrected to
let `Session` own the single top-level transaction on `conn` and callers were
switched to `sess.commit()`. Static checks (`ruff check`, `py_compile`,
`git diff --check`) passed.

**Exact execution results.**
- **Batch 1 — Tasks 4–9** (corrective rerun;
  `uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider tests/integration/test_postgres_operations_apis.py -k "test_phase_4_8_3l_b2 and not deadlock_hazard_probe" -v --tb=short`):
  **`6 passed, 14 deselected, 1 warning, 4.69 s`, exit `0`** (existing
  `StarletteDeprecationWarning`). Covers `25` nested scenarios (`21` lock-wait
  races + `4` stale-ORM checks, counted separately from pytest totals):
  - `test_phase_4_8_3l_b2_restoration_vs_allocation` (`5` races): Order A1
    damage→direct, A2 maint→request checkout, A3 damage no-restore→direct unsafe
    rejection, B1 direct→damage (`asset_restored=False`), B2 request
    checkout→maint (`asset_restored=False`).
  - `test_phase_4_8_3l_b2_restoration_vs_retirement` (`3` races): inactive
    parent damage restore→retire succeeds, failed inspection→retire stays
    blocked (`LIFECYCLE_CONFLICT`), open damage cleared→retire succeeds.
    (Note: `retire_asset` committing ahead of waiting `complete_maintenance` is
    unreachable while an active `MaintenanceRecord` blocks retirement.)
  - `test_phase_4_8_3l_b2_overlapping_concurrent_restoration` (`5` races):
    same-record damage/damage and maint/maint (`409` on second), sibling
    damage→maint and maint→damage with pooled backing (`unavailable` `2 -> 1`,
    once), sibling damage/damage (`unavailable` `1 -> 0`, once).
  - `test_phase_4_8_3l_b2_metadata_patch_vs_lifecycle` (`4` races): damaged
    return→combined and condition-only bypass `PATCH` (`LIFECYCLE_CONFLICT`),
    restore→legitimate `PATCH` + `null` clear, retire→terminal `PATCH`
    (`LIFECYCLE_CONFLICT`).
  - `test_phase_4_8_3l_b2_dependency_insertion_races` (`4` races): damage
    intake and maintenance scheduling vs restoration in both orders, proving
    live PostgreSQL `FOR NO KEY UPDATE` + FK `FOR KEY SHARE` compatibility and
    fresh sibling observation (`asset_restored=False` when intake commits first).
  - `test_phase_4_8_3l_b2_stale_orm_identity_maps` (`4` paths): preloaded stale
    ORM rows refreshed in allocation claim, metadata `PATCH`, retirement, and
    authorized restoration (`unavailable_qty` `1 -> 0` observed,
    `asset_restored=False`).
- **Batch 2 — Task 10 deadlock hazard probe** (
  `uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider tests/integration/test_postgres_operations_apis.py -k "test_phase_4_8_3l_b2_deadlock_hazard_probe" -v --tb=short`):
  **`3 failed, 17 deselected, 1 warning, 4.99 s`, exit `1`** — **STOPPED per
  Task 10 & Failure Protocol B; full suite was not executed afterward.**
  - **`CONFIRMED CONCURRENCY DEFECT (P2-2 / SQLSTATE 40P01)`** across all `3`
    distinct reachable lock-protocol pairs (all PIDs `t1=741`, `t2=742`, live
    `pg_blocking_pids={'741': [742], '742': [741]}` captured before abort;
    resource-first `lock_resources()` uses `FOR UPDATE` before
    `ResourceAsset FOR UPDATE`, while asset-first intake/scheduling holds
    `ResourceAsset FOR UPDATE` and inserts via FK `FOR KEY SHARE` on
    `resources`):
    1. `allocation_vs_damage_intake`: `t1` (`create_direct_allocation`) →
       `('operational_error', '40P01')` (rolled back, `0` movements,
       `on_hand=1.000`, `available`); `t2` (`create_damage_report`) →
       `('committed', None)` (`DamageReport 05fb3d9d-4fc9-4227-bf41-b932805ae61d` `'open'`).
    2. `retirement_vs_maintenance_schedule`: `t1` (`retire_asset`) →
       `('operational_error', '40P01')` (rolled back, `0` movements,
       `on_hand=1.000`, `available`); `t2` (`schedule_maintenance`) →
       `('committed', None)` (`MaintenanceRecord 2beac3d5-6398-4261-a658-480851221abb` `'planned'`).
    3. `return_vs_damage_intake`: `t1` (`ReturnService.record_return`) →
       `('operational_error', '40P01')` (rolled back, `0` movements,
       `allocated=1.000`, `on_hand=0.000`, `asset='allocated'`); `t2`
       (`create_damage_report`) → `('committed', None)`
       (`DamageReport 2bc8a178-92c4-4917-8465-3048f2a4f3b5` `'open'`).
  - Not masked, skipped, xfailed, weakened, or accepted; no lock-mode edits
    performed.

**Database safety gates.** All `4` read-only runs of
`verify_test_db_readonly_483la.py` (`Preflight`, `Post-Batch-1-Attempt-1`,
`Gate Batch-1->Batch-2`, `Post-Deadlock-Probe`) returned `GATE_STATUS: PASSED`:
exact owner/runtime identities, revision `d5e2a8c1f409`, `29` base tables
(`alembic_version=1`, `28` app tables at `0` rows), full ownership, zero
elevated flags/memberships, and `SELECT`/`INSERT`-only privileges on
`audit_logs`, `inventory_movements`, and `idempotency_records`.

**Remaining gates (not executed).** Full `test_postgres_operations_apis.py`
run after deciding/fixing P2-2 (`FOR UPDATE` vs FK `FOR KEY SHARE`), plus
Phase 4.8.3L-C (`test_postgres_group_e_privileges.py`, student
`inventory.browse` in `test_postgres_phase_4_1_hardening.py`, independent
`audit.read` boundary in `test_postgres_reporting_apis.py`). No universal
deadlock freedom, final API freeze, live frontend integration, or PR #5
approval is declared.

### Phase 4.8.3L-B.2a bounded PostgreSQL lock-protocol correction

**Historical failure.** L-B.2 remains `CORRECTION REQUIRED` for Task 10. Its
three runtime cases reproduced SQLSTATE `40P01` with mutual
`pg_blocking_pids` waits for direct allocation vs damage intake, retirement
vs maintenance scheduling, and return vs damage intake. The parent-first
writer held `resources FOR UPDATE` while waiting for the asset. Intake or
scheduling held `resource_assets FOR UPDATE` while its real composite FK
insert requested a parent `FOR KEY SHARE`. The failed transactions rolled
back without partial effects. Tasks 4–9 and the four safety gates retain
their recorded results. B.2a is ready for reacceptance based on source and
offline evidence only.

**Caller and constraint review.** The parent primary key is `resources.id`.
The referenced unique keys are `(id, resource_type)` and
`(id, resource_type, usage_mode)`. Damage and maintenance use
`fk_damage_reports_resource_type` and `fk_maintenance_records_resource_type`
and also reference the asset by its ID and resource. A damage report can
additionally reference the allocation composite key. No reviewed shared
lock caller deletes a resource, mutates a parent key or SKU, or uses
foreign-key exclusion as a business guard.

| Caller | Lock and state behavior |
| --- | --- |
| Shared movement fallback | Parent alone, then counter and revision writes plus append-only ledger. Default strong lock and non-refresh semantics retained. Explicit callers continue to supply their already locked parent. |
| Request approval, expiry, cancellation | Request item first, or request then ordered items for cancellation. Parent locks follow in sorted ID order. These flows reserve or release quantity without asset locks or category advisory locks. Existing no-refresh and strong lock behavior retained. |
| Aggregate stock and physical count | Refreshed parent lock before activity/type/revision checks, counter writes and audit. No asset lock. Strong parent lock retained. |
| Asset registration | Refreshed parent lock, active/type check, insertion of a new asset, one movement. No existing asset row lock. Strong lock retained. |
| Direct and request-backed allocation | Request checkout locks the item first. Both lock and refresh the parent before locking and refreshing an explicitly linked asset. Parent writes are limited to balances and revision. The serialized branch opts in to the non-key parent lock. Pooled calls retain the strong default. |
| Return | Allocation, parent, then optional asset. The serialized path uses non-key locks on allocation and parent. Existing allocation writes are returned/lost quantity and status, with no referenced key changes. The return row, counters/revision, asset status/condition, audit and notification still use the same transaction. Existing refresh behavior is unchanged. Pooled returns retain both strong locks. |
| Retirement | Refreshes parent then the existing asset, reads applicable active dependencies, and writes counters/revision, retirement status and bookability. Uses the non-key parent lock. The dependency checks remain serialized by the exclusive asset lock, which also protects dependency insertion. |
| Direct resource locks | Metadata PATCH and soft deactivation/reactivation use explicit `FOR UPDATE`, with no asset lock. PATCH can edit SKU and category. Category assignment and reactivation keep hierarchy advisory lock first and the existing refresh behavior. Creation takes the hierarchy advisory lock as before. No direct resource lock changed. |
| Linked restoration and intake/scheduling | Restoration already locks parent `FOR NO KEY UPDATE`, asset, then report/job, with targeted refresh. Asset-first intake and scheduling retain asset locking and plain reference reads before FK insertion. They do not write the resource or allocation keys. |

**Selected strategy.** `lock_resources(no_key_update=True)` is explicit opt-in
at the existing serialized parent-before-asset call sites. PostgreSQL
compilation confirms that SQLAlchemy defaults to `FOR UPDATE`,
`key_share=True` alone emits `FOR NO KEY UPDATE`, `read=True` alone emits
`FOR SHARE`, and both options emit `FOR KEY SHARE`. The chosen writer
lock still conflicts with other writer locks, but permits FK key-share
checks. Asset locks remain `FOR UPDATE`. The serialized return's
allocation lock also uses `FOR NO KEY UPDATE` because asset-first damage
intake may link to that allocation. This closes the equivalent FK edge
without introducing a new acquisition order. A global change would
unnecessarily alter unaffected callers. Reordering intake/scheduling would
expand the protocol and require coordinating its optional allocation/return
and report foreign keys. No commits, rollback ownership, category locks,
revision logic, movement or idempotency implementation, permissions, or
lifecycle rules changed.

**Offline verification.** The DB- and dotenv-blocked stdin runner sets the
backend import path, disables pytest plugin autoload, and invokes pytest
with `-c backend/pyproject.toml -p no:cacheprovider`. `$phaseCache` is
writable scratch outside the repository.

```powershell
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_inventory_lock_protocol.py
$guardedRunner | uv --cache-dir $phaseCache run --offline --no-sync --project backend python -B - -q --tb=short tests/backend/test_inventory_lock_protocol.py tests/backend/test_inventory_numeric_bounds.py tests/backend/test_inventory_models.py tests/backend/test_aggregate_restoration_integrity.py tests/backend/test_asset_allocation_integrity.py tests/backend/test_group_a_services.py tests/backend/test_group_b_services.py tests/backend/test_group_c_services.py tests/backend/test_workflow_apis.py tests/backend/test_category_dependency_lock.py tests/backend/test_inventory_error_codes.py tests/backend/test_phase_4_2_idempotency.py tests/backend/test_inventory_http_idempotency.py tests/backend/test_inventory_outcome_recovery.py tests/backend/test_historical_nonconsumable_recovery.py -k 'not test_openapi_inventory_key_scope'
```

Pre-fix: 9 collected and executed, 5 passed, 4 expected failures, no skips,
deselections or warnings, 2.10 s, exit 1. Real service paths compiled SQL with
the incompatible mode for direct checkout, request checkout, retirement,
and return. These tests do not reproduce PostgreSQL deadlocks. Initial and
final focused post-fix runs each collected 432, executed and passed 431,
deselected 1 OpenAPI case, skipped none, failed none and emitted one
existing Starlette TestClient deprecation warning. Pytest times were
15.30 s and 15.21 s respectively, both exit 0. The runs overlap. The final
suite checked actual dialect SQL, resource lock order and refresh, unchanged
category advisory order and asset locks, allocation and return behavior,
stock and movement invariants, restoration and pooled attribution,
idempotency and stable errors. Ruff lint, scoped format checks, AST
compilation and `git diff --check` passed. Prior operations cases and all
unrelated production lines were verified against the pre-edit baseline.

**Prepared L-B.2b reacceptance.** The mandatory operations probe still uses
the three real service pairs and now runs each in both acquisition orders.
The return pair also exercises damage intake explicitly linked to the
locked allocation. Eight cases use separate runtime transactions, event
coordination, real FK inserts, observed waits confirmed by
`pg_blocking_pids` and `pg_locks`, and bounded DB/future timeouts. A
`40P01` or any lock/statement timeout fails the case. When the dependency
locks the asset first, it inserts while the resource writer still holds
parent locks. When the resource writer takes both locks first, dependency
insertion waits until that writer commits. Maintenance committed first
blocks retirement with `LIFECYCLE_CONFLICT` and no retirement effects.
Retirement committed first leaves the asset retired even though current
maintenance scheduling accepts the later record. The fixtures expect
direct allocation and damage intake, and good return and damage intake, to
both commit. Exact counters, revision, asset state, dependency and
return/allocation records, movement snapshots, audit and durable state are
asserted. The service-level probes expect unchanged durable snapshots;
HTTP retirement coverage independently checks durable behavior.

Run the complete `tests/integration/test_postgres_operations_apis.py`,
including Tasks 4–9 and every corrected probe. Also run
`tests/integration/test_postgres_workflow_apis.py` for affected checkout
and return entry points and `tests/integration/test_postgres_asset_apis.py`
for retirement API dependency, inactive-parent and idempotency behavior.
Default stock, category, resource metadata and shared movement lock paths
did not change. Use full read-only gates before, between, and after suites,
including a failure gate: exact isolated test target and owner/runtime
roles, head and table counts, zero application rows, ownership, role
attributes/memberships and append-only privilege assertions. No database
access or PostgreSQL suite execution occurred during B.2a. This is not
evidence of universal deadlock freedom. Dedicated privileges and final
release gates remain open.

### Phase 4.8.3L-B.2b PostgreSQL lock-protocol and concurrency reacceptance

**Verdict: `POSTGRESQL CONCURRENCY REACCEPTANCE PASSED`.**
Historical Phase 4.8.3L-B.2 failure evidence (`SQLSTATE 40P01` on all `3`
original pairs) and Phase 4.8.3L-B.2a implementation evidence remain preserved
above. This result does not declare universal deadlock freedom, final API
freeze, live frontend integration, or PR #5 approval.

**Baseline and target.** Verified branch `feature/phase-4-inventory-backend`,
`HEAD` `093de0c1818da8c9198bce31e5f6e19b111a8f35`, `0` staged changes, `33`
modified tracked + `14` untracked (`47` total), and all `13` expected SHA-256
values matched. Executed exclusively against `127.0.0.1:5433` /
`makerspace_v2_test` (server port `5432`, revision `d5e2a8c1f409`, `29` base
tables, `28` app tables at `0` rows) using `makerspace_v2_test_user` for
read-only gates and synthetic setup/teardown and `makerspace_v2_test_runtime`
for application transactions/HTTP requests.

**Authorized test-only update (Task 10 notification coverage).** Added exact
`Notification` assertions inside `test_phase_4_8_3l_b2_deadlock_hazard_probe`
in `tests/integration/test_postgres_operations_apis.py` verifying
`allocation_created` for direct allocation, `return_recorded` for good
return, and `[]` for retirement/intake-only paths (zero duplicate or partial
notifications). Production code, `test_postgres_workflow_apis.py`,
`test_postgres_asset_apis.py`, `test_postgres_phase_4_2.py`, and
`docs/handoff/frontend-integration-handoff.md` were unchanged. Static checks
(`ruff check`, scoped `ruff format --check --range 3775-3850`, `py_compile`,
`git diff --check`) passed cleanly.

**Sequential suite execution results** (each command used
`uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider <suite> -v --tb=short`):
- **Stage A** `tests/integration/test_postgres_operations_apis.py`:
  **`25 passed, 0 failed, 1 warning, 17.35 s`, exit `0`** (no reruns).
- **Stage B** `tests/integration/test_postgres_workflow_apis.py`:
  **`2 passed, 0 failed, 1 warning, 3.62 s`, exit `0`**.
- **Stage C** `tests/integration/test_postgres_asset_apis.py`:
  **`5 passed, 0 failed, 1 warning, 6.43 s`, exit `0`**.
- Total: **`32 passed, 0 failed` (`25 + 2 + 5`)**, `3` existing
  `StarletteDeprecationWarning` warnings across three separate invocations.

**Corrected deadlock probe reacceptance (`8` parametrized cases, zero `40P01`, zero lock/statement timeouts, zero partial effects).**
Each case executed independent `READ COMMITTED` runtime transactions with
distinct `pg_backend_pid()` values, `AUTOCOMMIT` observer checks confirming
one-way `pg_blocking_pids()` + ungranted `pg_locks` before releasing the holder
(exact runtime PID integers were asserted inside the test rather than printed
under `-v --tb=short`), and `SET LOCAL lock_timeout/statement_timeout = '10s'`.
Durable `IdempotencyRecord` rows remained unchanged (service-level probes).
1. `allocation-vs-damage-asset-first` & `allocation-vs-damage-parent-first`:
   both `create_direct_allocation` and `create_damage_report` committed; final
   `counters=(0,0,1,0,1,True)`, `asset=('allocated','good',False)`, `1`
   `checkout_allocation` movement, `1` `'open'` `DamageReport`, `2` audits,
   `1` `allocation_created` notification.
2. `retirement-vs-maintenance-asset-first`: `schedule_maintenance` committed
   (`'planned'`, `1` audit, `0` notifications); waiting `retire_asset` raised
   `ConflictError(ERR_LIFECYCLE_CONFLICT)` (`"maintenance is planned or in progress"`),
   preserving `counters=(1,0,0,0,0,True)`, `asset=('available','good',False)`,
   `0` movements.
3. `retirement-vs-maintenance-parent-first`: `retire_asset` committed
   (`counters=(0,0,0,0,1,True)`, `asset=('retired','good',False)`, `1`
   `retirement_disposal` movement, `0` notifications); waiting
   `schedule_maintenance` committed `'planned'` referencing the retired asset
   without changing retired status or stock (existing policy behavior preserved
   and noted).
4. `return-vs-damage-asset-first` & `return-vs-damage-parent-first`
   (`allocation_id=None`): both `ReturnService.record_return` (`'good'`) and
   `create_damage_report` committed; final `counters=(1,0,0,0,1,True)`,
   `asset=('available','good',False)`, `allocation='returned'`, `1`
   `physical_return` movement, `1` `'open'` unlinked `DamageReport`, `2`
   audits, `1` `return_recorded` notification.
5. `return-vs-linked-damage-asset-first` & `return-vs-linked-damage-parent-first`
   (`allocation_id=alloc_id`): confirmed serialized return's allocation-row
   `FOR NO KEY UPDATE` permits concurrent damage-intake FK `FOR KEY SHARE` on
   `resource_allocations` without deadlock; both committed with exact return,
   linked `DamageReport.allocation_id == alloc_id`, `counters=(1,0,0,0,1,True)`,
   `asset=('available','good',False)`, `1` `return_recorded` notification.

**Tasks 4–9 and sequential regressions.** All `6` Tasks 4–9 concurrency cases
(`25` nested scenarios: `21` lock-wait races + `4` stale-ORM checks),
`test_bookings_damage_maintenance_end_to_end_and_concurrency`,
`test_phase_4_8_3l_b1_restoration_eligibility_and_closure`,
`test_phase_4_8_3l_b1_real_ledger_attribution_a_to_l`, and all `8`
`test_phase_4_8_3l_b1_pooled_attribution_probe` cases passed. Stages B and C
verified workflow checkout/return/unsafe-condition/pooled behavior and asset
registration/metadata/terminal/inactive-parent retirement/replay/W11 behavior.
*Remaining coverage note:* `_lb2_full_snapshot()` in Tasks 4–9 non-probe tests
does not inspect `Notification` rows; only the `8` deadlock probes assert
`Notification` rows directly.

**Database safety gates.** All `4` read-only runs of
`verify_test_db_readonly_483la.py` (`Preflight`, `Gate A->B`, `Gate B->C`,
`Final Post-Stage-C`) returned `GATE_STATUS: PASSED`: exact owner/runtime
identities, revision `d5e2a8c1f409`, `29` base tables (`alembic_version=1`,
`28` app tables at `0` rows), full ownership, zero elevated flags/memberships,
and `SELECT`/`INSERT`-only privileges on `audit_logs`, `inventory_movements`,
and `idempotency_records`.

**Remaining gates (not executed).** Phase 4.8.3L-C
(`test_postgres_group_e_privileges.py`, explicit student `inventory.browse` in
`test_postgres_phase_4_1_hardening.py`, independent `audit.read` boundary in
`test_postgres_reporting_apis.py`), full backend regression, R01/R02, final
joint API freeze, live frontend integration, and PR #5 approval.

### Phase 4.8.3L-C dedicated PostgreSQL privilege and authorization acceptance

**Verdict: `POSTGRESQL PRIVILEGE AND AUTHORIZATION ACCEPTANCE PASSED`.**
All prior sequential acceptance records, historical failure records
(Phase 4.8.3L-B.1 `P3-1` defect and Phase 4.8.3L-B.2 `SQLSTATE 40P01` deadlock
reproductions), and correction records remain preserved above. This result does
not declare final API freeze, authorize live frontend integration, or approve
PR #5.

**Baseline and target.** Verified branch `feature/phase-4-inventory-backend`,
`HEAD` `093de0c1818da8c9198bce31e5f6e19b111a8f35`, `0` staged changes, `33`
modified tracked + `14` untracked (`47` total baseline files), and all `13`
expected SHA-256 values matched before editing. Executed exclusively against
`127.0.0.1:5433` / `makerspace_v2_test` (server port `5432`, Alembic revision
`d5e2a8c1f409`, `29` public base tables, `1` `alembic_version` row, `28`
application tables at `0` rows). Owner role `makerspace_v2_test_user` performed
read-only gates and synthetic fixture setup/teardown only; runtime role
`makerspace_v2_test_runtime` executed all privilege probes and HTTP acceptance
requests. Production code, migrations, grants, role definitions,
`docs/handoff/frontend-integration-handoff.md`, and previously accepted
`test_postgres_operations_apis.py`, `test_postgres_workflow_apis.py`,
`test_postgres_asset_apis.py`, and `test_postgres_phase_4_2.py` were unchanged.

**Authorized test-only additions and fixture correction.**
- `tests/integration/test_postgres_group_e_privileges.py` (previously clean at
  `HEAD`; `5db5e51019a115a07aa59a02eef382e320d5a195e39059f56aabaae82e402d4e` →
  `97f0c0e49433c5805c90a3f3ed28f143d966f2ee09b66b41ed8d3df168ef1527`):
  - Updated stale fixture revision constant in
    `test_migration_owner_role_retains_privileges` from `"c4d19f2e8a10"` to
    current head `"d5e2a8c1f409"` (stale Phase 4.1 expectation; not a
    production/migration change).
  - Added `UPDATE`/`DELETE`/`TRUNCATE` `SQLSTATE 42501` checks for
    `public.idempotency_records` in
    `test_append_only_and_ddl_restrictions_enforced_by_postgres`.
  - Extended `test_representative_workflows_succeed_under_runtime_role` with a
    valid synthetic `IdempotencyRecord` `INSERT` and `SELECT` as runtime role,
    `has_table_privilege()` precondition checks confirming
    `(SELECT=True, INSERT=True, UPDATE=False, DELETE=False, TRUNCATE=False)`
    before any real-row `TRUNCATE` probe, real-row `UPDATE`/`DELETE` and
    `TRUNCATE` `SQLSTATE 42501` probes across `public.audit_logs`,
    `public.inventory_movements`, and `public.idempotency_records` using valid
    values (`reason='tampered'`, `response_status=200`) inside isolated
    uncommitted connections, exact owner-side before/after row-snapshot
    equality verification, and owner cleanup of the synthetic
    `IdempotencyRecord` row in `finally`.
- `tests/integration/test_postgres_phase_4_1_hardening.py` (previously clean at
  `HEAD`; `655623277724c5c9b1b96a9d7290ba3229484c9b6517401901981131b571336d` →
  `edf88eadb59eb5a1a615d6a449d139346d94c92cab7af9c6726305d1be2ec396`):
  - Updated `_login()` to return `Origin` + `X-CSRF-Token` headers.
  - Added explicit `403` (`code == "PERMISSION_DENIED"`) checks for `plain_c`
    across all three catalog endpoints, for `br_c` (`inventory.browse` only)
    across `GET /api/v1/inventory/resources`, `/api/v1/inventory/assets`,
    `/api/v1/inventory/movements`, and CSRF-authenticated
    `POST /api/v1/inventory/resources/{res_active_id}/receipts` (with full
    before/after business-state snapshot equality).
  - Added exact allowlist key-set checks for student resource projection
    (`10` keys: `id`, `category_id`, `name`, `description`, `resource_type`,
    `usage_mode`, `unit_of_measure`, `requires_approval`, `in_stock`,
    `available_qty`) on both list and detail responses, and student category
    projection (`5` keys: `id`, `name`, `slug`, `description`, `parent_id`).
  - Added `cat_inactive_id` exclusion check and hidden-SKU search safety probe
    (`q=SECRET-SKU` returning `items=[]`, `total=0`).
  - Added explicit `inventory.browse` `RolePermission` revocation → `403
    PERMISSION_DENIED` on all three catalog endpoints (with business snapshot
    unchanged) and re-grant → `200` on the same authenticated session.
- `tests/integration/test_postgres_reporting_apis.py` (in baseline `47`;
  `493c409549c9dd1731c72204b2dc7ff075c22f0ec6d45ca0793051baae697451` →
  `624cb5a2eec933c401369815811c1338b145fff55eff0a8a2bf833f94db24f79`):
  - Preserved `test_notifications_audit_and_reporting_end_to_end` intact.
  - Added
    `test_phase_4_8_3l_c_independent_audit_read_and_ledger_boundaries` with
    four dedicated synthetic actors (`inv_read`, `inv_manage`, `inv_rm`,
    `audit_only`), verifying cases A–E: `inv_read`/`inv_manage`/`inv_rm`
    without `audit.read` → `403 {"detail": "Insufficient permissions."}` on
    `GET /api/v1/audit-logs`; `audit_only` → `200` on `GET /api/v1/audit-logs`
    (no `password_hash`/`token_hash`); `audit_only`/`inv_read`/`inv_manage` →
    `403 PERMISSION_DENIED` on CSRF-authenticated `POST .../receipts` with
    unchanged business snapshot; and `GET /api/v1/inventory/movements` → `200`
    for `inv_read`/`inv_rm` vs `403 PERMISSION_DENIED` for
    `audit_only`/`inv_manage`.

**Static verification.** `ruff check`, `python -B -m py_compile`, and
`git diff --check` passed on all three modified test files (LF/CRLF warnings
only). Scoped `ruff format --check` passed on all newly added blocks (`283-436`
in `test_postgres_group_e_privileges.py`, `305-404` in
`test_postgres_phase_4_1_hardening.py`, and `420-668` in
`test_postgres_reporting_apis.py`); pre-existing baseline formatting lines
outside those ranges were left untouched.

**Sequential suite execution results** (each command used
`uv run --offline --no-sync --project backend pytest -c backend/pyproject.toml -p no:cacheprovider <suite> -v --tb=short`; zero failures, zero reruns):
- **Stage A** `tests/integration/test_postgres_group_e_privileges.py`:
  **`4 passed, 0 failed, 0 skipped, 0 deselected, 0 warnings, 1.00 s`, exit `0`**.
  - Verified runtime role flags
    `(rolsuper=False, rolcreaterole=False, rolcreatedb=False, rolreplication=False, rolbypassrls=False)`,
    no owner memberships,
    zero owned public tables, owner retains `alembic_version` access
    (`d5e2a8c1f409`), `SQLSTATE 42501` on `UPDATE`/`DELETE`/`TRUNCATE` for
    `audit_logs`, `inventory_movements`, and `idempotency_records` (both
    `WHERE false` and real-row valid-value probes), `request_reviews`,
    `booking_events`, `users`, `resources`, `SELECT` on `alembic_version`, and
    `CREATE TABLE`, plus representative cross-module runtime workflows and
    legitimate `SELECT`/`INSERT` on all three append-only tables with exact
    row-snapshot equality after denied mutations.
- **Stage B** `tests/integration/test_postgres_phase_4_1_hardening.py`:
  **`1 passed, 0 failed, 0 skipped, 0 deselected, 1 warning, 2.43 s`, exit `0`**
  (existing `StarletteDeprecationWarning`).
  - Verified `401` anonymous, `403 PERMISSION_DENIED` without
    `inventory.browse`, `403 PERMISSION_DENIED` for `inventory.browse`-only
    actor on admin reads/writes with unchanged business snapshot, exact
    10-key resource and 5-key category projections, active-only visibility,
    inactive detail `404`, `q=SECRET-SKU` returning `0` items, live
    revocation/re-grant on the same session, and existing `INV-003`/`INV-004`/
    `INV-016`/`INV-020` hardening checks.
- **Stage C** `tests/integration/test_postgres_reporting_apis.py`:
  **`2 passed, 0 failed, 0 skipped, 0 deselected, 1 warning, 4.83 s`, exit `0`**
  (existing `StarletteDeprecationWarning`).
  - Verified existing notifications/audit/dashboard/low-stock W16 regression
    plus independent `audit.read` vs `inventory.read`/`inventory.manage` and
    movement-ledger separation (Cases A–E), with unchanged business snapshots
    on all denied mutations.
- Total: **`7 passed, 0 failed` (`4 + 1 + 2`)**, `2` existing
  `StarletteDeprecationWarning` warnings across three invocations.

**W10/W11 permission-boundary traceability (no reruns performed).**
- Admin asset detail (`GET /api/v1/inventory/assets/{asset_id}/admin`) and
  deactivation/reactivation require both `inventory.read` and
  `inventory.manage` (`tests/integration/test_postgres_phase_4_3_1_policies.py`,
  lines `343-358`: `c_m` `403`, `c_r` `403`, `c_rm` `200`).
- Durable replay (`POST .../receipts`) is blocked after `UserRole` revocation
  with `403` and no `"resource"` body leak
  (`tests/integration/test_postgres_phase_4_2.py`, lines `973-981`).
- W11 `GET /api/v1/inventory/operations/{operation}/outcome` blocks separate
  revocations of `inventory.manage` and `inventory.read` with `403
  PERMISSION_DENIED` (`tests/integration/test_postgres_phase_4_2.py`, lines
  `1715-1736`, and historical non-consumable replay + W11 lines `3016-3056`
  where both `POST` and `GET` return `403 PERMISSION_DENIED` with unchanged
  `_full_aggregate_snapshot`, succeeding again once restored).

**Exact denied-operation effects.** Every rejected mutation added in Stage B
(`br_c` `POST .../receipts`, revoked `inventory.browse` probes) and Stage C
(`audit_only`, `inv_read`, `inv_manage` `POST .../receipts`) preserved exact
before/after `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`,
`inventory_revision`, `is_active`, `ResourceAsset` rows (Stage B),
`InventoryMovement` rows, non-`auth.*` `AuditLog` rows, `IdempotencyRecord`
rows, and `Notification` rows. Permitted `auth.*` / session bookkeeping was
excluded from business-effect snapshots. In Stage A, real-row `UPDATE`/`DELETE`
and `TRUNCATE` denials (`SQLSTATE 42501`) left exact `audit_logs`,
`inventory_movements`, and `idempotency_records` row snapshots unchanged.

**Database safety gates.** All `4` read-only runs of
`verify_test_db_readonly_483la.py` (`Preflight`, `Gate A->B`, `Gate B->C`,
`Final Post-Stage-C`) reported `GATE_STATUS: PASSED`: exact owner/runtime
identities (`127.0.0.1:5433/makerspace_v2_test`, server port `5432`), Alembic
revision `d5e2a8c1f409`, `29` public base tables (`alembic_version=1`, `28`
application tables at `0` rows), all `29` owned by `makerspace_v2_test_user`,
runtime flags `(rolsuper=False, rolinherit=True, rolcreaterole=False, rolcreatedb=False, rolbypassrls=False)`,
empty role memberships, and
`SELECT=True, INSERT=True, UPDATE=False, DELETE=False, TRUNCATE=False` on
`audit_logs`, `inventory_movements`, and `idempotency_records`.

**Remaining limitations retained (no policy changes made).**
1. Maintenance scheduling may accept a retired asset without restoring status
   or stock.
2. HTTP `200` workflow closure does not expose `asset_restored` directly.
3. Notifications are explicitly verified in the eight corrected deadlock probes
   but not directly asserted in all six non-probe concurrency tests.

**Final file integrity.** `49` total working-tree entries after edits (`35`
modified tracked + `14` untracked, `0` staged): the `47` baseline entries
(with only `test_postgres_reporting_apis.py` and this verification record
modified) plus the `2` previously clean tracked test files
(`test_postgres_group_e_privileges.py` and
`test_postgres_phase_4_1_hardening.py`). Full backend regression, R01/R02,
isolated frontend integration environment, final joint API freeze, live
frontend integration, and PR #5 approval remain pending.


## Phase 4.8.3M.3A — Offline integration environment guards

The starting repository was `D:\Makerspace-Capstone`, on
`feature/phase-4-inventory-backend` at
`093de0c1818da8c9198bce31e5f6e19b111a8f35`. The baseline contained
35 modified tracked files, 14 untracked files and zero staged files. All
sixteen authoritative SHA-256 values matched, and all 49 entries were hashed.

| M.2 design gap | M.3A source evidence |
| --- | --- |
| Shared PostgreSQL cluster and role catalog | Option B has its own PostgreSQL 15 Compose project, container and volume on `127.0.0.1:5434`. The existing main/test project, roles and storage were outside the change. |
| Target selection and cached main state | The integration launcher and Alembic require an explicit selector and `APP_DB_TARGET=integration`. The profile uses explicit environment inputs only. Ordinary entrypoints refuse this marker. The shared ASGI factory binds integration settings, sessions, health and lifespan to its dedicated runtime engine. |
| Trusting config without verifying the live connection | Startup and each new runtime physical connection check exact database, current role and session role. Alembic checks owner identity on the same connection and inside the transaction that can run DDL. Disposable resources are cleaned up after refusal. |
| Revision validation with an overprivileged runtime role or stale preflight | `serve` reads the exact `d5e2a8c1f409` head afresh with the owner, closes that engine and removes owner fields before ASGI binding. The local OS file lock excludes guarded migrations, startup and server operation for one operator. The runtime role has no migration-table grants. |
| Grant and provisioning safety | The owner-only SQL template rejects unexpected identity, role flags or memberships, runtime ownership, table inventory and column-level grants, and applies its ACL changes in one transaction. The one-shot synthetic auth command verifies the runtime role and locks and checks six empty auth tables before prompting or writing. |
| Browser and knowledge-storage reproducibility | The session cookie is `ms_integration_session`. An explicit allowlist gives exact credentialed CORS, with the existing Origin, CSRF and Idempotency-Key handling. Canonical storage and index paths are under a reserved per-user root. The frontend must confirm its origin and its own W11 namespace. |

Implementation files are `backend/app/application.py`, `backend/app/main.py`,
`backend/app/api/health.py`, `backend/app/core/{config,database,integration}.py`,
`backend/app/cli/{bootstrap_admin,sync_permissions,integration}.py`,
`backend/alembic/env.py`, `infrastructure/docker-compose.integration.yml`,
`infrastructure/integration.env.example`,
`infrastructure/sql/002_integration_runtime_role_template.sql` and
`tests/backend/test_integration_target_config.py`. Inventory APIs, models,
schemas, migrations, existing grants, dependency files and the reviewed
frontend handoff were outside the implementation.

The owner and runtime use separate complete pinned `INTEGRATION_POSTGRES_*`
and `INTEGRATION_RUNTIME_POSTGRES_*` tuples. Ordinary/test credentials, root
dotenv, libpq settings and arbitrary URL overrides cannot supply the
integration connection. Apply an explicit `--no-env-file` to uv. The cluster
administrator password belongs only in the separately selected private Compose
input. The server binds `127.0.0.1` with one worker, required lifespan and
reload disabled. Use one local OS account for guarded commands. The file lock
coordinates only commands that acquire it. Arrange exclusive operator access
during role/database setup, grants and any out-of-band maintenance.

The grant allowlist gives SELECT/INSERT to five append-only tables, adds UPDATE
for 23 operational tables, gives DELETE only on `user_roles` and denies all
application access to `alembic_version`. The template revokes PUBLIC and runtime
database/schema creation, TEMP, broad application-object grants and permissive
migration-owner defaults. A private `integration_extensions` schema keeps
administrator-owned `btree_gist` objects outside the application grant lane.
No grants are added for future unclassified objects. PostgreSQL verification of
effective permissions remains a live gate.

The seed creates only synthetic auth/RBAC rows in one transaction: the canonical
administrator via existing bootstrap, an `inventory.read` reader, an
`inventory.browse` student, a user with no permissions and a separate
`audit.read` actor. It uses private password prompts and the existing password
policy and hashing. Any nonempty auth table refuses execution, including a
repeat after success. No Inventory fixtures, documents or indexes are created.

### Offline evidence

From the repository root, both runs used this command prefix with the
PowerShell here-string guard piped on stdin:

```text
uv --cache-dir C:/Users/sivxr/.codex/visualizations/2026/12/27/01a2b897-9b40-7b21-a814-d253cd1a6cc5/uv-m3a run --no-env-file --offline --no-sync --project backend python -B - -q --tb=short
```

The wrapper invoked `pytest.main(["-c", "backend/pyproject.toml", "-p",
"no:cacheprovider", *sys.argv[1:]])` with plugin autoload disabled. It blocked
psycopg and SQLAlchemy pool connections, dotenv streams, outbound sockets and
native FAISS imports. The narrowly scoped exception allowed Windows Python’s
own local asyncio socketpair emulation for in-process ASGI tests. No server
was started. The dotenv scenarios used only synthetic files in pytest temp
directories. The ordered path arguments and results were:

1. `tests/backend/test_integration_target_config.py` — **51 passed** in **2.51 s**,
   exit **0**.
2. `tests/backend/test_database.py tests/backend/test_alembic_config.py tests/backend/test_bootstrap_admin.py tests/backend/test_auth_api.py tests/backend/test_security_hardening.py tests/backend/test_inventory_error_codes.py tests/backend/test_inventory_http_idempotency.py tests/backend/test_inventory_outcome_recovery.py`
   — **91 passed** in **4.79 s**, exit **0**.

Each invocation emitted one existing Starlette TestClient deprecation warning
about `httpx` and `httpx2`. Ruff lint and in-memory AST compilation passed for
all 11 touched Python files. Scoped whole-file format checking passed on nine.
The optional all-11 format check still flagged pre-existing untouched lines in
`core/config.py` and `core/database.py`. `git --no-optional-locks -c
core.safecrlf=false diff --check` passed. Static comparison confirmed the
grant allowlist matches the existing test template's table classification.
The Compose YAML parsed offline and passed project topology assertions.
No dependency sync, PostgreSQL suite,
regular backend full-suite run or live environment check was performed.

### Proposed M.3B sequence, pending separate authorization

Confirm the local operator, ownership of host ports, threat boundary, and
confirmed browser hostname and frontend origin before executing commands.
Reserve `127.0.0.1:5434` for this project. Confirm the HTTP port with the
frontend owner. Port 8000 is the default, and must be free if used. Start with
one CPU and roughly 512 MiB–1 GiB of available container memory as a planning
estimate only. Check disk, memory and approval before assigning actual limits.
No Ollama or Neo4j service is part of this topology.

1. Use a private Compose env file outside the repository with only
   `INTEGRATION_CLUSTER_ADMIN_PASSWORD`. Verify the intended new project and
   volume identity before provisioning. Proposed commands:

   ```powershell
   docker compose --env-file '<private-compose-env-path>' -f infrastructure/docker-compose.integration.yml up -d postgres
   psql -X -W -v ON_ERROR_STOP=1 -h 127.0.0.1 -p 5434 -U makerspace_v2_integration_cluster_admin -d postgres
   ```

   In that verified dedicated cluster, first confirm
   `SELECT current_database(), current_user, session_user, inet_server_port();`
   returns `postgres`, the dedicated cluster admin twice, and server port
   5432. Confirm the absent integration roles and database with the catalog
   and the container/volume identity with the separately authorized
   infrastructure checks. Then run these commands as the exclusive operator:

   ```sql
   CREATE ROLE makerspace_v2_integration_user LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
   \password makerspace_v2_integration_user
   CREATE ROLE makerspace_v2_integration_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
   \password makerspace_v2_integration_runtime
   CREATE DATABASE makerspace_v2_integration OWNER makerspace_v2_integration_user;
   \connect makerspace_v2_integration
   CREATE SCHEMA integration_extensions;
   REVOKE ALL ON SCHEMA integration_extensions FROM PUBLIC, makerspace_v2_integration_runtime;
   CREATE EXTENSION btree_gist SCHEMA integration_extensions;
   GRANT USAGE ON SCHEMA integration_extensions TO makerspace_v2_integration_user;
   ALTER ROLE makerspace_v2_integration_user IN DATABASE makerspace_v2_integration
       SET search_path TO public, integration_extensions;
   \quit
   ```

2. In a separate backend process environment supply
   `APP_DB_TARGET=integration`, both pinned credential namespaces, distinct
   privately supplied passwords, `INTEGRATION_ALLOWED_ORIGINS` as JSON,
   `INTEGRATION_COOKIE_SECURE` as appropriate for confirmed local HTTP/TLS,
   and the absolute `INTEGRATION_DOCUMENT_STORAGE_DIR` and
   `INTEGRATION_VECTOR_INDEX_DIR` from the example template. The directory
   names are `documents` and `index` under the running user's
   `.makerspace-v2-integration` directory. Clear ambient PG and URL
   overrides. Do not export the cluster admin credential here.

   ```powershell
   uv run --no-env-file --offline --no-sync --project backend alembic -c backend/alembic.ini -x target=integration upgrade d5e2a8c1f409
   psql -X -W -v ON_ERROR_STOP=1 -h 127.0.0.1 -p 5434 -U makerspace_v2_integration_user -d makerspace_v2_integration -f infrastructure/sql/002_integration_runtime_role_template.sql
   uv --directory backend run --no-env-file --offline --no-sync python -m app.cli.integration verify-owner --target integration
   ```

3. Gate seed and serving on a separate live review. Use read-only owner and
   runtime probes on the pinned target to confirm exact identities, revision,
   the 29 public tables and owner, zero application rows, unprivileged roles,
   grants and denials, no PUBLIC application access, no runtime metadata
   privileges and extension-backed constraint behavior. Confirm that main and
   test are outside the integration role catalog without accessing them.
   Then, subject to separate approval:

   ```powershell
   uv --directory backend run --no-env-file --offline --no-sync python -m app.cli.integration seed-auth --target integration
   uv --directory backend run --no-env-file --offline --no-sync python -m app.cli.integration serve --target integration --port 8000
   ```

4. Verify the fresh owner preflight, connection refusal and disposal,
   application health, operator-lock contention across processes, wrong-role and
   wrong-revision refusal, seed rollback/repeat refusal and the five synthetic
   auth/RBAC behaviors. Confirm actual browser cookie attributes, CSRF and
   Origin enforcement and CORS with the same hostname on both sides. Use
   `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000/api/v1` if that hostname
   and port are selected, with the confirmed exact frontend origin.
   Keep W11 client recovery records keyed by environment/API base and actor,
   with a distinct integration namespace. Preserve unresolved keys across
   reloads, with no automatic retry or proxy caching. The frontend team must
   confirm the names and cross-environment handling before browser acceptance.

Provisioning, live database isolation and grant checks, runtime SQL and seed
acceptance, frontend integration, joint API freeze and PR #5 approval remain
separate gates.

## Phase 4.8.3M.3A.1 — Independent offline integration environment acceptance

**Verdict: `INDEPENDENT OFFLINE ACCEPTANCE PASSED`.**
Zero P0, P1, or P2 source defects were found. No live isolation claim,
provisioning authorization, API freeze, live frontend integration
authorization, or PR #5 approval is granted.

**Baseline.** Verified `D:\Makerspace-Capstone` on
`feature/phase-4-inventory-backend` at
`093de0c1818da8c9198bce31e5f6e19b111a8f35` with `41` modified tracked files,
`21` untracked files (`62` total), and `0` staged changes. All `15` post-M.3A
hashes, the unchanged frontend handoff hash (`c1a4b53a...11a736`), and all `14`
unchanged M.1 baseline files matched verbatim.

**Independent source and static findings.**
- *Target selection, factory & binding:* `IntegrationSettings` sets
  `env_file=None` and `settings_customise_sources = (init_settings,)`; both
  owner and runtime require complete `INTEGRATION_*` / `INTEGRATION_RUNTIME_*`
  tuples pinned to `127.0.0.1:5434/makerspace_v2_integration` with distinct
  roles; ambient `PG*`, URL/DSN overrides, `UV_ENV_FILE`, and non-empty
  `INTEGRATION_CLUSTER_ADMIN_PASSWORD` are rejected; ordinary entrypoints
  refuse `APP_DB_TARGET != "main"`. All API routers (`assistant`, `auth`,
  `deps`, `documents`, `health`, `intelligence`) resolve `Settings`, DB
  sessions, and health ping strictly via FastAPI `Depends(...)`; zero
  services read `get_settings()`, `get_engine()`, or `get_session_factory()`
  directly; `audit.py` and `references.py` contain no hidden commits.
- *Identity, revision & lock coordination:* `verify_owner_revision()` checks
  `current_database()`, `current_user`, and `session_user` before reading
  `alembic_version == ['d5e2a8c1f409']`, disposes the owner engine, and
  `serve` scrubs `INTEGRATION_POSTGRES_*` from `os.environ` before constructing
  the runtime engine. `integration_runtime_engine()` checks identity on every
  new physical `connect` event (`rollback()` on pass, `close()` + sanitized
  `IntegrationError` on fail). `alembic/env.py` uses one verified transaction
  under `integration_lock()` for owner DDL and refuses offline integration SQL.
  Cross-process Windows `msvcrt.locking` contention passed across two real
  OS subprocesses against a temporary directory outside the repository
  (contender refused with exit `42` while held; acquired cleanly after holder
  exit).
- *Compose & grant SQL:* Static checks confirmed PG15 (`postgres:15-alpine`),
  separate project `makerspace-v2-integration`, container
  `makerspace-v2-integration-db`, loopback `127.0.0.1:5434:5432`, dedicated
  volume `makerspace_v2_integration_postgres_data`, `scram-sha-256`, required
  `${INTEGRATION_CLUSTER_ADMIN_PASSWORD:?...}`, and zero main/test references.
  Static comparison of `002_integration_runtime_role_template.sql` vs
  `001_test_runtime_role_template.sql` confirmed identical allowlists (`5`
  append-only `SELECT, INSERT`; `23` operational `SELECT, INSERT, UPDATE`;
  `DELETE` on `public.user_roles` only; `alembic_version` ungranted; zero
  `WITH GRANT OPTION`).
- *Extension compatibility (`btree_gist`):* Only
  `b6da89723292_initial_makerspace_v2_schema.py` references `btree_gist`
  (line `26`: `CREATE EXTENSION IF NOT EXISTS btree_gist`, no `SCHEMA` clause)
  and GiST exclusion (`excl_no_overlapping_active_bookings` on
  `machine_bookings`, lines `899-905`). No source contradiction was found;
  non-superuser skip behavior, `search_path` operator resolution, and runtime
  `SQLSTATE 23P01` enforcement without `USAGE` on `integration_extensions`
  remain mandatory M.3B live gates.
- *Auth seed, cookies, storage & OpenAPI:* `seed-auth` runs in one transaction
  using `Session.begin()` and `provision_initial_admin()` (no hidden commits),
  locks and checks all `6` auth tables empty before prompting, creates `5`
  synthetic actors with distinct passwords, and refuses repeat execution.
  Cookie isolation (`ms_integration_session`, `HttpOnly`, `SameSite=lax`),
  ordinary `ms_session` rejection (`401`), bad-`Origin` rejection (`403`),
  logout clearing only `ms_integration_session`, and W11 `Cache-Control:
  no-store` (`401`) passed via offline probe. OpenAPI (`3.1.0`): `99` paths,
  `146` component schemas, `114` operations, `28` inventory operations — exact
  parity between `build_server_app()` and ordinary `create_app()`, zero FAISS
  loaded.
- *Minor P3 observations (non-blocking):* (1) `get_engine()` and
  `get_session_factory()` rely on `get_settings()`, `get_db()`,
  `ping_database()`, and CLI/app guards rather than calling
  `require_ordinary_target()` directly if already cached before an in-process
  env mutation; (2) `_storage_path()` compares `candidate.resolve() != expected`
  (rejects away-aliases, permits a canonical symlink targeting `expected`);
  (3) `seed-auth` prompts for passwords while holding `SHARE ROW EXCLUSIVE`
  table locks; (4) `require_integration_target()` checks
  `INTEGRATION_CLUSTER_ADMIN_PASSWORD` by truthiness (rejects whitespace,
  ignores empty string `""`).

**Independent offline test results** (guarded stdin runner via
`uv run --no-env-file --offline --no-sync --project backend python -B - -q --tb=short`,
blocking real psycopg/SQLAlchemy connects, repo `.env` reads via empty-stream
stub strictly on `DotEnv._get_stream` for `REPO_ROOT/.env`, outbound sockets
except Windows asyncio loopback socketpair emulation, and native FAISS):
1. `tests/backend/test_integration_target_config.py`: **`51 passed, 0 failed,
   1 warning` (`StarletteDeprecationWarning`), `5.31 s`, exit `0`**.
2. `tests/backend/test_database.py tests/backend/test_alembic_config.py
   tests/backend/test_bootstrap_admin.py tests/backend/test_auth_api.py
   tests/backend/test_security_hardening.py
   tests/backend/test_inventory_error_codes.py
   tests/backend/test_inventory_http_idempotency.py
   tests/backend/test_inventory_outcome_recovery.py`: **`91 passed, 0 failed,
   1 warning` (`StarletteDeprecationWarning`), `9.40 s`, exit `0`**.
*(Reported separately; do not sum overlapping runs.)*

**Static verification.** `ruff check` passed across all `11` touched Python
files; AST parse passed (`11/11`, zero bytecode written); `git diff --check`
exited `0`; `ruff format --check` passed on `9/11` files (only pre-existing
untouched lines in `core/config.py` and `core/database.py` flagged). Existing
migrations, `docker-compose.v2.yml`, `001_test_runtime_role_template.sql`,
`pyproject.toml`, `uv.lock`, `frontend/`, inventory business services, and
`docs/handoff/frontend-integration-handoff.md` were unchanged.

**Mandatory M.3B live gates (not executed).** Non-superuser
`CREATE EXTENSION IF NOT EXISTS btree_gist` skip in `integration_extensions`,
GiST `excl_no_overlapping_active_bookings` resolution and runtime `23P01`
without schema `USAGE`, live effective ACLs (including `TEMP` denial,
append-only `42501`, `alembic_version` denial, owner privilege retention),
shell-env vs `--env-file` precedence for `INTEGRATION_CLUSTER_ADMIN_PASSWORD`,
port `5434`/HTTP port availability and container limits, negative startup
refusal + disposal + lock release on crash/shutdown, real browser
cookie/CORS/CSRF behavior, and Saketh's frontend origin + W11 client storage
namespace confirmation.

## Phase 4.8.3M.3B.1 — Controlled integration infrastructure provisioning

**Verdict: `INTEGRATION INFRASTRUCTURE PROVISIONED — READY FOR LIVE DATABASE ACCEPTANCE`.**
No negative write probes, authentication seed, Inventory business fixtures,
backend/frontend server startup, API freeze, live frontend authorization, or
PR #5 approval occurred in this phase.

**Authorization and baseline.** Executed after explicit user approvals for
Option B provisioning, container-local `psql` (`127.0.0.1:5432` inside
`makerspace-v2-integration-db`, paired with host-side `127.0.0.1:5434` driver
verification), restrictive user-only private credentials, and the revised host
RAM gate (preferred `>= 2.00 GiB`, minimum `>= 1.50 GiB`, pause below
`1.00 GiB`; initial `1.98 GiB` paused, resumed once free RAM reached
`3.07 GiB`). Baseline verified `feature/phase-4-inventory-backend` at
`093de0c1818da8c9198bce31e5f6e19b111a8f35` (`41` modified tracked, `21`
untracked, `0` staged, `62` total; `0` diffs vs `before_hashes_483m3b1.json`;
record `a02bd38f...61870`, frontend handoff `c1a4b53a...11a736`).

**Private credentials.** Three distinct `43`-character random passwords
generated via Python `secrets.token_urlsafe(32)` and written outside the
repository and OneDrive under
`C:\Users\sivxr\.makerspace-v2-integration\private\` (`compose.env`:
`INTEGRATION_CLUSTER_ADMIN_PASSWORD`; `backend.env`:
`INTEGRATION_POSTGRES_PASSWORD`, `INTEGRATION_RUNTIME_POSTGRES_PASSWORD`).
Windows ACLs stripped inheritance and granted full control strictly to
`SIVARAM\sivxr`. No password was printed, logged, passed on CLI argv, or
committed; root `.env` was never inspected.

**Actual provisioned infrastructure (protected infrastructure untouched).**
- Compose project: `makerspace-v2-integration`
  (`D:\Makerspace-Capstone\infrastructure\docker-compose.integration.yml`,
  validated in memory with private `--env-file` and cleared shell overrides).
- Container: `makerspace-v2-integration-db`
  (`ID: 122a0192e8e5dabb4d8a0fa833c47883d7d1bdb4b9e7af8f02e5561ce295d119`,
  `postgres:15-alpine`, PostgreSQL `15.18` / `150018`, `Up`, `scram-sha-256`).
- Network / volume / binding: `makerspace-v2-integration_default`,
  `makerspace_v2_integration_postgres_data` (`/var/lib/postgresql/data`),
  loopback `127.0.0.1:5434->5432/tcp`.
- Protected containers remained running untouched (`makerspace-v2-db` on
  `127.0.0.1:5433`, `makerspace-db` on `5432`); `erp_*` and existing volumes
  were untouched.

**Cluster identity, roles, DB, and private extension schema.**
- Container-local `psql` (`127.0.0.1:5432`) and host-side `psycopg`
  (`127.0.0.1:5434`) returned identical `system_identifier = 7724608462370189352`
  (`postgres`, `makerspace_v2_integration_cluster_admin`, `log_statement=none`).
  Pre-create cluster contained only `postgres` and the cluster admin role.
- Created `makerspace_v2_integration_user` and
  `makerspace_v2_integration_runtime` (`LOGIN`, no superuser/createdb/
  createrole/replication/bypassrls, `rolinherit=true`, zero memberships), and
  database `makerspace_v2_integration` owned by
  `makerspace_v2_integration_user`.
- Created schema `integration_extensions` (`REVOKE ALL` from `PUBLIC` and
  runtime), installed `btree_gist` owned by cluster admin, granted `USAGE`
  only to `makerspace_v2_integration_user`, and set owner DB-level
  `search_path = public, integration_extensions`. Both separate host-side
  logins (`owner` and `runtime`) verified on `127.0.0.1:5434` (`0` tables).

**Migration and runtime grants.**
- `uv run --no-env-file --offline --no-sync --project backend alembic -c backend/alembic.ini -x target=integration upgrade d5e2a8c1f409`
  (clean env, `APP_DB_TARGET=integration`, owner creds only, cluster admin pw
  absent): **exit `0` in `1.94 s`** (` -> b6da89723292 -> 9a9a7e530518 -> c4d19f2e8a10 -> d5e2a8c1f409`).
- Confirmed `29` public base tables (`0` non-owner), `btree_gist` remained in
  `integration_extensions`, and `excl_no_overlapping_active_bookings` resolved
  `('gist_uuid_ops', 'integration_extensions')` and `('range_ops', 'pg_catalog')`.
- Applied `infrastructure/sql/002_integration_runtime_role_template.sql`
  unmodified as `makerspace_v2_integration_user` via container-local `psql -X -v ON_ERROR_STOP=1`:
  **exit `0`** (all `DO` guards, `REVOKE`, `ALTER DEFAULT PRIVILEGES`, `GRANT`,
  and `COMMIT` succeeded).

**Read-only post-provision gate (host-side `127.0.0.1:5434`, `SET TRANSACTION READ ONLY`).**
- Owner & runtime identities verified separately (`server_version_num=150018`,
  `inet_server_port()=5432`, `transaction_read_only=on`).
- Revision `['d5e2a8c1f409']` (`1` row), `29` public base tables all owned by
  `makerspace_v2_integration_user`, `28/28` application tables at `0` rows.
- Runtime flags `(True, False, False, False, False, False, True)`, memberships
  `[]`, owned objects `0`, `alembic_version` `SELECT=False`.
- DB privileges `(rt CONNECT/CREATE/TEMP, PUBLIC CONNECT/CREATE/TEMP) = (True, False, False, False, False, False)`.
- Schema privileges: `integration_extensions` (`rt USAGE/CREATE=False/False`,
  `owner USAGE=True`, `PUBLIC=False`); `public` (`rt USAGE/CREATE=True/False`,
  `owner USAGE=True`, `PUBLIC=False`).
- Exact `29/29` table privilege matrix matched (`5` append-only `SELECT, INSERT`;
  `22` operational `SELECT, INSERT, UPDATE`; `user_roles` `SELECT, INSERT,
  UPDATE, DELETE`; `alembic_version` none). Zero `PUBLIC` table grants, zero
  column ACLs, zero grant options, and zero `public` routine grants (`0, 0, 0, 0`).
- `uv --directory backend run --no-env-file --offline --no-sync python -m app.cli.integration verify-owner --target integration`: **exit `0`**.

**Host memory and container resource checkpoints (`15.65 GiB` total host RAM):**
1. Before provisioning: `FreeRAM_GB=3.07` (`3,295,416,320` bytes).
2. After container start: `FreeRAM_GB=3.35` (`3,599,867,904` bytes); container `CPU=0.03%`, `Mem=32.5MiB / 7.581GiB (0.42%)`, `PIDs=6`.
3. After Alembic migration: `FreeRAM_GB=3.11` (`3,341,840,384` bytes); container `CPU=1.21%`, `Mem=42.76MiB / 7.581GiB (0.55%)`, `PIDs=6`.
4. After runtime grants: `FreeRAM_GB=3.18` (`3,416,981,504` bytes); container `CPU=0.02%`, `Mem=42.48MiB / 7.581GiB (0.55%)`, `PIDs=6`.
5. Final verification: `FreeRAM_GB=3.15` (`3,380,252,672` bytes); container `CPU=0.03%`, `Mem=43.25MiB / 7.581GiB (0.56%)`, `PIDs=6`.

**Remaining live gates (M.3B.2 / M.3C / later):** Negative privilege probes
(`SQLSTATE 42501` on append-only, operational `DELETE`/`TRUNCATE`, `TEMP`,
`alembic_version`, schema `CREATE`), runtime `excl_no_overlapping_active_bookings`
(`SQLSTATE 23P01` without schema `USAGE`), negative startup refusal/disposal/
lock-release checks, guarded `seed-auth`, runtime server startup/health/
restart persistence, browser cookie/CORS/CSRF validation, Saketh's origin & W11
namespace confirmation, M.3C Inventory fixtures, full backend regression,
R01/R02, final API freeze, live frontend integration, and PR #5 approval.

## Phase 4.8.3M.3B.2 — Live integration database acceptance

**Verdict: `LIVE INTEGRATION DATABASE ACCEPTANCE PASSED`.**
Zero P0, P1, P2, or P3 defects were found. No persistent probe rows remain.
No authentication seed, persistent Inventory fixtures, backend/frontend server
startup, browser acceptance, API freeze, live frontend authorization, or PR #5
approval occurred in this phase.

**Authorization and baseline.** Authorized bounded rollback-only live database
acceptance probes against `makerspace_v2_integration` (`127.0.0.1:5434`,
server port `5432`, PostgreSQL `15.18` / `150018`, container
`makerspace-v2-integration-db` ID
`122a0192e8e5dabb4d8a0fa833c47883d7d1bdb4b9e7af8f02e5561ce295d119`, Compose
project `makerspace-v2-integration`, volume
`makerspace_v2_integration_postgres_data`, `system_identifier = 7724608462370189352`).
Verified branch `feature/phase-4-inventory-backend`, `HEAD`
`093de0c1818da8c9198bce31e5f6e19b111a8f35`, `41` modified tracked + `21`
untracked = `62` files, `0` staged, `DIFFS: 0 []` vs
`before_hashes_483m3b1.json` with record `170a6d6b...f410e` and frontend handoff
`c1a4b53a...11a736`. Port `8000` confirmed idle.

**Pre-probe and post-probe read-only gates (`SET TRANSACTION READ ONLY`, host `127.0.0.1:5434`).**
Both gates returned `PASSED`: exact owner/runtime identities,
`system_identifier = 7724608462370189352` (verified via separate read-only
cluster-admin connection without elevating runtime), revision
`['d5e2a8c1f409']` (`1` row), `29` public base tables all owned by
`makerspace_v2_integration_user`, `28/28` application tables empty (`0` rows),
schemas `['integration_extensions', 'public']`, runtime flags `(True, False,
False, False, False, False, True)`, memberships `[]`, owned objects `0`,
`runtime search_path = '"$user", public'`, `alembic_version SELECT=False`,
`integration_extensions USAGE=False` / `CREATE=False`, `PUBLIC` ACLs / column
ACLs / grant options / public routine ACLs all `0`.

**Actual rollback-only runtime probes** (guarded `integration_runtime_engine`,
existing private creds under `C:\Users\sivxr\.makerspace-v2-integration\private\`,
`uv --no-env-file`, `SET LOCAL lock_timeout = '5s'`,
`SET LOCAL statement_timeout = '5s'`, savepoints around expected denials, zero
commits, explicit `rollback()` in `finally`):
- *Two probe-script iterations (rolled back cleanly, zero DB changes):* (1)
  SQLAlchemy `text()` parsed `:true` inside literal JSON `'{"ok":true}'` on
  `idempotency_records` (switched to bound `:body`); (2) `notifications` update
  omitted `read_at = now()`, triggering `ck_notifications_read_state_consistency`.
- *Append-only tables (`5/5` passed):* `audit_logs`, `inventory_movements`,
  `request_reviews`, `booking_events`, and `idempotency_records` each verified
  `INSERT OK`, `SELECT OK`, `UPDATE WHERE false` (`42501`), `UPDATE` row
  (`42501`), `DELETE WHERE false` (`42501`), `DELETE` row (`42501`),
  `has_table_privilege('TRUNCATE') = False`, `TRUNCATE` without `CASCADE`
  (`42501`), and exact temporary row unchanged.
- *Operational tables (`23/23` passed):* Representative valid
  `INSERT`/`SELECT`/`UPDATE` succeeded on `users`, `resources`,
  `resource_assets`, `resource_allocations`, `resource_returns`, and
  `notifications`. All `22` non-`user_roles` operational tables denied both
  `DELETE WHERE false` and `TRUNCATE` with `SQLSTATE 42501`. `user_roles`
  allowed valid temporary row `DELETE` (`0` rows remaining) and denied
  `TRUNCATE` with `SQLSTATE 42501`.
- *Metadata and DDL denials (`6/6` `SQLSTATE 42501`):* `SELECT` on
  `public.alembic_version`, `CREATE TABLE` in `public`, `CREATE TEMP TABLE`,
  `CREATE SCHEMA`, `CREATE TABLE` in `integration_extensions`, and
  `SELECT integration_extensions.gbt_text_same(NULL::text, NULL::text)`.
- *Private extension & booking exclusion probe (`excl_no_overlapping_active_bookings`):*
  Under ordinary runtime `search_path = '"$user", public'` with no `USAGE` on
  `integration_extensions`: (A) first active booking `[10:00, 11:00)` on
  `asset1` succeeded; (B) non-overlapping `[12:00, 13:00)` on `asset1`
  succeeded; (C) adjacent half-open `[11:00, 12:00)` on `asset1` succeeded;
  (D) overlapping `[10:30, 11:30)` on `asset1` rejected with
  **`SQLSTATE 23P01`** (absent, A/B/C intact); (E) overlapping `[10:30, 11:30)`
  on `asset2` succeeded. `integration_extensions` remained owned by
  cluster admin with `USAGE=False`/`CREATE=False` for runtime and no `PUBLIC`
  access; operator classes remained `[('gist_uuid_ops', 'integration_extensions'), ('range_ops', 'pg_catalog')]`.

**Host RAM and container measurements (`15.65 GiB` total host RAM, no pressure or timeouts):**
1. Before probes: `FreeRAM_GB=3.01` (`3,232,399,360` B); container `CPU=0.00%`, `Mem=44.77MiB / 7.581GiB (0.58%)`, `PIDs=6`.
2. After append-only & operational probes: `FreeRAM_GB=2.96` (`3,178,102,784` B); container `CPU=0.02%`, `Mem=48.86MiB / 7.581GiB (0.63%)`, `PIDs=7`.
3. After booking probes: `FreeRAM_GB=2.97` (`3,190,267,904` B); container `CPU=0.02%`, `Mem=49.5MiB / 7.581GiB (0.64%)`, `PIDs=7`.
4. Final: `FreeRAM_GB=2.98` (`3,202,899,968` B); container `CPU=0.02%`, `Mem=45.3MiB / 7.581GiB (0.58%)`, `PIDs=6`.

**Frontend configuration confirmation (superseding pending-confirmation status in M.3B.1):**
- Confirmed by Saketh (source compatibility reported; authenticated browser
  compatibility remains unverified):
  - Frontend origin: `http://127.0.0.1:3000`
  - Backend API base: `http://127.0.0.1:8000/api/v1`
  - Integration cookie: `ms_integration_session`
  - Frontend env var: `NEXT_PUBLIC_RECOVERY_ENVIRONMENT_ID`
  - Approved initial dataset identity: `makerspace-v2-local-integration`
  - Frontend Inventory commit: `b632a7ad060059dff1f48b0c7f5ac3368e7bf15e`
  - W11 namespace: `makerspace.inventory.recovery.v2.env-<hexEnvironment>.api-<hexApi>.actor-<hexActor>.<operation>.target-<hexTarget>` (deterministic UTF-8 hex encoding; five semantic recovery fields unchanged; existing v1 handles preserved unresolved; no automatic reassignment, migration, or deletion; dataset identity remains stable across dataset-preserving restarts/migrations; replacement datasets require a new identity).

**Remaining live acceptance gates:** Negative startup refusal/engine-disposal/
lock-release checks, guarded `seed-auth`, runtime server startup/health/
restart persistence, authenticated browser cookie/CORS/CSRF acceptance, M.3C
Inventory business fixtures, full backend regression, R01/R02, final API
freeze, live frontend integration, and PR #5 approval.

## Phase 4.8.3M.3B.3A & M.3B.3 — Integration authentication and runtime acceptance

**Verdict: `INTEGRATION AUTHENTICATION AND RUNTIME ACCEPTANCE PASSED`.**
Includes real headless Google Chrome CDP security acceptance from
`http://127.0.0.1:3000` (not final Saketh frontend integration). Zero P0, P1,
P2, or P3 implementation defects were found. No persistent Inventory business
fixtures, API freeze, live frontend authorization, or PR #5 approval occurred.

**Authorization and baseline.** Verified branch
`feature/phase-4-inventory-backend`, `HEAD`
`093de0c1818da8c9198bce31e5f6e19b111a8f35`, `41` modified tracked + `21`
untracked = `62` files, `0` staged, `DIFFS: 0 []` vs
`before_hashes_483m3b2.json` with record `a3f810b1...bec2c` and frontend handoff
`c1a4b53a...11a736`. Target container `makerspace-v2-integration-db`
(`122a0192e8e5dabb4d8a0fa833c47883d7d1bdb4b9e7af8f02e5561ce295d119`, Compose
project `makerspace-v2-integration`, `127.0.0.1:5434->5432/tcp`, volume
`makerspace_v2_integration_postgres_data`, `system_identifier = 7724608462370189352`,
revision `d5e2a8c1f409`, `28/28` app tables empty pre-seed). Ports `3000` and
`8000` confirmed free before startup.

**Negative startup acceptance (`10/10` passed, port `8000` stayed closed, zero secret leaks):**
- Live subprocesses (`uv --directory backend run --no-env-file --offline --no-sync python -m app.cli.integration`):
  - **A.** Missing `--target`: `rc=2`.
  - **B.** Missing `APP_DB_TARGET=integration`: `rc=1`.
  - **C.** Incomplete creds (missing `INTEGRATION_RUNTIME_POSTGRES_PASSWORD`): `rc=1`.
  - **D.** Ambient `PGHOST`, `DATABASE_URL`, and `POSTGRES_PASSWORD` fallback (missing owner pw): all `rc=1`.
  - **E.** Invalid port `5433`: `rc=1`.
  - **F.** Owner creds supplied as runtime: `rc=1`.
  - **G.** Wrong owner password against live `127.0.0.1:5434`: `rc=1` (redacted error).
  - **J.** Concurrent `operator.lock` held: contender `rc=1` (`Another integration command owns the operator lock.`); subsequent `verify-owner --target integration` `rc=0`.
- Controlled in-process fault injections (real DB/roles untouched):
  - **H.** Owner revision mismatch: raised `IntegrationError`, `engine_disposed=True`.
  - **I.** Runtime identity mismatch in lifespan: raised `IntegrationError`, `engine_disposed=True`.
- Pre-seed read-only gate passed (`29` tables, `28/28` empty, revision `['d5e2a8c1f409']`).

**M.3B.3A ConPTY unblock, synthetic auth seed, and repeat-seed refusal.**
- Tool shell was non-TTY (`STDIN_ISATTY: False STDOUT_ISATTY: False`); non-DB
  `getpass` probe initially hung until cancelled (`0` stray processes).
- Verified native Windows ConPTY (`kernel32.CreatePseudoConsole`, zero new
  packages, unmodified `getpass` with `GetPassWarning` escalated to error):
  harmless disposable probe returned `rc=0`, `MATCH=True`, `SECRET_ECHOED=False`.
- Generated five distinct `43`-character synthetic passwords (`secrets.token_urlsafe(32)`,
  meeting Argon2id `12–128` policy) in
  `C:\Users\sivxr\.makerspace-v2-integration\private\actors.env`
  (`INT_ADMIN_PASSWORD`, `INT_READER_PASSWORD`, `INT_STUDENT_PASSWORD`,
  `INT_PLAIN_PASSWORD`, `INT_AUDITOR_PASSWORD`), inheritance stripped, ACL
  restricted strictly to `SIVARAM\sivxr:(F)`. Zero values printed or committed.
- Executed unmodified `seed-auth --target integration` via ConPTY using only
  `INTEGRATION_RUNTIME_POSTGRES_*`: **`rc=0`**, `"Five synthetic integration actors created."`,
  zero secrets echoed. Verified `users=5`, `roles=4` (`admin`: `27` perms,
  `integration_reader`: `inventory.read`, `integration_student`: `inventory.browse`,
  `integration_auditor`: `audit.read`; `int-plain` has no role), `permissions=27`,
  `role_permissions=30`, `user_roles=4`, `audit_logs=1`
  (`bootstrap.initial_admin_provisioned`), all Argon2id-hashed (`$argon2id$`),
  `22/28` remaining tables at `0`.
- Repeat `seed-auth --target integration`: **`rc=1`**
  (`Integration authentication tables are nonempty. One-shot seed refused.`),
  exact DB snapshot unchanged.

**Runtime startup, health, auth, cookie isolation, CORS/CSRF, and read RBAC.**
*(First scratch runner `task-5283` hit a `subprocess.PIPE` deadlock after ~40
access log lines; resolved in `task-5292` by redirecting server stdout/stderr
to scratch files — no production change.)*
- Started `serve --target integration --port 8000` (`127.0.0.1`, `workers=1`,
  `lifespan="on"`, `reload=False`, `uv --no-env-file`, PID `33416`):
  `/api/v1/health` `200`, `/api/v1/health/db` `200`, `pg_stat_activity` showed
  only `makerspace_v2_integration_runtime` (`1` connection, `0` owner connections).
  (Owner env scrubbing verified in source `cli/integration.py:73-75` and M.3A.1
  unit test.)
- All `5` synthetic actors logged in (`200`), `/auth/me` (`200`, exact roles/
  perm counts), `/auth/csrf` (`200`, stable token), unauthenticated `/auth/me`
  (`401`), invalid login (`401`). Cookie `ms_integration_session` carried
  `HttpOnly`, `SameSite=lax`, `Path=/`, `Max-Age=86400`, no `Secure`, no
  `ms_session`, zero password/hash leaks.
- Cookie isolation: `PASSED` (`ms_session` alone `401`; unrelated `ms_session`
  did not override `ms_integration_session`; logout cleared only
  `ms_integration_session`).
- Origin/CORS/CSRF: allowed `http://127.0.0.1:3000` preflight `200` with
  `Allow-Credentials: true` and `Content-Type,X-CSRF-Token,Idempotency-Key`;
  disallowed `http://localhost:3000` and `http://127.0.0.1:3001` preflights
  `400` (no ACAO); allowed+missing/invalid CSRF `403`; disallowed Origin+valid/
  invalid CSRF `403`; Inventory `CSRF_INVALID` and `ORIGIN_REJECTED` codes
  verified; absent Origin + valid CSRF logout `200`.
- Read RBAC (`5` actors × `7` endpoints): `admin` `200` on all `7` (W11
  `unknown`, `no-store`); `reader` `200` on admin resources/categories/movements
  and `403` on student/audit/W11 (`PERMISSION_DENIED`); `student` `200` on
  student catalog and `403` on admin/movements/audit/W11 (`PERMISSION_DENIED`);
  `plain` `403` on all `7`; `auditor` `200` on `audit-logs` and `403` on all
  Inventory/W11 endpoints (`PERMISSION_DENIED`). Unauthenticated W11 `401`
  (`no-store`). Zero movement/idempotency/business audit rows created.

**Real headless Google Chrome CDP probe (`C:\Program Files\Google\Chrome\Application\chrome.exe`, `websockets` stdlib dep, zero installs, zero passwords in HTML/logs/prompts):**
- Served minimal empty pages on `127.0.0.1:3000` (allowed) and `127.0.0.1:3001`
  (disallowed) in disposable Chrome context.
- Cross-origin login `200`; `document.cookie` excluded `ms_integration_session`
  and `ms_session`; CDP cookie metadata confirmed `name=ms_integration_session`,
  `httpOnly=true`, `secure=false`, `sameSite=Lax`, `path=/`, `domain=127.0.0.1`.
- Credentialed `/auth/me` (`200`, `27` perms), `/auth/csrf` (`200`), W11 lookup
  (`200`, `unknown`, `cache-control: no-store`), missing/invalid CSRF (`403`),
  valid logout (`200`, cookie cleared, subsequent `/auth/me` `401`).
- Disallowed Origin `http://127.0.0.1:3001` blocked by browser CORS
  (`blocked: true`, `TypeError`). Temp servers stopped; ports `3000`/`3001` released.

**Restart persistence and final DB state.**
- Stopped PID `33416` (port `8000` released, `active_other_connections=[]`,
  `operator.lock` released). Restarted without reseeding (PID `4708`):
  `/api/v1/health` and `/api/v1/health/db` `200`; pre-restart `int-reader`
  session survived restart (`200`), then logged out cleanly; all `5` accounts
  logged in and logged out cleanly after restart. Stopped PID `4708`.
- Final read-only DB gate (dataset `makerspace-v2-local-integration`, revision
  `['d5e2a8c1f409']`, `29` tables all owner-owned, `active_other_connections=[]`):
  - Non-zero auth/session/audit tables: `users=5`, `roles=4`, `permissions=27`,
    `role_permissions=30`, `user_roles=4`, `user_sessions=21`, `audit_logs=38`
    (includes earlier interrupted scratch run `task-5283` auth rows; zero
    manual deletions).
  - All `21` remaining business/AI/document tables = `0`:
    `booking_events`, `booking_extensions`, `categories`, `damage_reports`,
    `idempotency_records`, `inventory_movements`, `machine_bookings`,
    `maintenance_records`, `notifications`, `project_members`,
    `project_resources`, `projects`, `rag_document_versions`, `rag_documents`,
    `request_reviews`, `resource_allocations`, `resource_assets`,
    `resource_request_items`, `resource_requests`, `resource_returns`,
    `resources`.

**Host RAM, container, and `uv` wrapper working-set checkpoints (`15.65 GiB` total RAM):**
1. Preflight: `FreeRAM_GB=3.17` (`3,409,129,472` B); container `CPU=0.00%`, `Mem=44.8MiB / 7.581GiB (0.58%)`, `PIDs=6`.
2. After seed: `FreeRAM_GB=3.25` (`3,492,806,656` B); container `CPU=0.02%`, `Mem=45.54MiB / 7.581GiB (0.59%)`, `PIDs=6`.
3. After startup: `FreeRAM_GB=3.66` (`3,932,225,536` B); container `CPU=0.02%`, `Mem=46.65MiB / 7.581GiB (0.60%)`, `PIDs=7`; `uv` parent PID WS `17.05 MiB`.
4. During Chrome check: `FreeRAM_GB=3.65` (`3,918,929,920` B); container `CPU=0.02%`, `Mem=47.73MiB / 7.581GiB (0.61%)`, `PIDs=7`; `uv` parent PID WS `17.05 MiB`.
5. After restart: `FreeRAM_GB=3.60` (`3,866,075,136` B); container `CPU=0.00%`, `Mem=46.65MiB / 7.581GiB (0.60%)`, `PIDs=7`; `uv` parent PID WS `17.06 MiB`.
6. Final shutdown: `FreeRAM_GB=3.69` (`3,959,517,184` B); container `CPU=0.02%`, `Mem=45.29MiB / 7.581GiB (0.58%)`, `PIDs=6`.

**Remaining gates:** M.3C persistent Inventory business fixtures, final Saketh
frontend live integration, full backend regression, R01/R02, final API freeze,
and PR #5 approval.

---

### Phase 4.8.3M.3C.1 — Synthetic Inventory Fixture Manifest (Planning Only)

**Date:** `2026-12-29`
**Verdict:** `INVENTORY FIXTURE MANIFEST READY FOR CONTROLLED EXECUTION`

**Baseline and unchanged state:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @
  `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`41` modified tracked + `21`
  untracked = `62` files, `0` staged, `diffs=[]`).
- Protected handoff SHA-256 unchanged:
  `c1a4b53af3e402a3999706ffafd36ec6eba4dda5e1d3124aca7d991ca611a736`.
- Read-only DB gate verified unchanged (`system_identifier=7724608462370189352`,
  revision `d5e2a8c1f409`, `29` tables, `acls_ok=true`, `other_connections=[]`,
  `users=5`, `roles=4`, `permissions=27`, `role_permissions=30`, `user_roles=4`,
  `user_sessions=21`, `audit_logs=38`, `21/28` application tables empty).

**Approved manifest (stored outside repository, zero credentials):**
- File: `inventory_fixture_manifest_m3c1.json` (`71,450` bytes)
- SHA-256: `6e7d8f6c5d2651cd9bd10a563bc630407e891e5790e633f79fd68a8f6f613129`
- Planned scope: `5` categories (`4` active, `1` inactive empty root), `9`
  resources (`5` consumable, `2` reusable_tool, `2` asset; `8` active, `1`
  inactive), `6` serialized assets (`5` available, `1` retired; `4` bookable,
  `2` non-bookable), `34` sequential mutations (`17` expected movements, `18`
  expected durable `idempotency_records`, `34` expected Inventory audit events).
- All W10 `Idempotency-Key` values verified `<= 86` chars after actor-prefix
  formatting (strictly within the `100`-char `inventory_movements.idempotency_key`
  limit). Secret-marker check passed.

---

### Phase 4.8.3M.3C.2 — Controlled Authenticated Inventory Fixture Execution and Acceptance

**Date:** `2026-12-29`
**Verdict:** `PERSISTENT INVENTORY FIXTURE ACCEPTANCE PASSED`

**Target and preflight:**
- Host/port/DB: `127.0.0.1:5434` / `makerspace_v2_integration`, owner
  `makerspace_v2_integration_user`, runtime `makerspace_v2_integration_runtime`,
  container `makerspace-v2-integration-db` (project `makerspace-v2-integration`,
  volume `makerspace_v2_integration_postgres_data`),
  `system_identifier=7724608462370189352`, Alembic revision `d5e2a8c1f409`,
  dataset `makerspace-v2-local-integration`.
- Preflight verified `29/29` exact table ownership and ACL matrix, `21/28`
  empty application tables, ports `3000`/`3001`/`8000` free, host available RAM
  `3.095 GiB` (`>= 2 GiB`).
- Manifest verified byte-for-byte (`71,450` bytes, SHA-256
  `6e7d8f6c5d2651cd9bd10a563bc630407e891e5790e633f79fd68a8f6f613129`).

**Private execution journal:**
- Path: `C:\Users\sivxr\.makerspace-v2-integration\private\m3c2_execution_journal.json`
- ACL: `SIVARAM\sivxr:(I)(F)` (user-only inherited full control).
- Status: `completed` (`34/34` original mutations `committed`, `20` UUID aliases).
- Size / SHA-256: `46,392` bytes /
  `29487aa65c36ffa2ed4a165218ee3fdb52359d7dd404d2659a8a728ffdb7b57f`.
- Bound to manifest SHA-256, dataset identity, cluster `system_identifier`,
  database name, branch/HEAD, and `int-admin` UUID
  (`c2c7fc8f-cd09-467c-8b50-816a35f6a807`). Atomic temp-write + `fsync` +
  replace prior to each dispatch; secret-leak scan passed (zero passwords,
  cookies, session tokens, CSRF tokens, or DB credentials).

**Guarded server execution and original mutations (`34` calls, `int-admin`):**
- Launched via `uv run --no-sync --no-env-file python -m app.cli.integration serve --target integration --port 8000`
  (`cwd=backend`, `APP_DB_TARGET=integration`, clean env without root `.env`,
  1 worker, lifespan on, reload off). `/api/v1/health` and `/api/v1/health/db`
  returned `200`; `pg_stat_activity` showed only
  `makerspace_v2_integration_runtime` connections across runs (`PID 16456`,
  `PID 21388`, `PID 10872`).
- Note on runner resume: initial `execute_m3c2.py` run committed all `34/34`
  original mutations and stopped cleanly (`operator.lock` released) when a
  post-mutation check queried `public.alembic_version` over the least-privilege
  runtime role (`InsufficientPrivilege`, confirming runtime isolation). Part 2
  (`verify_m3c2_part2.py`) resumed strictly from the committed journal without
  re-dispatching any original mutation.
- Original mutation breakdown (`34/34` committed, zero retries, expected
  status/revision/balance/movement/durable/audit deltas verified after each
  mutation): `5` category creates (`201`), `1` category deactivate (`200`), `9`
  resource creates (`201`), `1` resource deactivate (`200`), `5` consumable
  receipts (`201`), `4` stock adjustments (`201`), `2` physical counts (`201`
  changed, `200` zero-diff), `6` asset registrations (`201`), `1` asset
  retirement (`200`).

**W10 exact replay matrix (`6` verification-only replays across all `5` ops):**
- All `6` returned HTTP `200`, `replayed=true`, exact match to stored original
  response snapshot, and zero table/movement/idempotency/audit/revision deltas:
  - `stock_receipt` (`m3c-v1-rcp-pla-01`, orig `201`, snapshot `12.500`/rev `"1"` vs current `10.125`/rev `"3"`).
  - `stock_adjustment` (`m3c-v1-adj-pla-01`, orig `201`, snapshot `11.250`/rev `"2"` vs current `10.125`/rev `"3"`).
  - `physical_count` changed (`m3c-v1-pc-pla-01`, orig `201`, `10.125`/rev `"3"`).
  - `physical_count` zero-diff (`m3c-v1-pc-pla-02`, orig `200`, `10.125`/rev `"3"`).
  - `asset_register` (`m3c-v1-areg-06`, orig `201`, snapshot `2.000`/rev `"2"` vs current `1.000`/rev `"3"`).
  - `asset_retire` (`m3c-v1-aret-lsr2`, orig `200`, `1.000`/rev `"3"`).

**W11 outcome recovery matrix (`9` checks, all `Cache-Control: no-store`):**
- `committed` with exact original HTTP status and response for all `6` ops
  (`target_type="resource"` for the first `5`, `target_type="resource_asset"`
  for `asset_retire`).
- Never-used key `m3c-v1-never-used-01` -> `200`, `outcome="unknown"`, all four
  associated fields `null`.
- `int-reader` -> `403`, `code="PERMISSION_DENIED"`, `no-store`.
- Authorized wrong-target (`res_solder_low` with PLA key) -> `409`,
  `code="IDEMPOTENCY_KEY_REUSED"`, `no-store`, no leaked target/response.

**Inventory, asset directory, student, and audit acceptance:**
- Categories: `5` total, `4` active, `1` inactive, `4` roots, `1` child under
  `cat_consumables`, pagination `limit=2` -> `total=5, len=2`.
- Resources: `9` total, `8` active, `1` inactive; types `consumable=5`,
  `reusable_tool=2`, `asset=2`; usage `take_away=6`, `onsite_only=2`, `both=1`;
  `requires_approval`: `true=7, false=2`; `location="Bay A - Shelf 2"` -> `2`;
  `q="PLA"` -> `1`; `q="INT-CON-"` -> `5`; pagination `limit=3` -> `total=9, len=3`,
  top `available_qty desc` = `INT-CON-PLA-001`.
- Stock statuses: all (`in_stock=5`, `low_stock=2`, `out_of_stock=2`), active
  (`in_stock=4`, `low_stock=2`, `out_of_stock=2`), legacy `low_stock_only`
  matches exclusive (`2` all, `2` active), `out_of_stock_only=2`.
- Dashboard `/api/v1/reports/dashboard`: `active_resource_count=8`,
  `low_stock_count=2`, `out_of_stock_count=2`, `total_on_hand_qty=21.000`,
  `total_available_qty=21.000`, reserved/allocated/unavailable `0.000`.
- Inclusive replenishment `/api/v1/reports/low-stock`: `total=4`
  (`INT-TOOL-HEX-001`, `INT-CON-GLV-003`, `INT-EQP-LSR-002`, `INT-CON-SLD-002`).
- Movements: `17` total (`limit=5` -> `total=17, len=5`); `stock_receipt=11`,
  `consumable_adjustment=2`, `admin_correction=1`, `loss_write_off=2`,
  `retirement_disposal=1`; `purchase_order` ref pair -> `1`; `asset_lsr_2` -> `2`.
- Assets: `6` total (`available=5`, `retired=1`, `reserved=allocated=maintenance=damaged=lost=0`,
  `bookable=4`, `nonbookable=2`, `needs_attention=0`). Retired `asset_lsr_2`
  visible in detail with `is_bookable=false`, `max_booking_duration_minutes=null`.
  Normal detail omits `notes`; `int-admin` `/admin` detail returns exact
  synthetic `notes`; `int-reader` `/admin` detail -> `403 PERMISSION_DENIED`.
- RBAC (separate cookie jars): `int-student` catalog browse returns `8` active
  resources and `4` active categories with exact student-safe field allowlists,
  inactive resource -> `404`, `/inventory/resources` -> `403`; `int-auditor`
  `/audit-logs` -> `200` (`total=78` at check time); `int-reader` `/audit-logs`
  -> `403`, `/inventory/resources` -> `200`; `int-plain` denied all three (`403`).

**Final read-only PostgreSQL reconciliation and restart persistence:**
- Restarted cleanly (`run2` PID `21388` stopped, `operator.lock` released;
  `run3` PID `10872` started, `/health` & `/health/db` `200`, runtime-only DB
  connection verified). Pre-restart `int-admin` session persisted; PLA
  (`10.125`, rev `"3"`, `3` movements), retired `asset_lsr_2`, and W11
  `asset_retire` `committed` outcome all persisted identically. All `5`
  acceptance sessions logged out (`200`), `run3` stopped cleanly,
  `operator.lock` released, `final_other_conns=[]`, container left running.
- Final DB table counts (`revision=['d5e2a8c1f409']`, `acls_ok=true`, `0` orphan
  assets, `16` unrelated workflow/AI/document/notification tables = `0`):
  - Inventory fixtures: `categories=5`, `resources=9`, `resource_assets=6`,
    `inventory_movements=17` (unique keys, max len `86 <= 100`),
    `idempotency_records=18` (all `expires_at IS NULL`, all stored snapshots
    equal original HTTP responses).
  - Auth/audit: `users=5`, `roles=4`, `permissions=27`, `role_permissions=30`,
    `user_roles=4`, `user_sessions=27`, `audit_logs=83`.
  - Exact `audit_logs` split: **`34` Inventory business events** (`asset.registered=6`,
    `asset.retired=1`, `category.created=5`, `category.deactivated=1`,
    `inventory.physical_count_adjusted=1`, `inventory.physical_count_verified=1`,
    `inventory.stock_adjusted=4`, `inventory.stock_receipt_recorded=5`,
    `resource.created=9`, `resource.deactivated=1`; `0` non-admin actors) +
    **`49` non-Inventory events** (`auth.login=27`, `auth.logout=21`,
    `bootstrap.initial_admin_provisioned=1`).
- Final resource balances / revisions (`reserved=allocated=unavailable=0.000`):
  - `INT-CON-PLA-001`: `10.125` / `"3"` (`3` mv, `4` idem)
  - `INT-CON-SLD-002`: `3.500` / `"1"` (`1` mv, `1` idem)
  - `INT-CON-GLV-003`: `0.000` / `"2"` (`2` mv, `2` idem)
  - `INT-CON-TAPE-004`: `2.375` / `"1"` (`1` mv, `1` idem)
  - `INT-CON-RSN-005` (inactive): `3.000` / `"3"` (`3` mv, `3` idem)
  - `INT-TOOL-HEX-001`: `0.000` / `"0"` (`0` mv, `0` idem)
  - `INT-TOOL-CAL-002`: `2.000` / `"2"` (`2` mv, `2` idem)
  - `INT-EQP-CNC-001`: `2.000` / `"2"` (`2` mv, `2` idem)
  - `INT-EQP-LSR-002`: `1.000` / `"3"` (`3` mv, `3` idem)

**Resource checkpoints:**
- Before start: `FreeRAM_GB=3.095`; container `CPU=0.02%`, `Mem=44.92MiB / 7.581GiB`, `PIDs=6`.
- After `run1` start: `FreeRAM_GB=3.176`; container `CPU=0.00%`, `Mem=47.41MiB / 7.581GiB`, `PIDs=7`.
- During `run2`: `FreeRAM_GB=2.593`; container `CPU=0.00%`, `Mem=47.91MiB / 7.581GiB`, `PIDs=7`.
- After `run3` shutdown: `FreeRAM_GB=2.741`; container `CPU=0.00%`, `Mem=46.29MiB / 7.581GiB`, `PIDs=6` (final inspect: `running`, `CPU=0.02%`, `Mem=45.55MiB / 7.581GiB`, `PIDs=6`).

**Preserved limitations:**
- Pooled positive-stock `reusable_tool` remains deferred (`INT-TOOL-HEX-001` at
  `0.000`) to Phase 5 contract review; aggregate stock policy unchanged.
- Asset statuses `reserved`, `allocated`, `maintenance`, `damaged`, `lost`,
  conditions `damaged`/`unusable`, non-zero reserved/allocated/unavailable
  counters, and workflow movements remain deferred to Phase 5 workflows.
- W11 `legacy_reconciliation_required` cannot be produced via W10 APIs and was
  not fabricated.
- HTTP acceptance does not prove live Saketh frontend compatibility, authorize
  live frontend operations, or declare final API freeze.

**Remaining gates:** live Saketh frontend integration against this persistent
environment, full backend regression, R01/R02 resolution, Phase 5 pooled
reusable-tool provisioning review, final API freeze, and PR #5 approval.

---

### Phase 4.8.3N — Final Frontend Handoff Consolidation (Documentation Only)

**Date:** `2026-12-29`
**Verdict:** `FINAL HANDOFF RELEASE CANDIDATE READY FOR INDEPENDENT REVIEW`

**Baseline and exclusions:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @
  `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`41` modified tracked + `21`
  untracked = `62` files, `0` staged, `diffs=[]` against
  `before_hashes_483m3c2.json` with record
  `88190985df9138f830d0df40ab9345128b786d4fc655762e1a287f173998b49f` and
  frontend handoff
  `c1a4b53af3e402a3999706ffafd36ec6eba4dda5e1d3124aca7d991ca611a736`).
- Zero production/test edits, zero migrations, zero DB connections, zero server
  starts, zero Docker/fixture/Git mutations, zero root `.env` reads, zero
  credential disclosure, and no API freeze declaration.

**Updated documentation:**
- `docs/handoff/frontend-integration-handoff.md`
  - Pre-edit SHA-256: `c1a4b53af3e402a3999706ffafd36ec6eba4dda5e1d3124aca7d991ca611a736` (`165,693` bytes)
  - Post-edit SHA-256: `743d7d1af8a3794a44bbdbde725e91396172b166d49c2bc6e847e49bb8a45836` (`188,190` bytes)
- Targeted updates incorporated: release-candidate status banner and updated
  `41+21=62` baseline; categorized non-aggregated verification summary
  (4.8.2E, 4.8.3D, 4.8.3H/I, 4.8.3L-A/L-B.1b/L-B.2b/L-C, M.3A–M.3C.2);
  historical OpenAPI snapshot limitations and Saketh frontend commit reference
  `b632a7ad060059dff1f48b0c7f5ac3368e7bf15e` (`592` reported Vitest tests, not
  rerun here); approved non-consumable aggregate prohibition (`422
  VALIDATION_ERROR`) replacing outdated unserialized acceptance prose while
  preserving historical replay/W11; lifecycle & restoration integrity guards
  (4.8.3K-A/K-B/L-B.1b/L-B.2b); Option B isolated integration environment
  settings and portable source-supported macOS setup instructions (clearly
  distinguished from verified Windows execution); `ms_integration_session` in
  §11; v2 frontend recovery storage namespace (`NEXT_PUBLIC_RECOVERY_ENVIRONMENT_ID`,
  `makerspace-v2-local-integration`) and 5-field semantic recovery handle
  (`actor_id`, `operation`, `target_type`, `target_id`, `idempotency_key`);
  five synthetic actors and RBAC matrix; M.3C.2 persistent dataset totals and
  per-resource final state table; fixture reproducibility status distinguishing
  outside-repo manifest `inventory_fixture_manifest_m3c1.json`
  (`6e7d8f6c5d2651cd9bd10a563bc630407e891e5790e633f79fd68a8f6f613129`), private
  journal, and tooling; aligned Checklist #8–#10/#13 and §14 release gates /
  traceability notes (`A12`, `A17`).

**Validation (`validate_handoff_483n.py` — offline, zero DB/env/network):**
- AST endpoint reconciliation vs `backend/app/api/*.py`: `99/99` unique paths
  matched (`missing_from_src=[]`, `missing_from_doc=[]`).
- JSON examples parsed: `20/20` valid (`bad_json=[]`).
- Markdown tables validated: `bad_tables=[]`.
- Line endings & hygiene: `1,746` CRLF, `0` LF-only, `trailing_ws_lines=[]`.
- Consistency scan confirmed zero Windows private paths, zero credential
  values, and no obsolete non-consumable acceptance guidance.

**Remaining release gates:** independent Codex review of this release
candidate, controlled backend commit/sync, live Saketh frontend acceptance,
full backend regression, R01/R02 resolution, Phase 5 pooled `reusable_tool`
provisioning & workflow fixtures, live Ollama acceptance, final committed
OpenAPI snapshot, final API freeze, and PR #5 approval and merge.


### Phase 4.8.3N.1A — Bounded release blocker corrections

Baseline verified on `feature/phase-4-inventory-backend` at
`093de0c1818da8c9198bce31e5f6e19b111a8f35`: 41 modified tracked files,
21 untracked files, zero staged. All 62 file hashes matched the independent
N.1 baseline. The handoff and this record began at
`743d7d1af8a3794a44bbdbde725e91396172b166d49c2bc6e847e49bb8a45836`
and `be95525cdd4598d050565b6799446c3fb2d8f5d8d69d3fa03a470e1095919d0e`
respectively.

- **N1-01:** The reproduced loser missed the durable row before locking, then
  evaluated a second long-key receipt or adjustment against the winner's
  committed maximum balance. The common movement service now distinguishes
  prospective balance-bound failures from other validation errors. Only the
  two affected HTTP handlers route that failure through the existing rollback
  and scoped durable-winner lookup. Exact matches replay the stored response.
  Target or payload mismatch remains a conflict. A miss still yields
  `422 VALIDATION_ERROR` with the original string detail. No business commit,
  lock, validation ordering or request precedence changed. A physical count
  carries a mandatory revision and uses a bounded observed on-hand quantity.
  Asset registration checks duplicate identifiers before its prospective
  increment; retirement decrements one unit. No equivalent prospective
  overflow replay path was identified for those operations.
- **N1-02:** Physical count is the only W10 mutation whose decimal quantity
  field accepts zero. It now fingerprints exact numerical zero
  as `0.000`; lookup also accepts the historical `-0.000` fingerprint of the
  same payload, with the same scope, target, revision and reason. Nonzero
  formatting and historical rounded nonzero-input replay are unchanged.
  The service receives the original decimal. Stored response and audit text,
  historical hashes, and W11 snapshots are preserved. No data is rewritten.
- **N1-03:** Asset registration and metadata PATCH now validate positive
  duration at or below the actual PostgreSQL signed INTEGER maximum,
  `2147483647`. The shared domain validator applies that bound to direct callers.
  A historical successful registration with a non-null duration must have
  persisted that exact validated integer. The service neither narrowed nor
  cleared an oversized registration input before insertion, and a nonbookable
  asset with a non-null duration was rejected. Consequently the stricter
  request bound does not exclude previously committable registration inputs.
  Existing omitted/null PATCH behavior, bookability and lifecycle checks
  remain in place. No database type or migration changed.

**Guarded offline commands and evidence.** The PowerShell stdin wrapper used
`pytest.main(["-c", "backend/pyproject.toml", "-p", "no:cacheprovider",
*sys.argv[1:]])` with plugin autoload off. It disabled Settings dotenv sources
and blocked dotenv streams, psycopg and SQLAlchemy pool connects, outbound
network sockets, and native FAISS and Neo4j imports. The sole socket exception
allowed the standard library's Windows loopback socketpair emulation for
in-process TestClient. The invocation prefix for each run was:

```text
uv --cache-dir C:/Users/sivxr/.codex/visualizations/2026/12/27/01a2b897-9b40-7b21-a814-d253cd1a6cc5/uv-m3a run --no-env-file --offline --no-sync --project backend python -B - -q --tb=short
```

Pre-fix arguments:
`tests/backend/test_inventory_numeric_bounds.py -k 'winner_replays_after_prospective or historical_zero_hashes or oversized_asset_duration'`.
Collected **55**, selected **14**, **9 failed**, **5 passed**, **41 deselected**,
exit **1**, **2.67 s**. Both overflow races reached the real prospective value
check and mapped to `422`; five cross-sign zero cases conflicted; both larger
durations reached the mocked service boundary rather than being rejected by
request validation. The first post-fix pass exposed a redundant rollback on a
genuine overflow miss, which was removed before the final run.

Final invocations and per-file passed counts (all **zero failed**, **zero
deselected**, **exit 0**; one existing Starlette TestClient `httpx` deprecation
warning each):

1. `tests/backend/test_inventory_numeric_bounds.py` — **78/78** in **8.90 s**.
2. `tests/backend/test_inventory_error_codes.py tests/backend/test_inventory_http_idempotency.py tests/backend/test_inventory_outcome_recovery.py tests/backend/test_inventory_revision_validation.py tests/backend/test_phase_4_2_idempotency.py tests/backend/test_historical_nonconsumable_recovery.py`
   — **158/158** in **18.94 s** (27, 14, 23, 57, 25, 12 in argument order).
3. `tests/backend/test_asset_allocation_integrity.py tests/backend/test_inventory_lock_protocol.py tests/backend/test_phase_4_8_2b_alignment.py tests/backend/test_workflow_apis.py tests/backend/test_security_hardening.py`
   — **74/74** in **5.17 s** (43, 11, 12, 3, 5 in argument order).

Ruff lint and AST compilation passed on the nine touched Python files.
Ruff formatting differences outside the touched lines were retained.
`git --no-optional-locks -c core.safecrlf=false diff --check` passed.

**Prepared PostgreSQL acceptance, pending separate authorization.**
`tests/integration/test_postgres_phase_4_2.py -k n1a_` defines 15 cases.
Two separate authenticated runtime sessions test each of receipt and adjustment
with long keys, short keys, a revision guard, and an injected winner rollback.
The winner waits after flushing its durable record until PostgreSQL reports the
second request blocked on it, after both initial durable lookups missed. The
cases check exact W10 and W11 results, a single effect, fresh-key overflow,
changed-payload and wrong-target conflicts, and permission revocation. Other
cases cover changed and zero-difference physical counts, historical signed
fingerprints, cross-actor isolation, and booking-duration bounds with rejection
effects and registration replay. These cases were statically checked only.
No database, Docker, migration, server, native AI, or dependency operation took
place in this phase.

**N.1C handoff corrections pending.** Update W10 concurrent overflow recovery
(§8.2), exact signed-zero equivalence and unchanged historical snapshots (§§6
and 8.3), and the nullable integer duration range in asset request tables and
examples (§§4.2 and 4.4). Complete the private owner/runtime credential tuples
in §12.5 and update the old `app/main.py` references to the shared
`app/application.py` middleware and exception handlers in §§2.2 and 9.
The frontend handoff was preserved byte-for-byte. Independent PostgreSQL
acceptance and controlled commit preparation are separate gates.

---

### Phase 4.8.3N.1B — Independent Bounded Correction Acceptance

**Date:** `2026-12-29`
**Verdict:** `INDEPENDENT BOUNDED CORRECTION ACCEPTANCE PASSED`

**Baseline and independent source review:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @
  `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`42` modified tracked + `21`
  untracked = `63` files, `0` staged).
- Compared against `independent-483n1a-baseline.json`: `53/53` unrelated
  starting files unchanged; exact `10` modified/added files matched all `10`
  expected SHA-256 hashes; `docs/handoff/frontend-integration-handoff.md`
  unchanged (`743d7d1af8a3794a44bbdbde725e91396172b166d49c2bc6e847e49bb8a45836`).
- `backend/app/models/catalog.py`: single-line addition
  `MAX_BOOKING_DURATION_MINUTES = 2**31 - 1` (`2147483647`); zero ORM column,
  constraint, DDL, or migration changes (`max_booking_duration_minutes` remains
  nullable `Integer`).
- **N1-01 (`InventoryBalanceBoundsError`):** Raised only on prospective
  resulting balance overflow in `InventoryService.apply_movement()`
  (`backend/app/services/inventory.py:189-198`). `_recover_inventory_retry()`
  rolls back once, checks durable lookup with exact actor/operation/key/target/
  hash scope (preserving legacy barrier and authorization order), returns
  `200 replayed=true` on winner hit, raises `409 IDEMPOTENCY_KEY_REUSED` on
  mismatch (harmless second `db.rollback()` inside `_map_cat_err`, P3 note),
  and returns `422 VALIDATION_ERROR` directly without a redundant rollback on
  fresh-key miss. Remaining W10 ops: `physical_count` validates `counted_quantity`
  at input, `asset_retire` only decrements `-1`, and `asset_register` same-key
  race hits `dup_tag` (`ConflictError`) before line 177's prospective `+1` check.
- **N1-02 (signed-zero `physical_count`):** `is_zero()` canonicalizes to
  `"0.000"` while supplying `legacy_zero_request_hash` (`"-0.000"`) to both
  initial lookup and `_recover_inventory_retry()`. Nonzero hashes, historical
  rounded-payload compatibility, W11 snapshots, actor isolation, target checks,
  and permissions remain intact.
- **N1-03 (asset booking duration bounds):** `CreateAssetPayload`,
  `UpdateAssetPayload`, and `_validate_bookability()` share
  `1..2147483647`. No previously valid committed PostgreSQL `INTEGER` row
  becomes unreplayable.

**Static checks (no edits):**
- `ruff check` on all `9` affected Python files: **`All checks passed!`**
- In-memory AST parse (`python -B`): **`AST_OK: 9`**.
- `git diff --check`: **exit `0`** (standard LF/CRLF warnings only).
- `ruff format --check` (`7` files): `5` clean; `2` pre-existing unformatted
  lines outside N.1A's touched ranges (`workflows.py:144`, `assets.py:79,129`).

**Guarded offline acceptance (`guarded_pytest_m3a1.py` — no `.env`, DB, network, FAISS, Ollama, Neo4j):**
- Group A (`test_inventory_numeric_bounds.py`): **`78 passed, 1 warning in 9.11 s`**, exit `0`.
- Group B (`test_inventory_error_codes.py`, `test_inventory_http_idempotency.py`, `test_inventory_outcome_recovery.py`, `test_inventory_revision_validation.py`, `test_phase_4_2_idempotency.py`, `test_historical_nonconsumable_recovery.py`): **`158 passed, 1 warning in 19.36 s`**, exit `0`.
- Group C (`test_asset_allocation_integrity.py`, `test_inventory_lock_protocol.py`, `test_phase_4_8_2b_alignment.py`, `test_workflow_apis.py`, `test_security_hardening.py`): **`74 passed, 1 warning in 5.37 s`**, exit `0`.
- Combined distinct-group total: **`310/310` passed** (`1` existing `StarletteDeprecationWarning` per run). Cross-checked Group B+C collection count: `232`.

**Isolated PostgreSQL safety gates (`verify_test_db_readonly_483la.py` — `127.0.0.1:5433/makerspace_v2_test` only):**
- All **`6`** read-only gates (`Preflight`, post-`15` N.1A cases, post-`4.2`,
  post-`asset`, post-`stock`, post-`4.1`): **`GATE_STATUS: PASSED`**.
- Owner `makerspace_v2_test_user`, runtime `makerspace_v2_test_runtime`
  (`rolsuper=False, rolinherit=True, rolcreaterole=False, rolcreatedb=False, rolbypassrls=False`,
  memberships `[]`), revision `['d5e2a8c1f409']`, `29` tables (`1`
  `alembic_version`, `28/28` application tables empty after every run),
  append-only `SELECT, INSERT` only on `audit_logs`, `inventory_movements`,
  `idempotency_records`. Port `5434` integration DB never accessed.

**15 prepared N.1A PostgreSQL acceptance cases (`tests/integration/test_postgres_phase_4_2.py -k n1a -v --tb=short`):**
- Result: **`15 passed, 6 deselected, 1 warning in 27.32 s`**, exit `0`.
- N1-01 (`8` deterministic concurrency cases: `long`, `short`, `revision`,
  `rollback` × `receipts`, `adjustments`): all `8` asserted both initial
  durable misses (`len(initial_misses) == 2`) AND actual PostgreSQL lock-wait
  evidence (`holder = ANY(pg_blocking_pids(waiter))` + ungranted `pg_locks`
  via `_wait_for_row_lock_wait`) before releasing the winner; verified single
  `201` + `200 replayed=true` (or follower `201` on winner rollback),
  `99999999999.999` final balance, `1` movement, `1` audit, `1` durable record,
  `1` revision bump, W11 exact snapshot, fresh-key `422 VALIDATION_ERROR`,
  `409 IDEMPOTENCY_KEY_REUSED` on changed/wrong-target, and `403` after revoke.
- N1-02 (`6` cases: `"0"`, `"-0.000"`, `"-0.0"` legacy × start `"0"`, `"1"`):
  all `6` passed (`200`/`201` initial, exact canonical/legacy replay, W11,
  changed-payload/wrong-target `409`, actor isolation `unknown`, `403` revoke).
- N1-03 (`1` case): `2147483647` persisted on registration and PATCH,
  `2147483648`/`0`/`-1` rejected `422 VALIDATION_ERROR` with zero side effects,
  exact replay `200 replayed=true`, omission preserved, explicit `null` cleared.

**Adjacent PostgreSQL regressions (sequential, post-gate `PASSED` after each):**
- `tests/integration/test_postgres_phase_4_2.py -k "not n1a"`: **`6 passed, 15 deselected, 1 warning in 28.77 s`**, exit `0`.
- `tests/integration/test_postgres_asset_apis.py`: **`5 passed, 1 warning in 6.40 s`**, exit `0`.
- `tests/integration/test_postgres_stock_apis.py`: **`1 passed, 1 warning in 2.81 s`**, exit `0`.
- `tests/integration/test_postgres_phase_4_1_hardening.py`: **`1 passed, 1 warning in 2.22 s`**, exit `0`.

**Findings (zero P0, zero P1, zero P2; three P3/informational notes):**
- **P3-1:** `test_n1a_stock_duplicate_after_resource_lock` relies on Python
  timeouts (`Event.wait(30)`, `_wait_for_row_lock_wait(timeout=5.0)`,
  `future.result(timeout=10)`) without explicit SQL `SET LOCAL lock_timeout`/
  `statement_timeout`.
- **P3-2:** `_recover_inventory_retry()` performs a harmless second
  `db.rollback()` via `_map_cat_err()` on mismatch `ConflictError` exit.
- **P3-3:** Pre-existing `ruff format --check` differences outside N.1A edits
  (`workflows.py:144`, `assets.py:79,129`).

**Next gates (not started):** Phase 4.8.3N.1C handoff updates (`§8.2`, `§§6/8.3`,
`§§4.2/4.4`, `§12.5` credential tuples, `§§2.2/9` `app/application.py` refs),
controlled commit preparation, live Saketh frontend acceptance, full backend
regression, R01/R02, live Ollama, Phase 5 pooled `reusable_tool` review, final
API freeze, and PR #5 approval.

---

### Phase 4.8.3N.1C — Final Bounded Documentation Corrections

**Date:** `2026-12-29`
**Verdict:** `BOUNDED DOCUMENTATION CORRECTIONS COMPLETE — READY FOR PORTABLE FIXTURE PACKAGING`

**Baseline and exclusions:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @
  `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`42` modified tracked + `21`
  untracked = `63` files, `0` staged, `diffs=[]` against
  `before_hashes_483n1b.json` with record
  `20e6b80f5485b0ccdca89b307a1ff0ddec616a01797ce28082473a9503ef9ce6` and
  frontend handoff
  `743d7d1af8a3794a44bbdbde725e91396172b166d49c2bc6e847e49bb8a45836`).
- Documentation-only phase: zero production/test edits, zero DB connections,
  zero Docker/migration/fixture/server/dependency/frontend/Git operations, zero
  root `.env` or private credential reads, no OpenAPI regeneration, and no API
  freeze declaration.

**Updated frontend handoff (`docs/handoff/frontend-integration-handoff.md`):**
- Pre-edit SHA-256: `743d7d1af8a3794a44bbdbde725e91396172b166d49c2bc6e847e49bb8a45836` (`188,190` bytes)
- Post-edit SHA-256: `632326cd32866637af9b12143c836d2ef5c01be2fe51828580d7b8f07b640044` (`193,389` bytes)
- **N1-01 (§8.2):** Documented concurrent `stock_receipt`/`stock_adjustment`
  prospective balance-overflow recovery (`InventoryBalanceBoundsError` →
  rollback → exact durable lookup → `200 replayed: true`, `409
  IDEMPOTENCY_KEY_REUSED`, or fresh-key `422 VALIDATION_ERROR` with no
  redundant rollback); preserved uncertainty and W11 rules.
- **N1-02 (§§6, 8.3):** Documented exact-zero equivalence (`"0"`, `"0.000"`,
  `"-0"`, `"-0.0"`, `"-0.000"`), canonical `"0.000"` new fingerprints,
  historical `"-0.000"` compatibility when all bound attributes match, unchanged
  original stored snapshots/W11 responses, preserved W18 rounded-payload note,
  and nonzero conflict rules.
- **N1-03 (§§4.2, 4.4):** Documented nullable integer
  `max_booking_duration_minutes` range `1..2147483647` inclusive
  (`MAX_BOOKING_DURATION_MINUTES = 2**31 - 1`), `422 VALIDATION_ERROR` on
  `2147483648`/`0`/negative, preserved null/omit/clear/bookability/lifecycle
  rules, no migration or DB type change, and historical valid replay support.
- **N1-04 (§12.5):** Completed private 5-field credential tuples for both
  `INTEGRATION_POSTGRES_*` (owner) and `INTEGRATION_RUNTIME_POSTGRES_*`
  (runtime), separated `INTEGRATION_CLUSTER_ADMIN_PASSWORD` (Compose only),
  distinguished optional `INTEGRATION_COOKIE_SECURE` default `"false"` from
  required `APP_DB_TARGET` / origins / storage paths, placeholder passwords
  only, no Windows paths in portable macOS commands (explicitly unexecuted on
  macOS).
- **N1-05 (§§2.2, 7, 9, 11):** Replaced all obsolete `app/main.py` middleware
  and exception-handler references with `backend/app/application.py`
  (`44-71`, `101-113`, `115-149`); zero `main.py` references remain.
- **§1 & §14:** Added N.1A/N.1B independent acceptance row (`310/310` offline,
  `15/15` new PG incl. `8` races, `13/13` adjacent PG, `6/6` gates, `28/28`
  empty test app tables, zero P0/P1/P2, three nonblocking P3 notes, persistent
  integration dataset untouched) and exact 8-step remaining release sequence
  (`N.1C` → `N.2` → `N.2A` → controlled commit → matching OpenAPI → joint
  Inventory API freeze → live frontend integration → final reliability & PR).

**Offline validation (`validate_handoff_483n.py`, zero app imports/DB/tests):**
- JSON blocks: `20/20` valid; Markdown tables: `0` invalid; AST endpoint
  reconciliation: `99/99` matched (`missing_from_src=[]`,
  `missing_from_doc=[]`); `1,763` CRLF, `0` LF-only, `trailing_ws_lines=[]`;
  zero `main.py` references, zero obsolete duration lines, zero secrets.

**Next gate (not started):** Phase 4.8.3N.2 portable fixture packaging.

---

### Phase 4.8.3N.2 — Portable Inventory Fixture Packaging

**Date:** `2026-12-29`
**Verdict:** `PORTABLE FIXTURE PACKAGE IMPLEMENTED — READY FOR INDEPENDENT ACCEPTANCE`

**Baseline and exclusions:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @
  `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`42` modified tracked + `21`
  untracked = `63` files, `0` staged, `diffs=[]` against
  `before_hashes_483n2.json`).
- Strict exclusions honored: zero edits to any of the `61` non-documentation
  baseline files, zero live fixture execution, zero real HTTP requests, zero DB
  connections, zero Docker/provisioning operations, zero root `.env`/private
  credential/private journal inspection, zero dependency installs, zero frontend
  edits, zero AI/FAISS/Ollama/Neo4j execution, zero Git mutations, and no API
  freeze declaration.

**New repository-owned portable package (`inventory-fixtures-v1`, 4 files):**
- `infrastructure/fixtures/inventory_fixture_manifest_v1.json` (`71,260` bytes,
  SHA-256 `95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`):
  sanitized portable manifest derived from M.3C.1 manifest SHA-256
  `6e7d8f6c5d2651cd9bd10a563bc630407e891e5790e633f79fd68a8f6f613129`. Only three
  machine-specific/historical items were sanitized (`suggested_path`,
  `starting_db_nonzero_counts`/`starting_empty_application_tables`, and
  `audit_logs_minimum_before_m3c2_auth_events: 72` ->
  `inventory_business_audit_logs_delta: 34`). All categories (`5`), resources
  (`9`), assets (`6`), ordered mutations (`34`), verification plan, expected
  final state, coverage matrix, and environment metadata matched `100%`
  (`equivalence_verified: true`, zero JSON floats, secret scan passed).
- `backend/app/cli/inventory_fixtures.py` (`56,286` bytes, SHA-256
  `73094893cec10ffca624741fa80d7b5ff1837d0e99a4be02d043df45fd84b051`):
  standalone cross-platform HTTP-only CLI (`plan`, `run`, `recover`, `verify`)
  using stdlib + `httpx` only (zero backend app, DB, SQLAlchemy, psycopg, FAISS,
  Ollama, or Neo4j imports). Enforces exact loopback target
  `http://127.0.0.1:8000/api/v1`, `--target integration`, explicit
  `--dataset-id`, `follow_redirects=False`, `trust_env=False`,
  `ms_integration_session`, `int-admin@example.edu` + `/auth/me` permissions,
  interactive `getpass` only, pagination-aware empty-dataset preflight, atomic
  outside-repo journal (`tmp` + `fsync` + `os.replace`, POSIX `0700`/`0600`,
  `msvcrt.locking`/`fcntl.flock`), 5-state machine with op-list binding,
  read-only W10/W11 recovery (no auto-retry, no replacement key), conservative
  non-W10 identifier checks, and read-only final verification (`--verify-student`
  optional).
- `tests/backend/test_inventory_fixture_runner.py` (`40,870` bytes, SHA-256
  `3513ea2b6e847ff61932feaa0f32632eb8784ed080819a994eb009c4ed089dc4`):
  offline mocked-HTTP safety, recovery, locking, binding, and CLI tests.
- `infrastructure/fixtures/README.md` (`6,597` bytes, SHA-256
  `3fc4145ffe7e0c74549fece662cbd4e7f8dfdb68aaa8fa9974cdfd6e1242728f`):
  Windows and source-supported macOS operator instructions (macOS commands are
  **not executed on macOS**), documenting honest HTTP target-attestation and
  Windows NTFS ACL limitations.

**Updated documentation:**
- `docs/handoff/frontend-integration-handoff.md`
  - Pre-edit SHA-256: `632326cd32866637af9b12143c836d2ef5c01be2fe51828580d7b8f07b640044` (`193,389` bytes)
  - Post-edit SHA-256: `3d170d40943df98e4206c734445db8ad63b7bc7aaa5dd0df8dd9f4f0bb25e45c` (`194,844` bytes)
  - Targeted updates in `§1` (working-tree count), `§12.7` (replaced
    outside-repo packaging gap with actual 4 repo-owned files and manifest
    SHA-256), and `§14` (item 10 and release sequence steps 1–3). Validation:
    `20/20` JSON blocks valid, `0` bad tables, `99/99` AST endpoints matched,
    `1,766` CRLF, `0` LF-only, `trailing_ws_lines=[]`.
- `docs/handoff/phase-4-inventory-source-verification.md`: append-only entry
  preserving exact pre-edit prefix SHA-256
  `308328ae8eef9ed951d439c819dab83c3644c1f94b2a8d6c5f0ed89ecb17666b`.

**Guarded offline verification (zero `.env`, DB, real HTTP, FAISS, Ollama, Neo4j):**
- `guarded_pytest_m3a1.py tests/backend/test_inventory_fixture_runner.py -v --tb=short`:
  **`24 passed in 2.16s`**, `0` failed, `0` warnings, exit `0`.
- `ruff check` on both new Python files: **`All checks passed!`**, exit `0`.
- `ruff format --check` on both new Python files: **`2 files already formatted`**, exit `0`.
- In-memory AST parse: **`AST_OK: 2`**.
- Manifest strict JSON parse (`parse_float` rejected): **`inventory-fixtures-v1 5 9 6 34`**.
- Offline CLI `plan` smoke test (`uv --directory backend run --no-sync --no-env-file python -B -m app.cli.inventory_fixtures plan --target integration --dataset-id makerspace-v2-local-integration`):
  exit `0`, `status="VALID"`, `journal_exists=false`.
- CLI `--help` checked across root and all 4 subcommands (`plan`, `run`,
  `recover`, `verify`); README flags match `argparse` verbatim.

**Next gate (not started):** Phase 4.8.3N.2A independent acceptance (source &
security review, offline fault injection, manifest equivalence check, optional
authorized read-only verification against existing populated dataset, and
separately authorized fresh isolated target for live execution of all `34`
original mutations).


### Phase 4.8.3N.2A.1A — Bounded portable fixture runner corrections

The original N.2A.1 verified baseline matched all 67 files before editing
(`42` modified tracked, `25` untracked, `0` staged), on
`feature/phase-4-inventory-backend` at
`093de0c1818da8c9198bce31e5f6e19b111a8f35`. The approved fixture manifest
remains byte-for-byte unchanged: 71,260 bytes, SHA-256
`95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`.
All 34 authorized operations, 20 logical aliases, 18 W10 operations, fixture
identities, keys, decimal strings, and expected business outcomes remain intact.

**Provenance clarification for the N.2 record above.** The earlier three-item
summary described the removal of local execution metadata but did not list every
metadata transformation. The M.3C.1-to-portable comparison also found the version
update and added original-manifest digest, renamed origin documentation hashes,
replacement of original auth/bootstrap baselines with fixture-only totals,
rewritten journal purpose/location/path/field inventory, and updated deferred
limitation notes. The structural comparison showed no change to category,
resource or asset definitions, ordered mutations, environment details,
verification plan, coverage matrix, or the expected business state.

**Pre-fix evidence.** The independent tracked-baseline probes reproduced
unapproved manifest acceptance, duplicate JSON keys, malformed actor UUID and
pagination acceptance, inconsistent journal aliases and state, false-positive
non-W10 recovery, wrong nested W11 evidence, two journals passing independent
locks and empty preflights, a completed journal claiming success against a
simulated reset, and verification returning success with wrong movement
evidence and no W11 handles. The filesystem concerns were source-derived.
No production HTTP, database, or private journal was used to reproduce them.

| Finding | Correction and offline acceptance |
| --- | --- |
| N2A1-01 | The executable manifest digest is a code constant. Strict JSON rejects duplicate keys. The approved route table and final HTTP client guards constrain method, path, query, Host, and Origin. Altered manifest, route and header tests verify refusal before auth or unauthorized sends. |
| N2A1-02 | Journal v2 rejects incompatible versions and validates exact scope, ordered operation identities, typed evidence, legal sequential prefix, canonical request handles and reconstructed alias provenance. Corrupt-alias, target, key, evidence, and state tests refuse before use. |
| N2A1-03 | One manifest-derived validator handles original HTTP responses and committed W11 responses, checking entity identities, relationships, decimal quantities, movement snapshots, revisions and lifecycle. It publishes aliases only after validation. The five W10 operations were tested with wrong nested identity, quantity, and missing movement evidence, and a malformed initial success was tested separately. |
| N2A1-04 | Interrupted non-W10 calls remain unresolved for manual reconciliation without attributing current slug, SKU, or inactive state to the old request. Simulated interrupted creates and deactivations refuse recovery and block further business sends. |
| N2A1-05 | One canonical per-OS-account dataset lock covers the authenticated command regardless of journal filename. Different-file contention and release after an exception were tested. External API writers and operators on other hosts/accounts are outside the lock. |
| N2A1-06 | Resume projects approved current state from the committed prefix, then verifies entities, movements, audit evidence and original W11 snapshots before further dispatch. Completed runs reverify before returning. Valid resume and same-actor reset, missing entity, changed balance, and missing W11 tests cover the boundary. |
| N2A1-07 | Verify checks exact fixture state, relationships, movements, actor/entity audit provenance and payloads, stock classification and replenishment membership, optional student identities, and all 18 original W11 results for full verification. Without a journal it reports partial verification. Compensating or missing audit evidence and corrupted entity, movement, report and W11 results are refused. |
| N2A1-08 | Auth confirms the pinned cookie and email, active user, permissions, CSRF and canonical UUID. Pagination rejects booleans, invalid offsets/limits, inconsistent totals, incomplete pages and duplicate record IDs. Mocked denial and no-echo warning behavior were verified. |
| N2A1-09 | The dedicated private directory is validated without chmod of an arbitrary parent. Journal writes use unique exclusive temporaries, file fsync, atomic replacement, and directory fsync where supported. Mocked write fault tests cover creation, flush, replacement and directory-sync failures. The native hardlink case was skipped because this test filesystem did not support hardlinks; link-count and unsafe type refusal were also exercised through deterministic stand-ins. Windows user-only ACL setup is an operator prerequisite. |

**Guarded validation.** Ruff lint and formatting checks passed after
formatting. In-memory AST compilation passed for both Python files. The
manifest passed strict JSON parsing, exact digest and size, and entity/operation
count checks. `git --no-optional-locks -c core.safecrlf=false diff --check`
passed. The guarded pytest invocation used the existing locked environment
with `uv run --no-env-file --no-sync --offline --project backend python -B -`
and a stdin wrapper calling
`pytest -c backend/pyproject.toml -p no:cacheprovider -q --tb=short tests/backend/test_inventory_fixture_runner.py`.
The wrapper disabled plugin autoload and blocked real socket/HTTP transports,
dotenv, database, backend app initialization and native AI imports. Result:
**97 collected, 96 passed, 1 skipped, 0 failed, 0 deselected, no warnings,
35.73 s, exit 0**. All original 24 cases passed with updated mock wire shapes
and strengthened assertions where the corrected contracts required it. The
34 business operations, 18 W11 outcomes and 34 audit events checked by a full
mock run are nested scenarios, not additional pytest cases. The guarded CLI
plan smoke returned VALID with 34 operations and no journal; root help and all
four subcommand help invocations exited 0.

The README and frontend handoff now place auth seeding before guarded serve,
document journal v2, current-state reconciliation, full versus partial
verification, local lock scope, conservative recovery, Windows ACLs and
power-loss limitations, and the limits of physical database attestation.
Recovery and verification are business-state read-only; authentication can
still write auth state. Fresh acceptance requires separate authorization and
the pinned loopback bindings (`5434` PostgreSQL, `8000` HTTP). Port `5435`
does not satisfy the guards. The disposable host/VM and separately authorized
same-host exclusive-port options preserve the original persistent integration
cluster. No infrastructure was started or provisioned. POSIX/macOS runtime
behavior, live API wire compatibility, and independent offline reacceptance
remain pending.


---

### Phase 4.8.3N.2A.1B — Independent Offline Reacceptance of Corrected Portable Fixture Runner

**Date:** `2026-12-29`
**Verdict:** `CORRECTED PORTABLE FIXTURE RUNNER INDEPENDENT OFFLINE ACCEPTANCE PASSED`

All nine original N.2A.1 findings (**`N2A1-01` through `N2A1-09`**) were independently verified **`CLOSED`**. Zero **P0**, **P1**, or **P2** defects were found. Four nonblocking **P3** observations (`P3-1`–`P3-4`) were retained.

**Baseline and artifact hashes (no edits made):**
- Branch / HEAD: `feature/phase-4-inventory-backend` @ `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`42` modified tracked, `25` untracked, `0` staged, `67` total).
- Pre-review verification against `independent-483n2a1a-baseline.json` (with 5 authorized corrected hashes substituted): `62/62` unchanged files matched; `5/5` authorized corrected files matched (`diffs: []`).
- Source verification prefix before `### Phase 4.8.3N.2A.1A` matched `1ea01fe6c75e4a1854c37c5cb997936585706057d26b4210636fc57632859aae`.
- Accepted artifact SHA-256 hashes (unchanged through N.2A.2C and N.2A.3):
  - `infrastructure/fixtures/inventory_fixture_manifest_v1.json` (`71,260` bytes): `95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`
  - `backend/app/cli/inventory_fixtures.py` (`77,531` bytes): `5c347d14b22a6a624aa411c2d777b0d1b68a407f3f7295e59d9b789abe579744`
  - `tests/backend/test_inventory_fixture_runner.py` (`67,518` bytes): `a7cc2c4bfae4f110210765a948d11dc9a33a5be8975de797257cb0de524198e6`
  - `infrastructure/fixtures/README.md` (`7,230` bytes): `3d75c136fe03a09accd81157e2f08ba5cac995843f3613fbfbf6c7a23171d880`
- Runner dependency isolation (AST-verified): stdlib + `httpx` only (`__future__`, `argparse`, `collections.abc`, `contextlib`, `datetime`, `decimal`, `errno`, `fcntl`, `getpass`, `hashlib`, `httpx`, `json`, `msvcrt`, `os`, `pathlib`, `re`, `stat`, `sys`, `tempfile`, `typing`, `uuid`, `warnings`). Zero backend app, DB, SQLAlchemy, psycopg, FAISS, Ollama, or Neo4j imports.

**Nine-finding independent closure summary:**
- `N2A1-01` (`CLOSED`): Hard-coded `APPROVED_MANIFEST_SHA256`, strict JSON rejecting duplicate keys / non-finite constants, exact pinned `127.0.0.1:8000` / Origin `127.0.0.1:3000`, `_FixtureClient` + `_validate_request`, `follow_redirects=False`, `trust_env=False`; 15 hostile/malformed request probes + proxy env tests produced `sent=0`.
- `N2A1-02` (`CLOSED`): `journal_version == "inventory-fixture-journal-v2"` enforced (`v1` refused and preserved intact), sequential alias provenance reconstruction; 24 independent corrupt-journal probes + 7 repo tests refused before business dispatch.
- `N2A1-03` (`CLOSED`): Shared manifest-derived validator for original HTTP responses and committed W11 snapshots (including zero-diff `physical_count` op 27 and `target_type="resource_asset"` on `asset_retire` op 34); mismatch probes rejected cleanly, including `wrong_movement_kind` on `op 22` (`idx=21`).
- `N2A1-04` (`CLOSED`): Interrupted non-W10 operations transition immediately to `unresolved` / `halted_unresolved` with zero state lookups, zero alias publication, and no unsafe override or replacement key.
- `N2A1-05` (`CLOSED`): Canonical `approved-dataset.lock` independent of journal filename. Real two-subprocess Windows `msvcrt.locking` check passed (`rc=42` on different filename, survived atomic replace, `rc=0` after release). POSIX `fcntl.flock` path source-reviewed only (not executed on macOS/POSIX).
- `N2A1-06` (`CLOSED`): Empty preflight (`prefix == 0`), `_verify_inventory_prefix` (`0 < prefix < 34`), completed reverify (`prefix == 34`), W11 recovery allowed after state advanced while subsequent `run` halted on untracked drift. Cosmetic op-34 metadata note retained as `P3-1`.
- `N2A1-07` (`CLOSED`): Identity/relationship/movement/audit/report/W11/student verification (`partial_no_journal` clearly labeled without a journal); rejected compensating extra audit events, missing audits, wrong actors, wrong relationships, and missing/corrupt W11 handles. Defense-in-depth / summary notes retained as `P3-2` and `P3-3`.
- `N2A1-08` (`CLOSED`): Verified `httpx 0.29.0` cookie domain (`"127.0.0.1"`, `"/"`), active email/UUID/permission/CSRF checks, `GetPassWarning` escalation, and strict pagination rejection.
- `N2A1-09` (`CLOSED`): Dedicated private `fixture-journals` path (no arbitrary parent `chmod`), `mkstemp` + `fsync` + `_check_file` + `os.replace` + POSIX `_sync_directory`; simulated `st_nlink=2`, `S_IFIFO`, and `FILE_ATTRIBUTE_REPARSE_POINT` probes rejected; Windows Python 3.12 `st_file_attributes` confirmed (`FSTAT_ATTRS: True`, `LSTAT_ATTRS: True`). Durability edge note retained as `P3-4`.

**Offline verification results (zero `.env`, real HTTP, DB, backend app init, FAISS, Ollama, or Neo4j):**
- Guarded pytest (`guarded_pytest_m3a1.py tests/backend/test_inventory_fixture_runner.py -v --tb=short -rs`): **`97` collected, `96` passed, `1` skipped, `0` failed, `0` warnings, `33.62 s`**, exit `0`. Skip: `tests/backend/test_inventory_fixture_runner.py:1696: Hardlinks are unavailable on this filesystem` (`os.link` raised `[WinError 5] Access is denied` in Windows sandbox; platform limitation, not defect).
- Independent outside-repo probes (`independent_probes_n2a1b.py`): **initial `86/88` passed** (2 failures: probe typo targeting `idx=16` which was already `stock_receipt`, corrected and re-tested on `idx=21` -> `PASS wrong_movement_kind idx=21`; and genuine nonblocking journal metadata observation `n2a1_06_op34_recovered_rerun_journal_status` -> `P3-1`). **Final effective result: `87/88` passed with `1` genuine nonblocking P3 journal metadata observation retained** (not `88/88`).
- Static schema compatibility: **`34/34`** actual manifest request payloads validated against real `extra="forbid"` Pydantic schemas; **`10/10`** response model field sets matched (`diff=set()` across `CategoryResponse`, `InventoryResourceResponse`, `InventoryAssetResponse`, `InventoryMovementResponse`, `StockOperationResponse`, `PhysicalCountResponse`, `AssetOperationResponse`, `OperationOutcomeResponse`, `InventorySummary`, `AuditLogResponse`).
- Static checks: `ruff check` (`All checks passed!`), `ruff format --check` (`2 files already formatted`), in-memory AST (`AST_OK=2`), strict manifest JSON parse (`MANIFEST_OK 71260 95d1ae46... inventory-fixtures-v1 5 9 6 34`), offline CLI `plan` (`status="VALID"`, `journal_exists=false`), CLI `--help` (root + all 4 subcommands matching `README.md`), `git --no-optional-locks -c core.safecrlf=false diff --check` (exit `0`).
- Dual final integrity checks (`11:19:43.431014Z`, `11:19:50.448839Z`): `67/67` unchanged vs `before_hashes_483n2a1b.json`, `diffs: []`.

**Evidence-layer distinction:** Offline mocked-HTTP / fault-injection acceptance (N.2A.1B), source-derived Pydantic/schema compatibility checks, and actual live execution against a running backend and PostgreSQL (N.2A.2C below) are distinct verification layers and are not conflated.

---

### Phase 4.8.3N.2A.2A — Same-Host Temporary Acceptance Preflight and Isolation Proof

**Date:** `2026-12-29`
**Verdict:** `SAME-HOST TEMPORARY ACCEPTANCE PREFLIGHT PASSED — READY FOR SEPARATE PROVISIONING AUTHORIZATION`

Read-only preflight confirmed same-host exclusive port reuse was feasible with **zero changes to integration guards**:
- **Baseline:** `feature/phase-4-inventory-backend` @ `093de0c1818da8c9198bce31e5f6e19b111a8f35`, `67/67` unchanged vs `before_hashes_483n2a1b.json`, manifest `71,260` bytes / `95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`.
- **Host capacity & ports:** `15.649 GiB` total RAM (`2.697 GiB` available, above preferred `2.0 GiB`), `C:` `131.31 GiB` free, `D:` `62.69 GiB` free, Docker Engine `29.6.1`, cached `postgres:15-alpine` (`sha256:df7bca0066e6f60cc3dd32faa70caddec20e2c22b58932f79498e5704b23854a`, `392 MB`), `127.0.0.1:5433` and `127.0.0.1:5434` owned by `com.docker.backend` (`PID 23504`), ports `5432`, `8000`, `3000`, `3001` idle.
- **Guard constraints confirmed:** Port `5435` unsupported (`backend/app/core/integration.py` hard-pins `127.0.0.1:5434`, `makerspace_v2_integration`, `makerspace_v2_integration_user`, `makerspace_v2_integration_runtime`, and `127.0.0.1:8000`). `integration_home()` resolves `Path.home().resolve() / ".makerspace-v2-integration"` without an env/CLI override.
- **Process-scoped temporary home isolation proof (`prove_temp_home_n2a2a.py` against disposable probe dir, deleted afterward):** Full override set `USERPROFILE` + `HOME` + `HOMEDRIVE` + `HOMEPATH` succeeded (`rc=0`, all 7 paths under scratch, `overlaps_orig_int=false`, subprocess inheritance `parent_home == grandchild_home == scratch`, offline `uv run --no-sync --no-env-file` reused `backend\.venv\Scripts\python.exe`, CLI `plan` returned `VALID`). `HOME`-only failed (`rc=1`, ignored by Windows `Path.home()`). **Explicit boundary:** process-scoped home override is **not** a separate Windows security principal.
- **Draft temporary Compose file (outside repo, zero resources created):** `docker-compose.integration-temp-n2a2b.yml` (project `makerspace-v2-integration-temp`, container `makerspace-v2-integration-temp-db`, volume `makerspace_v2_integration_temp_postgres_data`, `127.0.0.1:5434:5432`, `scram-sha-256`, required `${INTEGRATION_TEMP_CLUSTER_ADMIN_PASSWORD:?...}`); `docker compose config --quiet` exited `0`.
- **Protected resources inventoried without secret reads or DB connections:** `makerspace-v2-integration-db` (`122a0192e8e5dabb4d8a0fa833c47883d7d1bdb4b9e7af8f02e5561ce295d119`), `makerspace-v2-db` (`825dfeae71dedfcef4ed69debdb97e6908dec31f542e8318ab825ca764697c73`, `5433`), volumes `makerspace_v2_integration_postgres_data`, `makerspace_v2_postgres_data`, `makerspace_postgres_data`, `erp_pgdata`, and `47629905c849e9244788a7bd69b937929de50bd3c8685850cef302dfb73cd1bd`. Zero Docker state changes occurred in N.2A.2A.

---

### Phase 4.8.3N.2A.2B — Controlled Temporary Integration Provisioning

**Date:** `2026-12-29`
**Verdict:** `PROVISIONING ACCEPTED — TEMPORARY SERVICES STOPPED AND ORIGINAL ENVIRONMENT RESTORED`

- **Baseline & host RAM:** `67/67` unchanged vs `before_hashes_483n2a1b.json`; free host RAM remained `2.525–2.670 GiB` (pre-stop `2.670 GiB`, after temp PG startup `2.527 GiB` / container `31.97 MiB`, after migration/ACLs `2.533 GiB`, during guarded `serve` `2.541 GiB`); `C:` `131.23 GiB` free, `D:` `62.69 GiB` free.
- **Temporary OS home & Windows ACLs:** `C:\Users\sivxr\.makerspace-v2-integration-temp-n2a2b` (non-reparse, outside repo and original integration home; created and ACL-locked before secrets were written). Inheritance stripped and `CodexSandboxUsers` removed via `icacls`: `SIVARAM\sivxr:(OI)(CI)(F)` on root and subdirs (`documents`, `index`, `private`, `private\fixture-journals`); `SIVARAM\sivxr:(F)` on `compose.env`, `backend.env`, `actors.env`. Eight distinct new `secrets.token_urlsafe(32)` passwords verified disjoint from original env files in memory without disclosure. Process-scoped home isolation is **not** a separate Windows security principal.
- **Separate temporary Docker & physical PostgreSQL 15.18 cluster:**
  - Outage window (provisioning): `2026-12-29T12:40:48.689530+00:00` → `~12:43:43Z` (`~3 min`, `docker stop makerspace-v2-integration-db`, never `compose down`).
  - Compose project: `makerspace-v2-integration-temp`
  - Container: `makerspace-v2-integration-temp-db` (ID `e8d8190627b95495e06410b11a2f8c5343037a7a16be3007fa0d0474ad08dfa6`)
  - Volume / network / binding: `makerspace_v2_integration_temp_postgres_data` / `makerspace-v2-integration-temp_default` / `127.0.0.1:5434->5432/tcp` (`postgres:15-alpine`, PG `15.18` / `150018`, SCRAM auth)
  - Cluster `system_identifier`: **`7724705066217054248`** (verified container-local and host `127.0.0.1:5434`, distinct from original `7724608462370189352`).
- **Roles, private extension, migration, and ACL acceptance:**
  - Created `makerspace_v2_integration_user`, `makerspace_v2_integration_runtime` (`LOGIN`, unprivileged), DB `makerspace_v2_integration`, private schema `integration_extensions` + `btree_gist` (`btree_gist|integration_extensions|makerspace_v2_integration_cluster_admin|t|f|f|f|f`), owner DB `search_path = public, integration_extensions`.
  - Alembic `upgrade d5e2a8c1f409` (`-x target=integration`, owner creds only, cluster-admin pw absent, zero `.env`): exit `0`, revision `["d5e2a8c1f409"]`.
  - Applied unmodified `infrastructure/sql/002_integration_runtime_role_template.sql` (`ON_ERROR_STOP=1`): **`29/29` tables owner-owned and `EXACT_MATCH` ACL matrix** (`5` append-only `SELECT, INSERT`, `22` operational `SELECT, INSERT, UPDATE`, `user_roles` `SELECT, INSERT, UPDATE, DELETE`, `alembic_version` ungranted / `runtime_alembic_select=false`), `public_col_grantopts_routines=[0,0,0,0]`, `db_privs=[true,false,false,false,false,false]`, `runtime_flags=[true,false,false,false,false,false,true]`, memberships `[]`, owned objects `0`.
  - **Pre-seed empty gate:** **`28/28` application tables empty** (`0` rows; `alembic_version=1` row).
- **Synthetic auth seed, guarded startup, read-only HTTP, and `plan`:**
  - ConPTY `app.cli.integration seed-auth --target integration` (runtime creds only): `rc=0`, `"Five synthetic integration actors created."`, zero secrets echoed (`users=5`, `roles=4`, `permissions=27`, `role_permissions=30`, `user_roles=4`, `audit_logs=1` [`bootstrap.initial_admin_provisioned`], `22/28` tables empty).
  - Guarded `serve --target integration --port 8000` (`PID 29284`, 1 worker, no reload): `/api/v1/health` `200`, `/api/v1/health/db` `200`, `pg_stat_activity` showed `["makerspace_v2_integration_runtime"]` only, temp `operator.lock` held.
  - Read-only HTTP checks: `int-admin` (`27` perms, empty Inventory lists, `0` Inventory audits, W11 `unknown` with `Cache-Control: no-store`, logout `200` -> `/auth/me` `401`); `int-student` (`["inventory.browse"]`, empty catalog, `/inventory/resources` `403`, logout `200` -> `/auth/me` `401`). Post-HTTP: all business tables `0` rows; auth bookkeeping `user_sessions=2`, `audit_logs=5`.
  - Portable CLI `plan` under isolated temp home: `status="VALID"`, `ordered_mutations=34`, `manifest_sha256="95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645"`, `journal_exists=false`, `temp_journals_dir_empty=true`.
- **Restoration before N.2A.2C:** Stopped temp backend (`port 8000` free) and temp container (`Exited (0)`, preserved); restarted original `makerspace-v2-integration-db` (`122a0192e8e5...`, `7724608462370189352`, `d5e2a8c1f409`, exact counts matched, backend stopped). Zero Inventory fixture mutations executed in N.2A.2B.

---

### Phase 4.8.3N.2A.2C — Controlled Live Portable Fixture Runner Acceptance and Restoration

**Date:** `2026-12-29`
**Verdict:** `PORTABLE FIXTURE RUNNER LIVE ACCEPTANCE PASSED — ORIGINAL ENVIRONMENT RESTORED`

**Baseline, packaged CLI, and manifest:**
- Branch / HEAD: `feature/phase-4-inventory-backend` @ `093de0c1818da8c9198bce31e5f6e19b111a8f35` (`42` modified tracked, `25` untracked, `0` staged, `67` total; `67/67` unchanged vs `before_hashes_483n2a1b.json` before and in dual post-checks at `12:52:38.633Z` and `12:52:46.486Z`).
- Actual repository-packaged CLI: `backend/app/cli/inventory_fixtures.py` (SHA-256 `5c347d14b22a6a624aa411c2d777b0d1b68a407f3f7295e59d9b789abe579744`).
- Pinned manifest: `infrastructure/fixtures/inventory_fixture_manifest_v1.json` (`71,260` bytes, SHA-256 `95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`).
- Host capacity pre-outage: `2.475 GiB` free RAM (`15.649 GiB` total), `C:` `131.21 GiB` free, `D:` `62.69 GiB` free.

**Pre-execution temp gates (`makerspace-v2-integration-temp-db`, `7724705066217054248`):**
- Existing temp container resumed via `docker start` (no recreate, no new volume); isolated temp home `C:\Users\sivxr\.makerspace-v2-integration-temp-n2a2b`.
- Revision `["d5e2a8c1f409"]`, `29` tables, exact ACL matrix, `runtime_identity_ok=true`, `other_active_connections=[]`, `users=5`, `roles=4`, `permissions=27`, `role_permissions=30`, `user_roles=4`, `user_sessions=2`, `audit_logs=5`, `inventory_audit_count=0`, all Inventory & unrelated business tables empty.
- Guarded `serve --target integration --port 8000`: `/health` `200`, `/health/db` `200`, temp `operator.lock` held, `pg_stat_activity` showed `makerspace_v2_integration_runtime` only.

**Live portable CLI execution sequence:**
- **`plan`:** Exit `0`, `status="VALID"`, `ordered_mutations=34`, `journal_exists=false`.
- **First live `run` (ConPTY `getpass`, zero secrets exposed):** `{"command": "run", "executed": 34, "skipped": 0, "status": "completed"}`; `n2a2c_srv_stdout.log` (`94` lines): **`34`** `POST /api/v1/inventory/...`, **`18`** `GET .../outcome` W11 checks, clean logout `200`. Journal v2 recorded `34` `committed_verified` operations and `20` logical aliases.
- **Repeat live `run`:** `{"command": "run", "executed": 0, "skipped": 34, "status": "completed"}`; `n2a2c_part2_srv_stdout.log` (`43` lines): **`0`** `POST /api/v1/inventory/...` access lines, **`18`** `GET .../outcome` `200` checks; all `6` business-state digests unchanged.
- **Full `verify --verify-student`:** Exit `0`, `http_verified=true`, `verification_scope="full_journal_backed"`, `categories=5`, `resources=9`, `assets=6`, `movements=17`, `dashboard_total_on_hand="21.000"`, `replenishment_total=4`, `inventory_business_audit_events=34`, `w11_committed_checked=18`, `student_catalog_checked=true`; `n2a2c_part3_srv_stdout.log` (`67` lines): **`0`** Inventory `POST` lines, **`18`** W11 `GET` lines.

**Live DB, relationship, movement, durable outcome, and ACL verification (temp cluster `7724705066217054248`):**
- Exact business counts: `categories=5`, `resources=9`, `resource_assets=6`, `inventory_movements=17`, `idempotency_records=18`, `inventory_audits=34`, `zero_table_count=16` (all unrelated workflow/AI/document/notification tables empty).
- Exact resource balances, revisions, thresholds, and active flags (all `reserved_qty`, `allocated_qty`, `unavailable_qty` = `"0.000"`):
  - `INT-CON-PLA-001`: `10.125`, rev `3`, threshold `3.000`, `active=true`
  - `INT-CON-SLD-002`: `3.500`, rev `1`, threshold `5.000`, `active=true`
  - `INT-CON-GLV-003`: `0.000`, rev `2`, threshold `2.000`, `active=true`
  - `INT-CON-TAPE-004`: `2.375`, rev `1`, threshold `0.000`, `active=true`
  - `INT-CON-RSN-005`: `3.000`, rev `3`, threshold `2.000`, `active=false`
  - `INT-TOOL-HEX-001`: `0.000`, rev `0`, threshold `1.000`, `active=true`
  - `INT-TOOL-CAL-002`: `2.000`, rev `2`, threshold `1.000`, `active=true`
  - `INT-EQP-CNC-001`: `2.000`, rev `2`, threshold `1.000`, `active=true`
  - `INT-EQP-LSR-002`: `1.000`, rev `3`, threshold `1.000`, `active=true`
- Verified `5` category hierarchies, `6` asset parents/tags/serials/conditions/statuses/bookability/durations/notes, `17` movements (unique IDs, actor, reason, qty, before/after deltas, `key len <= 100`), **`18` durable outcomes (`all_expires_at_null=true`, `all_snapshots_equal_journal=true`)**, and **`34` Inventory audit events** (exact actor/entity/action/reasons).
- Final temp ACL check: `tables=29`, `matrix="EXACT_MATCH"`, `runtime_flags=[true,false,false,false,false,false,true]`, `pub_col_grant_rout=[0,0,0,0]`, `digests_match_run1=true`, `other_active_connections=[]`.
- Local dataset lock: `dataset_lock_released=true`.
- **Distinctness caveat:** Offline fault-injection / interrupted-recovery evidence (N.2A.1B) and live successful-run / repeat-run / verify evidence (N.2A.2C) are distinct; **not all possible runner recovery scenarios were exercised live**.

**Temporary journal metadata (full private journal intentionally NOT copied into repository):**
- Location: `C:\Users\sivxr\.makerspace-v2-integration-temp-n2a2b\.makerspace-v2-integration\private\fixture-journals\inventory_fixture_journal.json`
- Version / status: `inventory-fixture-journal-v2` / `completed`
- Size / SHA-256: **`82,842` bytes** / **`5683987e028119605b7812f627de6fbd3f69033e6b5a33dd988f1b0a0bf38644`**
- Contents summary: `34` `committed_verified` operations, `20` aliases.

**Authentication bookkeeping progression (distinct from Inventory business mutations):**
| Checkpoint | `user_sessions` | `audit_logs` Total | `inventory_audits` | Auth / Bootstrap Breakdown |
| --- | ---: | ---: | ---: | --- |
| Before execution (end of N.2A.2B) | `2` | `5` | `0` | `bootstrap=1`, `login=2`, `logout=2` |
| After first `run` (`task10`) | `3` | `41` | `34` | `bootstrap=1`, `login=3`, `logout=3` |
| Final temp (`task14`) | `7` | `49` | `34` | `bootstrap=1`, `login=7`, `logout=7` |

*(The `+4` session/login/logout delta corresponds to repeat `run` admin, `verify` admin + student, and the independent P3-2 student check.)*

**Explicit student-safe live assertion (`P3-2` check — `PASSED`, zero runner edits):**
- Authenticated separately as temporary `int-student@example.edu`:
  - `categories_checked=4`, exact keys: `["description", "id", "name", "parent_id", "slug"]`.
  - `resources_list_and_detail_checked=8`, exact keys: `["available_qty", "category_id", "description", "id", "in_stock", "name", "requires_approval", "resource_type", "unit_of_measure", "usage_mode"]`.
  - Zero leaked `sku`, `location`, `notes`, `inventory_revision`, `low_stock_threshold`, timestamps, stock breakdowns, or administrative lifecycle fields.
  - Inactive resource detail returned `404`; admin Inventory endpoints returned `403`; logout returned `200`.
- Disposition: independent live assertion **passed**; the runner's optional defense-in-depth student allowlist enhancement remains **deferred** (no runner code change was made).

**Original and temporary cluster identities and exact SHA-256 business-state digests:**
- **Original:** `makerspace-v2-integration-db`, ID `122a0192e8e5dabb4d8a0fa833c47883d7d1bdb4b9e7af8f02e5561ce295d119`, volume `makerspace_v2_integration_postgres_data`, network `makerspace-v2-integration_default`, image `postgres:15-alpine` (`sha256:df7bca0066e6f60cc3dd32faa70caddec20e2c22b58932f79498e5704b23854a`), port `127.0.0.1:5434->5432/tcp`, `system_identifier=7724608462370189352`, revision `["d5e2a8c1f409"]`.
- **Temporary:** `makerspace-v2-integration-temp-db`, ID `e8d8190627b95495e06410b11a2f8c5343037a7a16be3007fa0d0474ad08dfa6`, volume `makerspace_v2_integration_temp_postgres_data`, network `makerspace-v2-integration-temp_default`, `system_identifier=7724705066217054248`, revision `["d5e2a8c1f409"]`.
- **Business-state SHA-256 digests (`orig_pre_n2a2c.json` vs restored original, and temp run 1 / final):**
  - `categories` (`5`): original `9228b9910566acec14b419439cc3ec4c755d4f4da99bd39f825d9393886e7075`; temp `753ad42385995f90762aab3c1da22f9f7db73f53b47891dbb2e6f6ca20c9b7af`
  - `resources` (`9`): original `fe2c7bb124221d810ab6f4326f6c26b01d3b740f851724a2b87da8a5b1f10ba4`; temp `1f1a721b18ae8c86c02e7af1d31a8cef89ab713a94d72cdef6e77caddce015c1`
  - `resource_assets` (`6`): original `fb9e2823ff4febde9d4162f2eaa44e691f1e71aa2d74be2b0f55c47e83fe2c2b`; temp `024875c419ced5423d3a8be494c76ba9bbd744172ad731cf5cadf93dc7615f11`
  - `inventory_movements` (`17`): original `7ffc339cfa3f9ae4deeb91e304b43cf42354bb5d1f57b46c5f31f1ac56784a99`; temp `ca39039783e2d42729dbe8ce1b4c368a0d27535a5c7234583edc91e017f714fa`
  - `idempotency_records` (`18`): original `499c61d89a0df88b3dcb69c9c364e8b7c9d30e1ecdf6e735c67df6633603a146`; temp `03e1de4031bbd9b45d3cc05d6302960a9273bec86d6c4383f4c9fab5461b9a40`
  - `inventory_audits` (`34`): original `7dfdb5e53f10612d13b836255ad0ebe17cf89ba98cc0fe68aea68a72e4269930`; temp `a3d5537dffef7de164a9154c1a073a6a8a03c521afbe452585290f18ed59a02a`
- Final restoration verification (`n2a2c_task14_report.json`): `original_meta_exact_match=true`, `original_system_identifier="7724608462370189352"`, `original_revision=["d5e2a8c1f409"]`, `original_counts_exact_match=true`, `original_digests_exact_match=true`, `original_runtime_identity_ok=true`, `port_8000_free=true`.

**Outage windows and outside-repository scratch orchestration issues (N.2A.2C was NOT one uninterrupted run):**
- Four brief N.2A.2C switchovers (in addition to the earlier ~3 min N.2A.2B provisioning outage):
  1. `part1` (`run_n2a2c.py`, `~22 s`): completed all `34/34` live mutations, then raised a digest comparison mismatch in `finally` due to comparing `tuple` vs `list`; actual original digests verified exact match via `inspect_after_run1.py`. (An initial pre-outage launch failed before stopping the original container on PowerShell `>` UTF-16LE BOM in `orig_pre_n2a2c.json`.)
  2. `part2` (`run_n2a2c_part2.py`, `2026-12-29T12:50:49.649947+00:00` → `12:51:03.554426+00:00`, `13.9 s`): completed `task10` DB check and repeat CLI `run` (`0` Inventory `POST`s, `18` W11 `GET`s), then failed parsing ConPTY output because `run_conpty` printed child stdout directly instead of returning it in `raw2`.
  3. `part3` (`run_n2a2c_part3.py`, `2026-12-29T12:51:45.834351+00:00` → `12:51:59.571425+00:00`, `13.7 s`): captured `verify --verify-student` cleanly via file redirection and passed `task13` P3-2 student allowlist, then failed inline `lk_test` due to Python compound `with` syntax after `;`.
  4. `task14` (`task14_final_temp_check.py`, `2026-12-29T12:52:21.093560+00:00` → `12:52:27.282108+00:00`, `6.2 s`): completed multi-line lock check (`dataset_lock_released=true`), final temp DB/ACL check, and final restoration verification.
- All four issues were strictly in outside-repository scratch orchestration scripts. **Zero business mutations were repeated and zero repository files were modified during live acceptance.**

**Last-verified environment state (historical observations from end of N.2A.2C — no Docker commands executed in N.2A.3):**
- Original backend: **stopped** (port `8000` free).
- Temporary backend: **stopped**.
- Temporary PostgreSQL (`makerspace-v2-integration-temp-db`, `e8d8190627b9`): **stopped (`Exited (0)`) and preserved** pending separately authorized cleanup.
- Original PostgreSQL (`makerspace-v2-integration-db`, `122a0192e8e5`): **running** on `127.0.0.1:5434`.
- Main V2 (`makerspace-v2-db`, `825dfeae71de`, `5433`, `makerspace_v2_postgres_data`) and unrelated volumes (`makerspace_postgres_data`, `erp_pgdata`, `47629905c849...`): **untouched**.

**Retained P3 observations and remaining limitations (zero new P0/P1/P2/P3 defects in N.2A.2C):**
- `P3-1` (`inventory_fixtures.py:1239-1241`): final-operation (`op 34`) recovery followed by `run` returns `status="completed"` while persisted journal retains `status="in_progress"` without `completed_at_utc`. **Deferred.**
- `P3-2` (`inventory_fixtures.py:1656-1665`): runner `--verify-student` checks active ID sets only rather than full field allowlist. **Independent live assertion passed in N.2A.2C; runner defense-in-depth enhancement remains deferred.**
- `P3-3` (`inventory_fixtures.py:1672`): summary dict hardcodes `"dashboard_total_on_hand": "21.000"` after `_verify_stock_reports` verifies the actual sum. **Deferred.**
- `P3-4` (`inventory_fixtures.py:424-435, 495-508`): POSIX permission check applies to leaf `fixture-journals` rather than ancestor directories, and `atomic_write_journal` catches `OSError` only rather than wrapping unexpected `Decimal` `TypeError`. **Deferred.**
- **Platform and release boundaries:** Native Windows `os.link` hardlink test remains skipped in the sandbox (`WinError 5`); macOS/POSIX runtime execution (`fcntl.flock`, `0700`/`0600`, `_sync_directory`) remains **unverified** (do not claim portability has been demonstrated on macOS); live Saketh frontend integration has **not** passed; full backend regression, R01/R02 reliability, live Ollama, controlled temporary cleanup, controlled commit, committed revision-specific OpenAPI snapshot, joint Inventory API freeze, and PR #5 approval remain **pending**.

## Phase 4.8.4D.3A — F9/F10 contract reconciliation and offline verification

**Scope:** Narrow documentation-only reconciliation against published release candidate commit `a0dd116cf48b2fa365a94227c1ce4f5df046a600` (tree `548a2ef526ba55aa6b2c74acb4bc9ce63285c992`, `origin/feature/phase-4-inventory-backend` `0/0`, PR #5 open and unmerged). Zero backend runtime, CORS, security enforcement, database, Docker, frontend, or Git-ref changes were made. Joint Inventory API freeze is **NOT** declared.

- **F8 (v1 recovery preservation):** Jointly accepted fail-closed MVP policy (preserve existing v1 recovery records untouched; retain actor-wide blocking when legacy v1 records exist). Live frontend UI acceptance remains pending.
- **F9 (W11 CORS `Cache-Control` request header — frontend-only resolution supported):**
  - `backend/app/application.py:113`: `CORSMiddleware` allows `["Content-Type", "X-CSRF-Token", "X-Correlation-ID", "Idempotency-Key"]` (`allow_credentials=True`, explicit `allow_origins`).
  - Installed `starlette==1.11.2`: `SAFELISTED_HEADERS = ['Accept', 'Accept-Language', 'Content-Language', 'Content-Type']`. Neither `Cache-Control` nor `Idempotency-Key` is safelisted; `Idempotency-Key` is explicitly allowed, `Cache-Control` is **not**.
  - `_is_outcome_recovery_request` (`backend/app/application.py:36-41`) matches `method == "GET"` strictly; `_OutcomeRecoveryNoStoreASGI` enforces `Cache-Control: no-store` on FastAPI W11 `GET` responses (`200`, `401`, `403`, `409`, `422`, unexpected `500`), not `OPTIONS` preflight or external reverse proxies.
  - Offline in-process `TestClient` preflight probe (`Origin: http://127.0.0.1:3000`, `Access-Control-Request-Method: GET`):
    - `Access-Control-Request-Headers: Idempotency-Key, Cache-Control` -> `400 'Disallowed CORS headers'` (`Cache-Control: None`).
    - `Access-Control-Request-Headers: idempotency-key, cache-control` -> `400 'Disallowed CORS headers'` (`Cache-Control: None`).
    - `Access-Control-Request-Headers: Idempotency-Key` -> `200 'OK'` (`ACAO: http://127.0.0.1:3000`, `ACAC: true`, `Cache-Control: None`).
    - Disallowed `Origin: http://127.0.0.1:3001` with `Idempotency-Key` -> `400 'Disallowed CORS origin'` (`ACAO: None`).
  - Supported resolution: remove authored `Cache-Control` request header in the frontend (**not yet implemented by Saketh**) while preserving `fetch` `cache: "no-store"`, `credentials: "include"`, single `Idempotency-Key`, backend response `no-store`, and no app/SW caching. Backend CORS is unchanged. Real-browser (Chromium + WebKit) acceptance remains pending.
- **F10 (`Origin` header validation vs. missing `Origin`):**
  - `backend/app/api/deps.py:35-46, 99-112` and `backend/app/api/auth.py:47, 174`: `validate_origin_header()` checks `Origin` only when present (`origin is not None`), rejecting empty, `"null"`, or non-allowlisted values with `403` (`ORIGIN_REJECTED` under `/api/v1/inventory*`, plain `403` elsewhere). Missing `Origin` passes through for compatible non-browser clients and never bypasses authentication, CSRF (`X-CSRF-Token`), or RBAC permissions.
  - Reconciled misleading mandatory-`Origin` wording in `docs/handoff/frontend-integration-handoff.md` without changing backend enforcement.
- **Portable fixture runner LF/CRLF checksum reconciliation (`backend/app/cli/inventory_fixtures.py`, Git blob `8bc08d2f41bd2be328225fefb78aa03e30a6fc4d`):**
  - Committed LF blob (macOS/Linux): `75,651` bytes, SHA-256 `5589b88b4a61a5a18959c4e3888876963c14ff13b12d88dbe827842b4a9074cc` (`0` CRLFs).
  - Windows CRLF working-tree checkout: `77,531` bytes, SHA-256 `5c347d14b22a6a624aa411c2d777b0d1b68a407f3f7295e59d9b789abe579744` (`1,880` CRLFs; identical after CRLF->LF normalization).
- **Guarded offline verification (`scratch/guarded_pytest_m3a1.py`, zero DB/network/FAISS/`.env` access):**
  - Files: `tests/backend/test_security_hardening.py`, `tests/backend/test_inventory_outcome_recovery.py`, `tests/backend/test_inventory_error_codes.py`, `tests/backend/test_integration_target_config.py`, `tests/backend/test_inventory_http_idempotency.py`.
  - Result: **`120 passed, 1 warning in 12.36s`**, exit code `0` (expected `StarletteDeprecationWarning` on `TestClient`).
- **Draft scratch artifacts prepared (existing `inventory_api_freeze_a0dd116` ZIP/dir and original macOS guide preserved untouched):**
  - `scratch/makerspace_v2_macos_integration_handoff_v2_draft.md` (role-scoped env loading, complete forbidden env families, container-local socket note, ancestor dir `0700` note, LF/CRLF runner checksums, publication vs. pending freeze, Saketh Apple Silicon `uv sync` + OpenAPI regen status).
  - `scratch/inventory_runtime_contract_errata_post_a0dd116.md` (F8/F9/F10 errata, artifact regeneration matrix, release-update sequence, and live Chromium/WebKit acceptance matrix B01–B12).
- **Remaining pending gates:** Frontend F9 implementation, macOS Docker/PG/fixture live setup, post-F9 Chromium + WebKit acceptance, future doc commit + regenerated non-schema freeze artifacts, joint Inventory API freeze, full backend regression / R01 / R02 / live Ollama, and PR #5 merge.
