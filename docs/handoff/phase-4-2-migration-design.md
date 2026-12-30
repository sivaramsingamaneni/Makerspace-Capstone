# Makerspace V2 — Step 40.13: Phase 4.2 Migration Design & Safety Review

**Status:** DESIGN ONLY — no source edits, migrations, DB connections, SQL execution, permission sync, commits, or pushes performed.  
**Branch:** `feature/phase-4-inventory-backend` (uncommitted Phase 4.1 changes on top of `b722b1538010eab44d2f9e7046784e1436a6a437`).  
**Current Alembic chain:** `b6da89723292` → `9a9a7e530518` (`user_sessions`) → `c4d19f2e8a10` (`rag_documents`, `rag_document_versions`, 27 tables).  
**Proposed migration:** Single additive revision (`down_revision = "c4d19f2e8a10"`) bringing total tables from **27 → 28**.

*(Note: test database revision `c4d19f2e8a10` is cited from prior verified Step 40.12 output; no DB connection was opened in Step 40.13.)*

---

## 1. Proposed Schema & Constraints

### 1.1 `INV-002` — `resources.inventory_revision`
Add one non-null column to `public.resources`:
```sql
ALTER TABLE public.resources
    ADD COLUMN inventory_revision BIGINT NOT NULL DEFAULT 0;

ALTER TABLE public.resources
    ADD CONSTRAINT ck_resources_inventory_revision_non_negative
    CHECK (inventory_revision >= 0);
```
- **Safe backfill:** PostgreSQL 11+ applies `DEFAULT 0 NOT NULL` as a fast metadata-only catalog operation with zero table rewrite.
  - **Optional stronger backfill (recommended only if desired):** leave existing rows at `0` (monotonic relative to deployment; no movement history rewritten). Because `inventory_revision` is an opaque concurrency token, starting every existing row at `0` is completely safe and avoids scanning `inventory_movements`.
- **No index needed:** Always read and updated by primary key (`resources.id`) under `SELECT ... FOR UPDATE`.
- **Runtime grants:** Covered automatically by existing `GRANT SELECT, INSERT, UPDATE ON TABLE public.resources TO makerspace_v2_test_runtime;`.

### 1.2 `INV-005` — `public.idempotency_records`
Create one append-only table for durable cross-worker idempotency across inventory mutations:

| Column | Type | Null | Default / Constraint |
|---|---|---|---|
| `id` | `UUID` | NO | PK, `gen_random_uuid()` |
| `actor_id` | `UUID` | NO | FK → `users.id` (`ON DELETE RESTRICT`) |
| `operation` | `VARCHAR(64)` | NO | Non-blank (`CHECK (length(btrim(operation)) > 0)`) |
| `target_type` | `VARCHAR(32)` | YES | Pair-consistent with `target_id` |
| `target_id` | `UUID` | YES | Pair-consistent with `target_type` |
| `idempotency_key` | `VARCHAR(128)` | NO | Non-blank, trimmed |
| `request_hash` | `CHAR(64)` | NO | Lowercase hex SHA-256 (`CHECK (request_hash ~ '^[0-9a-f]{64}$')`) |
| `response_status` | `INTEGER` | NO | `CHECK (response_status BETWEEN 200 AND 299)` |
| `response_body` | `JSONB` | NO | `CHECK (jsonb_typeof(response_body) = 'object')` |
| `created_at` | `TIMESTAMPTZ` | NO | `now()` |
| `expires_at` | `TIMESTAMPTZ` | YES | Optional TTL cleanup marker (`CHECK (expires_at IS NULL OR expires_at > created_at)`) |

**Constraints & Indexes:**
- `UNIQUE (actor_id, operation, idempotency_key)` — `uq_idempotency_actor_op_key`.
  - Why omit `target_id` from the unique key? Including it would allow the *same* actor + operation + key to silently create two different resources/assets on cross-target reuse! Keeping `target_type`/`target_id` as *checked columns* lets us detect cross-target reuse and return **`409 Conflict`**.
