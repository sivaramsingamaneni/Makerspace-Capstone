# Makerspace V2 — Step 40.14.1: Phase 4.2 Final Review (READ-ONLY)

**Mode:** Strictly read-only review. No source edits, migrations, DB connections/writes, permission syncs, frontend changes, commits, pushes, or merges performed.  
**Branch:** `feature/phase-4-inventory-backend` (uncommitted Phase 4.1 + 4.2 work on top of `b722b1538010eab44d2f9e7046784e1436a6a437`).  
**Target migration:** `d5e2a8c1f409` (`down_revision = "c4d19f2e8a10"`).  
**Prior verified baseline (from Step 40.14):** Ruff passed; unit tests `23 passed` (including `test_alembic_config.py`); PostgreSQL integration tests `10 passed` on `makerspace_v2_test` (`d5e2a8c1f409`, **28 tables / 0 rows**).

---

## 1. Audit Verdict Summary

| # | Audit Area | Verdict | Key Finding |
|---|---|---|---|
| 1 | Inventory revision (`INV-002`) | **PASS** | Single choke point (`InventoryService.apply_movement()`) increments `inventory_revision` exactly once per committed counter change across all 11 call sites. Metadata edits, rollbacks, exact replays, and zero-diff physical counts leave it unchanged. Serialized strictly as `str` (no float conversion). |
| 2 | Durable idempotency (`INV-005`) | **PASS** *(minor documented nuance)* | All 5 operations (`receipts`, `adjustments`, `physical-counts`, `assets` register, `assets/{id}/retire`) persist atomically in `idempotency_records` with `UNIQUE (actor_id, operation, idempotency_key)` and canonical 3-decimal SHA-256 fingerprint. Concurrent identical races replay cleanly. **Nuance:** exact replay always returns HTTP **`200 OK`** with `replayed: true` (matching Section 2.7 of the handoff doc) rather than echoing original `201 Created`, even though `response_status` is stored in the table. |
| 3 | Security & isolation | **PASS** | AuthN (`401`), AuthZ (`inventory.manage`, `403`), and CSRF (`403`) execute as FastAPI dependencies *before* idempotency lookup. Actor-scoped isolation prevents cross-user key collisions or disclosure. `idempotency_records` is append-only (`SELECT, INSERT` only for runtime role). Stored bodies use the same sanitized response models (no `notes`, no `idempotency_key`, no secrets). Error responses return clean domain messages without DB internals. |
| 4 | Migration & operational safety | **PASS** | Purely additive `upgrade()` (`DEFAULT 0 NOT NULL` metadata-only on PG 11+); clean `downgrade()` verified on `makerspace_v2_test`. `001_test_runtime_role_template.sql` matches actual runtime grants (`['INSERT', 'SELECT']`). `expires_at` stays `NULL` with no auto-deletion. |
| 5 | Remaining Phase 4.1 gaps | **PARTIAL** *(tracked, non-blocking)* | `restored_condition` HTTP exposure and `condition` filter on `GET /bookings/bookable-assets` remain open non-blocking follow-ups for Phase 4.3. |

---

## 2. Concrete Source Evidence

### 2.1 Inventory Revision (`INV-002`)
- `backend/app/models/catalog.py` — `inventory_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))` with `ck_resources_inventory_revision_non_negative`.
- `backend/app/services/inventory.py:173-177` — `resource.inventory_revision = int(resource.inventory_revision or 0) + 1` inside `InventoryService.apply_movement()`, which is the sole counter-mutation choke point across all 11 call sites in 7 service modules (`resources.py`, `assets.py`, `requests.py`, `allocations.py`, `returns.py`, `damage.py`, `maintenance.py`).
- `backend/app/services/resources.py` — `record_physical_count()` locks the `Resource` row via `lock_resources()`, verifies mandatory `expected_revision` (`409` on mismatch), and on zero-difference emits `inventory.physical_count_verified` audit log with **no** movement insert and **no** revision increment.
- `backend/app/api/inventory.py:89-112` — `_to_resource_resp()` serializes `inventory_revision=str(int(res.inventory_revision or 0))` (never passes through JS/JSON float).

