# Phase 7.4.1.4 — Authentication Endpoints & Session Lifecycle Audit (READ-ONLY)

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only inspection — no code, tests, migrations, dependencies, `.env`, Docker resources, DB roles, databases, or Git state were modified.

---

## 1. Current Backend State (Exact Paths)

| Area | Path | Current State |
| :--- | :--- | :--- |
| FastAPI app | [main.py](file:///d:/Makerspace-Capstone/backend/app/main.py) | `create_app()` registers only `health_router` under `/api/v1`. No CORS middleware, exception handlers, or auth router. |
| API routers | [health.py](file:///d:/Makerspace-Capstone/backend/app/api/health.py) | Only `GET /api/v1/health` and `GET /api/v1/health/db`. No `deps.py` or `auth.py`. |
| Pydantic schemas | `backend/app/schemas/` | Empty (`.gitkeep` only). |
| Settings | [config.py](file:///d:/Makerspace-Capstone/backend/app/core/config.py) | Has `environment`, `debug`, `database_url`, `test_database_url`, `test_runtime_database_url`. **Missing:** session TTLs, cookie name/secure/samesite settings, `allowed_origins`, login rate-limit settings. |
| DB session | [database.py](file:///d:/Makerspace-Capstone/backend/app/core/database.py) | `get_db()` yields synchronous SQLAlchemy `Session` and closes on exit (no auto-commit). |
| Security utils | [security.py](file:///d:/Makerspace-Capstone/backend/app/core/security.py) | Argon2id `hash_password`, `verify_password`, `verify_and_update_password`, `verify_dummy_password`, `generate_opaque_token`, `hash_token`. Ready. |
| Session & RBAC models | [identity.py](file:///d:/Makerspace-Capstone/backend/app/models/identity.py) | `User`, `Role`, `Permission`, `RolePermission`, `UserRole`, `UserSession` (migrated to `9a9a7e530518` on `makerspace_v2_test`, granted `SELECT, INSERT, UPDATE` to `makerspace_v2_test_runtime`). |
| Errors & Audit | [errors.py](file:///d:/Makerspace-Capstone/backend/app/services/errors.py), [audit.py](file:///d:/Makerspace-Capstone/backend/app/services/audit.py) | `AuthenticationError` exists (`"Invalid email or password."`). `record_audit_log()` enforces `sanitize_audit_payload()` and `validate_entity_reference()`. |
| Rate limiting | *None* | No rate-limiting dependency or middleware exists in `backend/pyproject.toml` or `backend/app/`. |
| Existing API tests | `tests/backend/test_health.py`, `test_database.py` | Uses `fastapi.testclient.TestClient(create_app())` with `dependency_overrides`. |

---

## 2. Gaps & Risks

1. **No `AuthService` (`backend/app/services/auth.py`):** No user lookup by normalized `lower(email)`, credential verification + transparent Argon2id rehash, opaque session creation/validation/sliding update/revocation, or RBAC permission-set loader.
2. **No `auth` settings in `config.py`:** Need configurable defaults (`session_idle_minutes=60`, `session_absolute_hours=24`, `session_activity_throttle_minutes=5`, `cookie_name="ms_session"` / `"__Host-ms_session"` in prod, `cookie_secure`, `cookie_samesite="lax"`, `allowed_origins`, `login_rate_limit_max_attempts=5`, `login_rate_limit_window_seconds=900`).
3. **No rate limiter:** Without a lightweight per-IP + per-email sliding-window limiter (in-memory for single-process MVP; clean interface so Redis can replace it later), `POST /api/v1/auth/login` is exposed to brute-force attempts.
4. **No CSRF / Origin guard:** Mutating cookie-authenticated endpoints (`POST /api/v1/auth/logout` and future mutations) require `X-CSRF-Token` verification (`hmac.compare_digest` against `csrf_token_hash`) and `Origin` allowlist check.
5. **No FastAPI auth dependencies (`backend/app/api/deps.py`):** Need `get_current_session()`, `get_current_user()`, `require_csrf()`, and `require_permission(permission_code)`.
6. **Audit payload hygiene:** `sanitize_audit_payload()` already blocks sensitive keys (`token`, `password`, `cookie`, etc.); auth audit records (`auth.login`, `auth.logout`, `auth.login_failed`) must log only `user_session.id` or `entity_type="session"` with `entity_id=None`, never raw tokens or hashes.
7. **Risk — `AuthenticationError` timing:** Always execute `verify_dummy_password()` when user email is not found, and return identical `401 {"detail": "Invalid email or password."}` for unknown email, wrong password, or inactive account.

---

## 3. Smallest Safe Implementation Plan

1. **Settings (`backend/app/core/config.py`):** Add safe auth/cookie/CSRF/rate-limit defaults (no new dependencies, no `.env` edits needed for dev defaults).
2. **Rate limiter (`backend/app/core/rate_limit.py`):** Simple thread-safe in-memory sliding-window limiter keyed by `(ip, lower(email))` with `reset()` for tests.
3. **Schemas (`backend/app/schemas/auth.py`):** `LoginRequest`, `AuthUserResponse`, `LoginResponse` (user + `csrf_token`, **never** `password_hash` or raw session token), `MeResponse` (user + roles + permissions + `csrf_token`), `LogoutResponse`.
4. **Auth service (`backend/app/services/auth.py`):**
   - `authenticate_and_create_session(db, *, email, password, user_agent, ip_address)` — lookup `lower(email)`, dummy verify if missing, `verify_and_update_password()` (rehash if needed), check `is_active`, create `UserSession` with SHA-256 hashes of fresh opaque session & CSRF tokens, update `user.last_login_at`, record `audit_logs` (`auth.login`), return `(user, session, raw_token, raw_csrf_token)`.
   - `get_valid_session(db, *, raw_token)` — hash token, query active non-expired session, throttle sliding `last_activity_at` + `idle_expires_at` update.
   - `revoke_session(db, *, session, reason="logout")` — set `revoked_at` and `revoked_reason`, record `audit_logs` (`auth.logout`).
   - `get_user_roles_and_permissions(db, *, user_id)` — single joined query for roles & distinct permission codes.
5. **Dependencies (`backend/app/api/deps.py`):** `get_current_session`, `get_current_user`, `require_csrf`, `require_permission(code)`.
6. **Router (`backend/app/api/auth.py`) & registration (`backend/app/main.py`):**
   - `POST /api/v1/auth/login` — rate-limit check, Origin check (when present), authenticate, commit, set `HttpOnly` cookie, return `LoginResponse`.
   - `POST /api/v1/auth/logout` — `get_current_session`, `require_csrf`, `Origin` check, revoke, commit, clear cookie.
   - `GET /api/v1/auth/me` — `get_current_user`, return roles, permissions, and session CSRF status.
7. **Tests:**
   - Unit: `tests/backend/test_auth_api.py` (rate limiter, cookie flags dev vs prod, CSRF/Origin validation, schemas exclude secrets).
   - PostgreSQL integration (`makerspace_v2_test` as `makerspace_v2_test_runtime`!): `tests/integration/test_postgres_auth_flow.py` (full login → `me` → CSRF logout → revoked token `401`, wrong password / unknown email / inactive user generic `401`, expired idle/absolute `401`, missing/bad CSRF `403`, bad `Origin` `403`, `require_permission` allow/`403`, rate limit `429`, `audit_logs` append-only preserved).

---

## 4. Verification Commands (For Implementation Phase)

```powershell
uv run --project backend pytest -c backend/pyproject.toml tests/backend/test_auth_api.py -v
uv run --project backend pytest -c backend/pyproject.toml tests/backend
$env:PYTHONPATH = "D:\Makerspace-Capstone\backend;D:\Makerspace-Capstone\tests\integration"
uv run --project backend pytest -c backend/pyproject.toml tests/integration/test_postgres_auth_flow.py -v
uv run --project backend pytest -c backend/pyproject.toml tests/integration
uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration
```

---

## 5. Read-Only Confirmation

No files (other than this report), databases, migrations, `.env`, Docker resources, or Git history were modified. **Stopped before implementation.**
