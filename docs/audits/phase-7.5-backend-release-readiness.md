# Phase 7.5 — Backend Release Readiness Review (Makerspace V2)

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Mode:** Strictly read-only review (no code, test, migration, config, `.env`, Docker, DB role, or Git modifications)  
**Test Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`, revision `9a9a7e530518`)

---

## 1. Overall Readiness Verdict

### **READY WITH LIMITATIONS**

The **backend application code** through Phase 7.4.6 is complete, lint-clean, import-clean, and fully green against real PostgreSQL 15 under a least-privilege non-owner runtime role (**71 API endpoints across 14 routers**, **129 unit tests**, **176 PostgreSQL integration tests**). It is **ready for frontend integration** once the environment prerequisites below are applied to the target runtime database.

It is **not yet ready for production deployment** as-is due to the explicit deployment prerequisites listed in Section 4 (main `makerspace_v2` migration rollout, non-owner runtime role creation, RBAC/admin seeding, and production `ALLOWED_ORIGINS` / cookie settings).

---

## 2. Checks Performed & Actual Results

| Check | Command / Evidence | Result |
| --- | --- | --- |
| Registered routers & OpenAPI spec | `app.main.app.openapi()["paths"]` | **14 routers, 71 endpoints** under `/api/v1` (all clean, zero route collisions) |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `129 passed, 1 warning in 2.58s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration` | `176 passed, 1 warning in 12.24s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |
| Clean Git state check | `git status --short; git rev-parse --abbrev-ref HEAD` | Branch `develop`; all Phase 6–7.4.6 changes remain intentionally uncommitted (no history modified) |

**Warnings:** Single pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1` (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`).

---

## 3. Architecture & Security Review Summary

- **Routers registered (14):** `health`, `auth`, `users`, `roles`, `projects`, `requests`, `allocations`, `inventory`, `bookings`, `damage`, `maintenance`, `notifications`, `audit`, `reports` — all mounted under `/api/v1`.
- **Authentication & Sessions:** Argon2id hashing (`pwdlib[argon2]`), dummy verification on unknown users, opaque 32-byte tokens stored strictly as SHA-256 hashes in `user_sessions`, `HttpOnly` cookies (`__Host-` prefix + `Secure` in production), 60-min sliding idle expiry (5-min throttle), 24-hr absolute expiry, sliding-window login rate limiter, and atomic revocation of all sessions on user deactivation.
- **CSRF & CORS:** Synchronizer token (`X-CSRF-Token`, hash-only in DB) with `GET /api/v1/auth/csrf` rotation, strict `Origin` allowlist (rejects `null`, blank, `"*"`, and non-`https://` in production), and `CORSMiddleware` with `allow_credentials=True` and explicit origins (fails closed to `[]` in production if invalid).
- **RBAC & Ownership:** 21 canonical dot-separated permission codes across `users`, `roles`, `projects`, `requests`, `allocations`, `returns`, `inventory`, `bookings`, `damage`, `maintenance`, `audit`, and `reports`, enforced server-side against live PostgreSQL tables. Resource/project/booking/damage/notification endpoints enforce owner/member isolation.
- **Concurrency & Data Integrity:** Deterministic `SELECT ... FOR UPDATE` locking across `users`/`user_roles` (H1/M1), `projects` (approve vs. reject), `resources`/`resource_request_items` (pool reservation over-allocation defense), `resource_assets` (booking vs. maintenance vs. damage restoration), and `resource_allocations` (cumulative returns). PostgreSQL `btree_gist` exclusion constraint protects active machine bookings at the DB layer.
- **Audit & Least Privilege:** Append-only `audit_logs`, `inventory_movements`, `request_reviews`, and `booking_events` (`SELECT, INSERT` only for runtime role); recursive sensitive-key rejection via `sanitize_audit_payload()`; read-only `/api/v1/audit-logs` and `/api/v1/reports/*` with zero PII leakage.
- **Error Handling & Mass Assignment:** All mutation schemas enforce `extra="forbid"`; domain errors map cleanly to `401`/`403`/`404`/`409`/`422` without exposing SQL/constraint internals or secrets.

---

## 4. Findings

### Critical Issues
**None** found in the backend application code.

### Non-Critical Limitations & Deployment Prerequisites
1. **Main `makerspace_v2` database not yet migrated:** Remains at `b6da89723292` (missing `user_sessions` migration `9a9a7e530518`). Must be upgraded before running auth endpoints against main V2.
2. **Main `makerspace_v2` runtime role not yet created:** Apply the template in [`001_test_runtime_role_template.sql`](file:///d:/Makerspace-Capstone/infrastructure/sql/001_test_runtime_role_template.sql) (including the narrow `GRANT DELETE ON TABLE public.user_roles`) for the production/dev app runtime role.
3. **No bootstrap/seed script yet:** No automated seed script populates the 21 canonical permissions, default roles (`admin`, `staff`, `student`), initial admin user, or inactive system actor user.
4. **In-memory rate limiter:** `login_rate_limiter` is process-local (thread-safe sliding window). Acceptable for single-worker MVP; move to Redis/PostgreSQL before multi-worker horizontal scaling.
5. **`.env.example` omits optional auth/CORS variables:** `ENVIRONMENT`, `ALLOWED_ORIGINS`, `COOKIE_SECURE`, `COOKIE_SAMESITE`, and `SESSION_*` have safe code defaults in `config.py` but are not yet documented in [`.env.example`](file:///d:/Makerspace-Capstone/.env.example).
6. **Out-of-scope MVP features:** Password reset/self-service password change, role/permission CRUD, and catalog/category CRUD endpoints are not yet exposed via API (catalog data is currently seeded directly in DB).
7. **Uncommitted working tree:** All backend work from Phases 6–7.4.6 is uncommitted on `develop`.

---

## 5. Frontend Integration Notes (for Saketh)

- **Base URL:** `/api/v1` (OpenAPI docs available at `/docs` when `ENVIRONMENT=development`).
- **Auth & Cookies:** Always send `credentials: "include"` on `fetch`/Axios requests so the `HttpOnly` `ms_session` cookie is sent and stored.
- **CSRF Flow:**
  1. On login (`POST /api/v1/auth/login`), store the returned `csrf_token` in **memory** (not `localStorage`).
  2. After a full page reload, call `GET /api/v1/auth/csrf` to fetch a fresh rotated token.
  3. Attach `X-CSRF-Token: <token>` on every `POST`, `PATCH`, and `DELETE` request.
- **Dev Origins:** Default `ALLOWED_ORIGINS` allows `http://localhost:5173` and `http://127.0.0.1:5173`.
- **Pagination:** All list endpoints accept `limit` (1–100, default 20) and `offset` (>= 0) and return `{items, total, limit, offset}`.
- **Timestamps:** Send timezone-aware ISO-8601 UTC timestamps (`...Z`) and URL-encode query parameters properly (use `URLSearchParams` / Axios `params`).
- **Inventory Quantities:** Display `available_qty` (unreserved, usable on-hand stock) separately from `on_hand_qty`, `reserved_qty`, `allocated_qty`, and `unavailable_qty`.
- **Status Codes:** `401` (unauthenticated/expired/inactive → redirect to login), `403` (missing permission, ownership denial, or invalid CSRF/Origin), `404` (not found), `409` (conflict/duplicate/insufficient stock/invalid transition), `422` (validation error).

---

## 6. Confirmation of Protected Resources
- Main `makerspace_v2` database: **Untouched** (never connected).
- V1 database (`5432`): **Untouched**.
- Application code, tests, migrations, `.env`, Docker resources, database roles, dependencies, and Git history: **Untouched**.
