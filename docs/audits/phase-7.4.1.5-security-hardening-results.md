# Phase 7.4.1.5 — CSRF, CORS and Authorization Hardening Results

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`)  
**Alembic Revision:** `9a9a7e530518`  
**Status:** COMPLETE & VERIFIED

## 1. Summary of Changes

Zero new dependencies and zero database migrations were required.

### Modified Application Files
- [`backend/app/core/config.py`](file:///d:/Makerspace-Capstone/backend/app/core/config.py)
  - Added `effective_allowed_origins` property: strips/normalizes trailing slashes, rejects empty strings, wildcard `"*"`, and non-`http(s)://` values; additionally rejects insecure `http://` origins when `is_production` is `True`.
- [`backend/app/schemas/auth.py`](file:///d:/Makerspace-Capstone/backend/app/schemas/auth.py)
  - Added `CsrfTokenResponse(csrf_token: str)` (never exposes `csrf_token_hash`).
- [`backend/app/api/deps.py`](file:///d:/Makerspace-Capstone/backend/app/api/deps.py)
  - Hardened `validate_origin_header()` to normalize `Origin` (`.strip().rstrip("/")`), explicitly reject empty/`"null"` values, and compare against `settings.effective_allowed_origins` (returning `403 Origin not allowed.`).
- [`backend/app/api/auth.py`](file:///d:/Makerspace-Capstone/backend/app/api/auth.py)
  - Added `GET /api/v1/auth/csrf` (`refresh_csrf_token`) requiring `get_current_user`, `get_current_session`, and `validate_origin_header`. Generates a fresh 32-byte opaque synchronizer token, stores only its SHA-256 hash in `user_session.csrf_token_hash`, commits, and returns `CsrfTokenResponse`.
- [`backend/app/main.py`](file:///d:/Makerspace-Capstone/backend/app/main.py)
  - Configured `CORSMiddleware` with:
    - `allow_credentials=True`
    - Explicit `allow_origins` (never wildcard `"*"`; falls back to `[]` in production if configured origins are not `https://`)
    - `allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]`
    - `allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID"]`

### Added / Extended Tests
- [`tests/backend/test_security_hardening.py`](file:///d:/Makerspace-Capstone/tests/backend/test_security_hardening.py) — 3 unit tests covering:
  - `effective_allowed_origins` normalization, wildcard/invalid rejection, and production `https://` enforcement.
  - `validate_origin_header` accepting `None` and normalized allowed origins while rejecting `"null"`, blank, `"*"`, and disallowed origins with `403`.
  - `CORSMiddleware` preflight allowing configured origin with `access-control-allow-credentials: true` and denying unknown origins (no `access-control-allow-origin` header).
- [`tests/integration/test_postgres_auth_flow.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_auth_flow.py) — added `test_csrf_rotation_immediate_rbac_revocation_inactive_and_expired_session` running against `makerspace_v2_test_runtime`:
  - `GET /api/v1/auth/csrf` rejects `Origin: null` and disallowed origin (`403`).
  - `GET /api/v1/auth/csrf` rotates `csrf_token_hash` (hash-only in PostgreSQL; never exposed in response); old CSRF token immediately rejected with `403`.
  - `POST /api/v1/auth/logout` rejects `Origin: null` even with a valid CSRF token (`403`).
  - Immediate RBAC role revocation: deleting `UserRole` turns the very next call to a `require_permission("booking.approve")` endpoint from `200` to `403`.
  - Expired session rejected with `401` on `GET /api/v1/auth/csrf`.
  - Deactivating a user mid-session returns `401` on `GET /api/v1/auth/me` and revokes the `user_sessions` row with `revoked_reason = 'inactive_user'`.

## 2. Verification Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `113 passed, 1 warning in 4.47s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration -v` | `169 passed, 1 warning in 5.74s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |

**Note on warnings:** The single warning in both pytest runs is the pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1` (`Using httpx with starlette.testclient is deprecated; install httpx2 instead`).

## 3. Test Fix During Verification
- In `test_csrf_rotation_immediate_rbac_revocation_inactive_and_expired_session`, simulating an expired session initially updated only `idle_expires_at`, which was properly rejected by PostgreSQL CHECK constraint `ck_user_sessions_idle_after_created`. The test now moves `created_at`, `last_activity_at`, and `idle_expires_at` backward together and restores all three.

## 4. Boundaries & Remaining Risks
- Main `makerspace_v2` database was **not** modified or migrated (remains at `b6da89723292` and does not yet have a dedicated non-owner runtime role).
- V1 database (`5432`), `.env`, Docker resources, dependencies, DB roles, and Git history were untouched.
- Production deployments must explicitly configure `ALLOWED_ORIGINS` with `https://` origins; otherwise `CORSMiddleware` fails closed with `allow_origins=[]`.