- `CHECK ((target_type IS NULL) = (target_id IS NULL))` — `ck_idempotency_target_pair`.
- `INDEX ix_idempotency_records_expires_at (expires_at) WHERE expires_at IS NOT NULL` — supports future owner-run TTL pruning.
- **Runtime role grant:** Append-only! `GRANT SELECT, INSERT ON TABLE public.idempotency_records TO makerspace_v2_test_runtime;` (no `UPDATE`/`DELETE` needed; rows are written atomically only on committed 2xx results).

---

## 2. Transaction & Locking Diagrams

### 2.1 `INV-002` — Counter Mutation & Revision Increment (`InventoryService.apply_movement()`)
All 11 cross-module counter mutation call sites already funnel through `InventoryService.apply_movement()` (`backend/app/services/inventory.py:173-176`). Incrementing `resource.inventory_revision` **once inside `apply_movement()`** covers every module automatically (requests, allocations, returns, damage, maintenance, receipts, adjustments, physical counts, asset registration, asset retirement).

```mermaid
sequenceDiagram
    participant C as Client
    participant API as FastAPI Route
    participant IDEM as idempotency_records
    participant RES as resources (FOR UPDATE)
    participant LED as inventory_movements

    C->>API: POST mutation (+ idempotency_key, expected_revision?)
    API->>API: AuthN + AuthZ (inventory.manage) + CSRF
    API->>IDEM: SELECT existing (actor_id, operation, key)
    alt Existing row found
        alt target & request_hash match
            IDEM-->>API: stored response_status + response_body
            API-->>C: 200 OK (exact replay, replayed=true; no revision bump)
        else mismatch (different payload or target)
            API-->>C: 409 Conflict
        end
    else No row found
        API->>RES: SELECT ... FOR UPDATE (deterministic ID order)
        alt expected_revision != None AND res.inventory_revision != expected_revision
            API-->>C: 409 Conflict (rollback; no ledger row, no bump)
        else Zero-diff physical count
            API->>IDEM: INSERT response (no movement row, no revision bump)
            API-->>C: 200 OK (verified_no_change)
        else Stock delta != 0
            API->>LED: INSERT InventoryMovement
            API->>RES: UPDATE counters + inventory_revision = inventory_revision + 1
            API->>IDEM: INSERT response snapshot
            API->>API: COMMIT (atomic)
            API-->>C: 201 / 200 OK
        end
    end
```

### 2.2 Concurrent Identical Requests (Race Path)
When two identical requests race past the initial `SELECT` on `idempotency_records`:
1. Both attempt to acquire `SELECT ... FOR UPDATE` on `resources` (serialized by PostgreSQL).
2. Request A commits stock change, `inventory_movements`, `inventory_revision += 1`, and `idempotency_records` row.
3. Request B acquires the `resources` lock, executes, hits `UniqueViolation` on `uq_idempotency_actor_op_key` during `flush()`/`commit()`.
4. FastAPI rolls back Request B cleanly (zero double-count, zero duplicate movement, zero duplicate revision bump), re-reads the committed row in `idempotency_records`, compares `(target_type, target_id, request_hash)`, and returns:
   - **`200 OK` (`replayed: true`)** with Request A's exact stored `response_body` if identical, OR
   - **`409 Conflict`** if target or payload hash differs.

---

## 3. Endpoint, Request & Response Changes

### 3.1 Existing Responses
- Add `inventory_revision: str` (Wait: note the prompt specifically requests **decimal-string serialization** or string serialization so large `BIGINT` values never lose precision in JS `Number`!) to `InventoryResourceResponse`:
  - `inventory_revision: str` (e.g. `"0"`, `"1"`, `"42"` — never JS float precision loss!).
  - Omit `inventory_revision` from `CatalogResourceResponse` (student-safe catalog remains free of internal tokens).

### 3.2 Stock Receipts & Adjustments (`POST /receipts`, `POST /adjustments`)
- Add optional `expected_revision: int | str | None = None` (validated non-negative integer; serialized as string or int cleanly — reject negative/non-integer with `422`).
- Replay returns stored original response with `replayed: true` and HTTP `200 OK`.
- Stale revision returns `409 Conflict` with clear message (`"Stale inventory_revision: expected ..., current ..."`).