### 2.2 Durable Idempotency (`INV-005`)
- `backend/app/models/inventory.py` — `IdempotencyRecord` enforces `UNIQUE (actor_id, operation, idempotency_key)`, non-empty `operation`/`idempotency_key`, paired `target_type`/`target_id`, lowercase 64-hex `request_hash`, 2xx `response_status`, JSON-object `response_body`, and `expires_at IS NULL OR expires_at > created_at`.
- `backend/app/services/idempotency.py:21-142` — `normalize_decimal_3()` enforces finite values and `<= 3` decimal places (`422` on excess precision); `format_decimal_3()` outputs fixed 3-decimal strings (`"10.5"` → `"10.500"`); `compute_request_hash()` hashes canonical sorted JSON; `lookup_idempotency_record()` checks `(target_type, target_id, request_hash)` and raises `ConflictError` (`409`) on mismatch; `store_idempotency_record()` sets `expires_at=None`.
- `backend/app/api/inventory.py:406-416` — `_replay_model()` sets `response.status_code = status.HTTP_200_OK`, forces `replayed = True`, and returns the stored JSON validated through the Pydantic response model.
- Concurrent race recovery: all 5 routes re-check `lookup_idempotency_record()` on `ConflictError`, `DuplicateOperationError`, and `IntegrityError` after rollback (fixed during Step 40.14 testing for concurrent duplicate `POST /resources/{id}/assets`).
- Legacy `inventory_movements.idempotency_key` transition: prefixed with actor slice `f"{movement_type}:{actor_id.hex[:12]}"` when `len(scoped_key) <= 100` (otherwise omitted on the ledger row while `idempotency_records` holds the full 128-char key).

### 2.3 Minor Risks & Contract Observations
1. **Replay status code (`200` vs stored `201`):** `_replay_model()` intentionally normalizes all replays to HTTP `200 OK` with `replayed: true` (matches `docs/handoff/frontend-integration-handoff.md` Section 2.7). If strict original-status echoing (`201`) is ever required, `_replay_model()` can use `stored.response_status` instead.
2. **Legacy key prefix width (`actor_id.hex[:12]`):** 48 bits of actor UUID prefix is used only inside the legacy `inventory_movements.idempotency_key` transition column (never for authorization or durable replay lookup, which uses the full 128-bit `actor_id` UUID in `idempotency_records`). Low risk; resolves completely once legacy `inventory_movements.idempotency_key` is retired.
3. **Permission revocation after original request:** If an actor loses `inventory.manage` after executing an operation, FastAPI's `require_permission(PERM_INVENTORY_MANAGE)` rejects subsequent replay attempts with `403 Forbidden` before lookup occurs. Safe.
4. **No N+1 or secret leaks:** Stored `response_body` contains strictly the serialized public response model (`InventoryResourceResponse`, `InventoryMovementResponse`, `InventoryAssetResponse`), excluding `notes` and `idempotency_key`.

### 2.4 Remaining Phase 4.1 Gaps (Non-Blocking for Phase 4.3)
- Expose optional `restored_condition` on `CompleteMaintenancePayload` (`backend/app/schemas/operations.py`) and `ResolveDamagePayload` + wire through `backend/app/api/maintenance.py` and `backend/app/api/damage.py`.
- Add `ResourceAsset.condition.notin_(("damaged", "unusable"))` filter to `GET /api/v1/bookings/bookable-assets` (`backend/app/api/bookings.py:86-91`).
- Targeted regression tests: HTTP `record_return(good)` on damaged asset, restore attempt on `retired`/`lost` asset, and `approve_booking()` after parent resource deactivation.

### 2.5 Missing Minor Tests
- Explicit `expected_revision` replay check after a *subsequent* movement bumped `inventory_revision` on `receipts`/`adjustments` (already verified for `assets` retire).
- Excess decimal precision (`1.2345`) HTTP test specifically on `POST /physical-counts` and `POST /adjustments` (unit-tested in `test_phase_4_2_idempotency.py`, HTTP-tested on `receipts`).

---

## 3. Main Database Deployment Checklist (Do NOT Execute Until Approved)

1. Confirm backup/snapshot of main `makerspace_v2` before applying schema changes.
2. Verify main `makerspace_v2` is currently at Alembic revision `c4d19f2e8a10`.
3. Run explicit target migration: `alembic -c backend/alembic.ini -x target=main upgrade head` (moves `c4d19f2e8a10` → `d5e2a8c1f409`, 27 → 28 tables, zero data rewrite).
4. Grant append-only runtime privileges to the main runtime DB role (never via Alembic):
   `GRANT SELECT, INSERT ON TABLE public.idempotency_records TO <main_runtime_role>;`
5. Explicitly run `backend/app/cli/sync_permissions.py` on main only when authorized to add `inventory.browse` and `inventory.manage` to the `admin` role.
6. Grant `inventory.browse` **only** (never `inventory.read`/`inventory.manage`) to the intended student/borrower role via a separate least-privilege operator step.
7. Deploy updated backend code after steps 3–4 complete.

---

## 4. Acceptance Recommendation

**PHASE 4.2 ACCEPTED — READY FOR PHASE 4.3.**  
Recommend folding the two small Phase 4.1 follow-ups (`restored_condition` HTTP wiring and `bookable-assets` condition filter) into Phase 4.3 alongside `INV-007`–`INV-011` and `INV-014`/`INV-017`.
