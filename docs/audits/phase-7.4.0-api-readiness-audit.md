# Phase 7.4.0 — API Readiness Audit (READ-ONLY)

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only audit prior to FastAPI endpoint implementation.  
**Baseline Verified:** **97/97** backend unit tests passing, **161/161** PostgreSQL integration tests passing on `makerspace_v2_test`, Ruff clean, `TABLES_CHECKED=24 TOTAL_ROWS=0`, migration revision `b6da89723292`.  
**No files (other than this report), databases, roles, `.env`, Docker resources, dependencies, or Git state were modified.**

---

## 1. Current Backend Architecture

- **FastAPI entrypoint:** [main.py](file:///d:/Makerspace-Capstone/backend/app/main.py) (`create_app()` registers only `health_router` under `/api/v1`; OpenAPI docs enabled only when `environment == 'development'`).
- **Health endpoints:** [health.py](file:///d:/Makerspace-Capstone/backend/app/api/health.py) (`GET /api/v1/health`, `GET /api/v1/health/db` — masked `503` on failure).
- **Schemas (`backend/app/schemas/`):** Empty (`.gitkeep` only) — **no** Pydantic domain request/response schemas exist yet.
- **Core config & DB:** [config.py](file:///d:/Makerspace-Capstone/backend/app/core/config.py) (`Settings` loads root `.env`; provides `database_url`, `test_database_url`, and `test_runtime_database_url`), [database.py](file:///d:/Makerspace-Capstone/backend/app/core/database.py) (lazy pooled engine, `get_db()` closes session on exit, `NAMING_CONVENTION`, target guards).
- **Models (`backend/app/models/`):** 24 SQLAlchemy 2.x models across 8 modules, all registered on `Base.metadata`.
- **Services (`backend/app/services/`):** Complete hardened transactional service layer covering Groups A, B, C, D, F1, and F2 (`errors.py`, `guards.py`, `references.py`, `audit.py`, `notifications.py`, `inventory.py`, `requests.py`, `allocations.py`, `returns.py`, `bookings.py`, `maintenance.py`, `damage.py`, `projects.py`, `categories.py`).

---

## 2. Verified Service-to-API Mapping

| MVP Domain | Existing Service Method(s) (Verified) | Missing Service Method(s) / Gap |
| :--- | :--- | :--- |
| **Auth & Identity** | *None* | Login, password hashing/verification, JWT/session issuance, `get_current_user()`, `require_permission()`. |
| **Users & Roles Admin** | `require_active_user()` (guard only) | User create/list/deactivate, role & permission assignment/listing (`roles`, `permissions`, `user_roles`). |
| **Categories & Catalog** | `CategoryService.set_parent()` | Category create/list/update; Resource create/list/update/get; ResourceAsset create/list/update/get. |
| **Inventory & Ledger** | `InventoryService.apply_movement()`, `lock_resources()`, `available_quantity()` | Movement history list/filter (`inventory_movements`). |
| **Resource Requests** | `RequestService.approve_request_item()`, `expire_due_reservations()` | Create/submit request + items, reject/request-changes review, cancel request, list/get requests. |
| **Allocations & Returns** | `AllocationService.checkout_request_item()`, `create_direct_allocation()`, `ReturnService.record_return()` | List/get allocations and returns, overdue listing. |
| **Machine Bookings** | `BookingService.create_booking()`, `approve_booking()` | Reject/cancel booking, check-in, complete, 15-min no-show sweep, request/approve/reject `BookingExtension`, list/get availability. |
| **Damage & Maintenance** | `DamageReportService.create_damage_report()`, `resolve_damage_report()`, `MaintenanceService.schedule_maintenance()`, `complete_maintenance()` | Cancel maintenance, list/get damage reports and maintenance records. |
| **Projects & BOM** | `ProjectService.create_project()`, `transfer_lead()`, `add_member()`, `add_planned_resource()`, `complete_project()`, `cancel_project()` | Remove/deactivate non-lead member, update project metadata/status (`active`/`on_hold`), list/get projects & members. |
| **Notifications** | `emit_notification()`, `NotificationService.mark_as_read()` | List recipient notifications (unread/recent filter), unread count. |
| **Audit History** | `record_audit_log()`, `sanitize_audit_payload()` | Admin read/filter `audit_logs` (entity, actor, action, correlation ID, date range). |
| **Basic Admin Reporting** | *None* | Low-stock summary, active allocations/overdue count, open damage/maintenance counts, booking utilization. |

---

## 3. Authentication & Authorization Readiness

- **Not yet implemented.** No password hashing library (e.g., `argon2-cffi` / `bcrypt` / `pwdlib`), JWT library (e.g., `PyJWT`), auth router, `get_current_user` dependency, or RBAC `require_permission(...)` dependency exists in `backend/pyproject.toml` or `backend/app/core/`.
- **Dependencies decision needed:** Before Phase 7.4.1 (Auth), approve adding minimal auth packages (password hashing + signed token library) to `backend/pyproject.toml` and updating `uv.lock`.
- **RBAC schema is ready:** `roles`, `permissions`, `role_permissions`, `users`, `user_roles` are already deployed in PostgreSQL.

---

## 4. Database Runtime-Role Configuration Assessment

- **`test_runtime_database_url`** exists in [config.py](file:///d:/Makerspace-Capstone/backend/app/core/config.py) and is verified by 4 real PostgreSQL privilege tests as `makerspace_v2_test_runtime`.
- **Alembic** ([env.py](file:///d:/Makerspace-Capstone/backend/alembic/env.py)) continues using `database_url` (default) or `test_database_url` (`-x target=test`) — strictly owner/migration connections.
- **Integration fixtures** ([conftest.py](file:///d:/Makerspace-Capstone/tests/integration/conftest.py)) continue using `test_database_url` (owner/cleanup role).
- **Risk for main V2 (`makerspace_v2`):** `database_url` still connects as superuser `makerspace_v2_user`. Before exposing FastAPI endpoints to real users, mirror the Group E role separation onto `makerspace_v2` (provision `makerspace_v2_runtime`) and add a separate `runtime_database_url` / `migration_database_url` split in `config.py`.

---

## 5. Transaction & Error-Handling Assessment

- **Service-layer contract is ideal for FastAPI:** Every service method accepts the caller's `Session`, executes `SELECT ... FOR UPDATE` locks, enqueues `AuditLog` + `Notification` in the **same transaction**, and **never commits independently**.
- **Missing FastAPI glue:**
  - Request-scoped transaction wrapper (or explicit `session.commit()` / `session.rollback()` at the router/endpoint boundary after service calls succeed/fail).
  - Centralized exception handlers mapping `ServiceError` subclasses cleanly to HTTP status codes without leaking internals:
    - `NotFoundError` → `404 Not Found`
    - `ValidationError` → `422 Unprocessable Entity` (or `400`)
    - `InactiveUserError` → `403 Forbidden`
    - `ConflictError` / `InsufficientStockError` / `DuplicateOperationError` → `409 Conflict`
    - Unexpected `SQLAlchemyError` → `500 Internal Server Error` (masked message)

---

## 6. Missing API Components

1. **Auth & Security (`backend/app/core/security.py`, `backend/app/api/deps.py`):** Password hashing, JWT sign/verify, `get_current_user()`, `require_roles()` / `require_permissions()`, request correlation ID middleware.
2. **Global Exception Handlers (`backend/app/api/errors.py`):** Consistent JSON error envelope for `ServiceError` and `SQLAlchemyError`.
3. **Pagination & Filtering Helpers (`backend/app/schemas/common.py`):** Standard `limit`/`offset` (or cursor) envelope.
4. **Domain Pydantic Schemas (`backend/app/schemas/*.py`):** Request & response models for all 11 MVP domains.
5. **Domain Routers (`backend/app/api/*.py`):** Registered under `/api/v1` in `main.py`.
6. **Read/List & Missing Write Service Methods:** Listed in Section 2.
7. **API-Level Tests (`tests/backend/test_api_*.py` + `tests/integration/test_api_*.py`):** Testing endpoints with `TestClient`/`httpx` using the non-owner runtime DB role where applicable.

---

## 7. Prioritized Endpoint Implementation Sequence

1. **Phase 7.4.1 — Auth, Security & API Foundation:** Exception handlers, correlation ID, pagination schema, password hashing/JWT dependencies, `POST /auth/login`, `GET /auth/me`. *(Requires approval for auth dependencies.)*
2. **Phase 7.4.2 — Catalog, Categories, Users & Roles:** Admin CRUD & read/list endpoints.
3. **Phase 7.4.3 — Projects & Planned Resources:** Create, transfer lead, add member/BOM, complete, cancel, list/get.
4. **Phase 7.4.4 — Requests, Allocations, Returns & Inventory Ledger:** Full take-away lifecycle + read/filter endpoints.
5. **Phase 7.4.5 — Machine Bookings, Extensions, Damage & Maintenance:** Onsite booking & maintenance endpoints + check-in/no-show.
6. **Phase 7.4.6 — Notifications, Audit History & Admin Reporting:** Read/mark-read notifications, filtered audit log viewer, MVP summary stats.

---

## 8. Risks & Unresolved Decisions

- **Decision 1 (Auth dependencies):** Choose password hashing (`argon2-cffi` or `pwdlib[argon2]`) and token library (`PyJWT`).
- **Decision 2 (Main V2 runtime role):** Provision `makerspace_v2_runtime` on `makerspace_v2` before production API rollout (currently only `makerspace_v2_test_runtime` exists on `makerspace_v2_test`).
- **Decision 3 (CORS & cookie vs. Bearer JWT):** Align with frontend developer (macOS Apple Silicon) before implementing login endpoint.
- **Decision 4 (Commit boundary):** Confirm whether FastAPI endpoints commit explicitly or use a `transactional_db` dependency.

---

## 9. Read-Only Confirmation

This audit made **zero** modifications to source code, tests, configuration, `.env`, migrations, PostgreSQL roles/grants, databases, Docker containers/volumes, or Git history/branches. Only this report file was created. **Stopped before beginning API implementation.**