### 3.3 New Physical Count Endpoint (`POST /api/v1/inventory/resources/{resource_id}/physical-counts`)
- **Permission:** `inventory.manage` + CSRF.
- **Request (`PhysicalCountPayload`, `extra="forbid"`):**
  - `counted_quantity: Decimal = Field(ge=0)` (integer-only for non-consumables)
  - `expected_revision: str | int` (**required** non-negative integer — physical count must always be guarded against stale reads!)
  - `reason: str = Field(min_length=1, max_length=2000)`
  - `idempotency_key: str | None = Field(default=None, max_length=128)`
- **Behavior:**
  - `delta = counted_quantity - resource.on_hand_qty`.
  - If `delta == 0`: **no movement row**, **no `inventory_revision` increment**, writes audit log (`inventory.physical_count_verified`) + optional `idempotency_records` row, returns `200 OK` with `no_change: true`.
  - If `delta != 0`: applies `consumable_adjustment` (consumables) or `admin_correction` (non-consumables) via `InventoryService.apply_movement()` (`reserved + unavailable <= on_hand` enforced → `409` if breached), increments `inventory_revision` by `1`, returns `201 Created` (`movement` included, `no_change: false`).
  - Stale `expected_revision` → `409 Conflict` with zero side effects.

### 3.4 Asset Registration & Retirement (`POST /resources/{id}/assets`, `POST /assets/{id}/retire`)
- Add durable `idempotency_records` check **before** `dup_tag` / `asset.status == "retired"` / `expected_revision` / `require_active_resource` checks (after AuthN + AuthZ + CSRF).
- Exact retry returns `200 OK` with `replayed: true` and the exact originally committed `AssetOperationResponse` (not `409`!).
- Preserve legacy `inventory_movements.idempotency_key` (`stock_receipt:<key>` / `retirement_disposal:<key>`) during transition so existing ledger-level uniqueness stays intact.

---

## 4. Canonical Payload Fingerprint Rules

Compute `request_hash = sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")))` where:
- UUIDs are lowercase hyphenated strings.
- `Decimal` values are normalized strings (e.g. `str(val.normalize())` or fixed `format(val, "f")` with trailing zeros normalized so `"10.5"` and `"10.500"` produce the **same** fingerprint!).
- `reason` / `asset_tag` / `serial_number` / `location` are stripped strings (`None` if omitted/blank).
- `idempotency_key` itself is excluded from `request_hash` (it is in the unique key column).

**Replay ordering invariant (strict):**
1. Authentication (`401`)
2. Authorization (`403`) & CSRF (`403`)
3. Idempotency lookup in `idempotency_records` (`200` exact replay OR `409` payload/target mismatch)
4. Target existence (`404`) & lifecycle/inactive/stale-revision checks (`409`)
5. Business mutation + ledger row + revision bump + `idempotency_records` insert (single atomic transaction)

---

## 5. Migration & Rollback Plan

- **Upgrade (`upgrade()`):**
  1. `op.add_column("resources", sa.Column("inventory_revision", sa.BigInteger(), nullable=False, server_default=sa.text("0")))`
  2. `op.create_check_constraint("ck_resources_inventory_revision_non_negative", "resources", "inventory_revision >= 0")`
  3. `op.create_table("idempotency_records", ...)` with PK, FK, `uq_idempotency_actor_op_key`, checks, and partial `expires_at` index.
- **Role grant update:** Add `GRANT SELECT, INSERT ON TABLE public.idempotency_records TO makerspace_v2_test_runtime;` to `infrastructure/sql/001_test_runtime_role_template.sql` and apply explicitly to `makerspace_v2_test` (never inside Alembic `env.py`).
- **Downgrade (`downgrade()`):**
  1. `op.drop_index("ix_idempotency_records_expires_at", table_name="idempotency_records")`
  2. `op.drop_table("idempotency_records")` *(destructive to stored replay snapshots only; does NOT touch `inventory_movements` or `resources` stock balances)*
  3. `op.drop_constraint("ck_resources_inventory_revision_non_negative", "resources", type_="check")`
  4. `op.drop_column("resources", "inventory_revision")` *(loses revision counters; safe rollback if code is reverted together)*
