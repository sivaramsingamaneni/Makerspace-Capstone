# Phase 7.4.1.4 — Authentication Endpoints & Session Lifecycle Results

**Date:** 2026-12-22
**Branch:** `develop`
**Integration Test DB:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, migration revision `9a9a7e530518`)
**Audit Reference:** [phase-7.4.1.4-authentication-endpoints-audit.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.4.1.4-authentication-endpoints-audit.md)

> **Important boundary note:** The `user_sessions` migration (`9a9a7e530518`) and least-privilege runtime role (`makerspace_v2_test_runtime`) are currently applied **only** to `makerspace_v2_test`. These endpoints are **not** yet ready for production traffic against the main `makerspace_v2` database until its migration and runtime-role rollout are separately approved.

---

## 1. Files Created / Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| [config.py](file:///d:/Makerspace-Capstone/backend/app/core/config.py) | Modified | Added `session_idle_minutes=60`, `session_absolute_hours=24`, `session_activity_throttle_minutes=5`, `session_cookie_name`, `cookie_secure`, `cookie_samesite="lax"`, `allowed_origins`, `login_rate_limit_max_attempts=5`, `login_rate_limit_window_seconds=900`, and `is_production` / `effective_cookie_secure` / `effective_cookie_name` (`__Host-ms_session` in prod). |
| [rate_limit.py](file:///d:/Makerspace-Capstone/backend/app/core/rate_limit.py) | Created | Bounded (`max_keys=10_000`), thread-safe (`threading.Lock`) sliding-window `LoginRateLimiter`. |
| [schemas/auth.py](file:///d:/Makerspace-Capstone/backend/app/schemas/auth.py) | Created | `LoginRequest`, `AuthUserResponse`, `LoginResponse`, `MeResponse`, `LogoutResponse` (never expose `password_hash`, `token_hash`, `csrf_token_hash`, or raw session token). |
| [services/auth.py](file:///d:/Makerspace-Capstone/backend/app/services/auth.py) | Created | `AuthService` (`authenticate_and_create_session`, `get_valid_session`, `revoke_session`, `get_user_roles_and_permissions`). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exported `AuthService`. |
| [api/deps.py](file:///d:/Makerspace-Capstone/backend/app/api/deps.py) | Created | `validate_origin_header`, `get_current_session`, `get_current_user`, `require_csrf`, `require_permission(permission_code)`. |
| [api/auth.py](file:///d:/Makerspace-Capstone/backend/app/api/auth.py) | Created | `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`. |
| [main.py](file:///d:/Makerspace-Capstone/backend/app/main.py) | Modified | Registered `auth_router` under `/api/v1`. |
| [test_auth_api.py](file:///d:/Makerspace-Capstone/tests/backend/test_auth_api.py) | Created | 3 unit tests for dev/prod cookie settings, bounded rate limiter, and secret-free schemas. |
| [test_postgres_auth_flow.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_auth_flow.py) | Created | 2 end-to-end PostgreSQL tests authenticated strictly as `makerspace_v2_test_runtime`. |

---

## 2. Endpoint & Security Behaviour

- **`POST /api/v1/auth/login`:** Validates `Origin` (when present), enforces per-`(ip, lower(email))` sliding-window rate limit (`429`), runs dummy Argon2id verify on unknown email, transparently rehashes outdated Argon2id hashes, returns identical generic `401 {"detail": "Invalid email or password."}` for unknown/wrong/inactive accounts, persists **only** SHA-256 hashes of opaque session & CSRF tokens, sets `HttpOnly`, `SameSite=Lax`, `Path=/` cookie (`Secure` + `__Host-` prefix in production), logs `auth.login` to `audit_logs`, returns `user`, `csrf_token`, and expiry timestamps.
- **`POST /api/v1/auth/logout`:** Enforces `Origin` allowlist + constant-time `X-CSRF-Token` verification (`403` on missing/invalid), revokes server-side `user_sessions` row (`revoked_at`, `revoked_reason='logout'`), logs `auth.logout`, and clears the session cookie.
- **`GET /api/v1/auth/me`:** Requires valid, active, non-expired session cookie; returns user profile, server-loaded sorted `roles` and `permissions`, and session expiry timestamps.
- **Session lifecycle:** 60-minute sliding idle expiry capped at 24-hour absolute expiry, with a 5-minute activity-update throttle.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 3 new auth tests) | **110 passed in 2.25s** (107 prior + 3 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration` (complete suite, incl. 2 new runtime-role auth tests) | **168 passed in 5.84s** (166 prior + 2 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0`** | — |

### Database Identity
- **Runtime auth flow tests:** `makerspace_v2_test` / **`makerspace_v2_test_runtime`** (`127.0.0.1:5433`).
- **Fixture cleanup & table count check:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).

---

## 4. Limitations & Unresolved Issues

- **Main V2 rollout pending:** `makerspace_v2` has **not** been migrated to `9a9a7e530518` and does **not** yet have a non-owner `makerspace_v2_runtime` role.
- **Single-process rate limiter:** `LoginRateLimiter` is in-memory; multi-worker deployments should swap in a shared store (e.g., Redis) or reverse-proxy rate limiting.
- **Password reset / CORS middleware / global `ServiceError` exception handlers:** Deferred to subsequent phases.

No changes were made to `.env`, V1 (`5432`), main `makerspace_v2`, migrations, Docker resources, or Git history. **Stopped after producing this report — did not begin Phase 7.4.1.5.**
