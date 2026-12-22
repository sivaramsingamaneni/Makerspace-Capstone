# Phase 7.4.4 — Requests, Allocations, Returns & Inventory APIs Results

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`)  
**Alembic Revision:** `9a9a7e530518` (zero migrations, zero new dependencies, zero grant changes)  
**Status:** COMPLETE & VERIFIED

---

## 1. Existing Services Reused & Extended
- Strictly reused the tested Group A transactional services:
  - `RequestService` (`approve_request_item`, `expire_due_reservations`) — extended with `create_request`, `reject_request_item`, and `cancel_request` (releasing uncollected pool reservations atomically via `InventoryService.apply_movement`).
  - `AllocationService` (`checkout_request_item`, `create_direct_allocation`)
  - `ReturnService` (`record_return` — normal, damaged, needs_maintenance, lost, unused_consumable)
  - `InventoryService` (`apply_movement`, `available_quantity`, `lock_resources`)

---

## 2. Files Added / Modified

### New Files
- [`backend/app/schemas/workflows.py`](file:///d:/Makerspace-Capstone/backend/app/schemas/workflows.py) — strict `extra="forbid"` request schemas and public response models.
- [`backend/app/api/requests.py`](file:///d:/Makerspace-Capstone/backend/app/api/requests.py) — `/api/v1/requests` endpoints (create, list, detail, cancel, item approve/reject, expiry sweep).
- [`backend/app/api/allocations.py`](file:///d:/Makerspace-Capstone/backend/app/api/allocations.py) — `/api/v1/allocations` endpoints (checkout, direct staff allocation, list, detail, returns).
- [`backend/app/api/inventory.py`](file:///d:/Makerspace-Capstone/backend/app/api/inventory.py) — read-only `/api/v1/inventory/resources`, `/resources/{resource_id}`, and `/movements`.
- [`tests/backend/test_workflow_apis.py`](file:///d:/Makerspace-Capstone/tests/backend/test_workflow_apis.py) — 2 unit tests for permission constants and strict schema validation.
- [`tests/integration/test_postgres_workflow_apis.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_workflow_apis.py) — end-to-end runtime-role workflow & concurrency test.

### Modified Files
- [`backend/app/core/permissions.py`](file:///d:/Makerspace-Capstone/backend/app/core/permissions.py) — added `requests.create`, `requests.read_all`, `requests.review`, `allocations.manage`, `returns.record`, `inventory.read` (`WORKFLOW_PERMISSIONS`).
- [`backend/app/services/requests.py`](file:///d:/Makerspace-Capstone/backend/app/services/requests.py) — added `create_request`, `reject_request_item`, and `cancel_request`.
- [`backend/app/main.py`](file:///d:/Makerspace-Capstone/backend/app/main.py) — registered `requests_router`, `allocations_router`, and `inventory_router` under `/api/v1`.

---

## 3. Endpoints Implemented

### Requests (`/api/v1/requests`)
- `POST /api/v1/requests` (`requests.create` + CSRF) — validates open project membership, `take_away`/`both` usage mode, integer non-consumable quantities, unique line resources.
- `GET /api/v1/requests` (authenticated) — paginated list; scoped to own unless `requests.read_all`.
- `GET /api/v1/requests/{request_id}` (owner or `requests.read_all`) — full detail with items and reviews.
- `POST /api/v1/requests/{request_id}/cancel` (owner or `requests.review` + CSRF) — blocks post-allocation cancel; releases uncollected pool reservations atomically.
- `POST /api/v1/requests/items/{item_id}/approve` (`requests.review` + CSRF) — reserves `reserved_qty` without decrementing `on_hand_qty`; supports `idempotency_key`; blocks self-review.
- `POST /api/v1/requests/items/{item_id}/reject` (`requests.review` + CSRF) — rejects pending item; blocks self-review.
- `POST /api/v1/requests/expire-reservations` (`requests.review` + CSRF) — runs `expire_due_reservations`.

### Allocations & Returns (`/api/v1/allocations`)
- `POST /api/v1/allocations/checkout` (`allocations.manage` + CSRF) — idempotent checkout of reserved stock.
- `POST /api/v1/allocations/direct` (`allocations.manage` + CSRF) — direct staff issue requiring non-empty reason.
- `GET /api/v1/allocations` (authenticated) — paginated list; scoped to recipient unless `allocations.manage`.
- `GET /api/v1/allocations/{allocation_id}` (recipient or `allocations.manage`).
- `POST /api/v1/allocations/{allocation_id}/returns` (`returns.record` + CSRF) — partial/full returns (`good`, `damaged`, `needs_maintenance`, `lost`, `unused_consumable`); rejects excessive returns (`409`).

### Inventory (`/api/v1/inventory`)
- `GET /api/v1/inventory/resources` (`inventory.read`) — paginated; reports `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, and `available_qty` separately.
- `GET /api/v1/inventory/resources/{resource_id}` (`inventory.read`).
- `GET /api/v1/inventory/movements` (`inventory.read`) — paginated append-only movement ledger.

---

## 4. Verification Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `125 passed, 1 warning in 2.90s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration -v` | `174 passed, 1 warning in 16.15s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |

**Note on warnings:** Single pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1`.

---

## 5. Safety Boundaries
- Main `makerspace_v2` database, V1 (`5432`), `.env`, Docker resources, dependencies, migrations, DB roles, and Git history were untouched.