- **Target protection:** Run strictly with explicit `-x target=test` first (`alembic -c backend/alembic.ini -x target=test upgrade head`).

---

## 6. Test Matrix (Required in Phase 4.2 Implementation)

| Area | Test Case | Expected |
|---|---|---|
| `INV-002` | Fresh resource starts at `inventory_revision = "0"` | Pass |
| `INV-002` | Receipt / adjustment / checkout / return / register / retire each increment revision by `+1` | Exact `+1` per movement |
| `INV-002` | Metadata-only `PATCH /resources/{id}` and rolled-back failure | Revision unchanged |
| `INV-002` | Zero-diff physical count (`counted == on_hand`) | `200`, no movement, revision unchanged |
| `INV-002` | Stale `expected_revision` on receipt / adjustment / physical count | `409`, no movement, no change |
| `INV-002` | Two concurrent physical counts with same `expected_revision` | Exactly 1 succeeds, 1 returns `409` |
| `INV-005` | Exact retry after commit (receipt, adjustment, count, asset reg, asset retire) | `200`, `replayed: true`, same body, revision unchanged |
| `INV-005` | Key reuse with different payload (different qty/reason/tag) | `409` |
| `INV-005` | Key reuse across different target resource/asset | `409` |
| `INV-005` | Key reuse by a different actor | Isolated (allowed) |
| `INV-005` | Two concurrent identical requests (race) | 1 executes (`201`/`200`), 1 replays (`200, replayed: true`), 1 movement only |
| `INV-005` | Replay after resource deactivated / asset retired / revision bumped | Still returns `200, replayed: true` |
| `INV-005` | Recovery after fresh engine/app instance (simulated restart) | Durable `200, replayed: true` from PG |
| Security | Runtime role cannot `UPDATE`/`DELETE` `idempotency_records` | `ProgrammingError` |
| Migration | `upgrade` → `downgrade` → `upgrade` on `makerspace_v2_test` | Clean round-trip, 28 tables on head |

---

## 7. Risks & Unresolved Decisions

1. **Legacy `idempotency_key` transition:** Keep `inventory_movements.idempotency_key` populated during Phase 4.2 to avoid breaking Group A tests/constraints. Decide later whether to deprecate it.
2. **Optional vs required `expected_revision`:** Required for `POST /physical-counts`; confirm whether `expected_revision` stays **optional** on `POST /receipts` and `POST /adjustments` for backward compatibility.
3. **TTL cleanup for `idempotency_records`:** Decide default `expires_at` (e.g., 7 days vs `NULL` / permanent) and owner-run cleanup cadence.
4. **Canonical JSON for `Decimal`:** Agree whether `"10.5"` and `"10.500"` normalize to the same fingerprint (`Decimal.normalize()`).
5. **Reference ID in `replayed` response:** Confirm whether `replayed: bool` should be added as a top-level field on `AssetOperationResponse` (default `False`) for parity with `StockOperationResponse`.

---

## 8. Explicit Main-Database Deployment Implications

- Applying this migration to main `makerspace_v2` will add `resources.inventory_revision` (`NOT NULL DEFAULT 0`) and create `public.idempotency_records` (**27 → 28 tables**).
- Must be executed explicitly via `alembic -c backend/alembic.ini -x target=main upgrade head` **only after** Phase 4.2 passes on `makerspace_v2_test`.
- Operator must separately grant `SELECT, INSERT ON TABLE public.idempotency_records` to the main runtime DB role (never via Alembic).
- **Backward-compatible rollout:** Deploy migration first (zero downtime; `DEFAULT 0` + new table are purely additive), then deploy updated backend code, then optionally coordinate `inventory_revision` / `physical-counts` UI updates with Saketh.
- **No data rewrite:** Existing `resources`, `resource_assets`, `inventory_movements`, and `audit_logs` rows are completely untouched.
