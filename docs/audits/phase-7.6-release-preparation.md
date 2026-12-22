# Phase 7.6 — Backend Release Preparation Results

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Baseline:** [`phase-7.5-backend-release-readiness.md`](file:///d:/Makerspace-Capstone/docs/audits/phase-7.5-backend-release-readiness.md)  
**Test Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`)  
**Alembic Revision:** `9a9a7e530518` (zero migrations, zero new dependencies)  
**Status:** COMPLETE & VERIFIED

---

## 1. Changed Files

### Modified
- [`.env.example`](file:///d:/Makerspace-Capstone/.env.example) — documented all optional runtime, session, cookie, CORS, and login rate-limit variables alongside safe development defaults and production requirements (`ENVIRONMENT`, `DEBUG`, `SESSION_IDLE_MINUTES`, `SESSION_ABSOLUTE_HOURS`, `SESSION_ACTIVITY_THROTTLE_MINUTES`, `SESSION_COOKIE_NAME`, `COOKIE_SECURE`, `COOKIE_SAMESITE`, `ALLOWED_ORIGINS`, `LOGIN_RATE_LIMIT_MAX_ATTEMPTS`, `LOGIN_RATE_LIMIT_WINDOW_SECONDS`). Root `.env` was never read or modified.

### Added
- [`backend/app/services/bootstrap.py`](file:///d:/Makerspace-Capstone/backend/app/services/bootstrap.py) — `ALL_CANONICAL_PERMISSIONS` (**23** dotted permission codes), `has_existing_admin()`, and `provision_initial_admin()` (fails safely with `ConflictError` if an active admin already exists; seeds all 23 canonical permissions and creates the `admin` role; hashes password with Argon2id; records `bootstrap.initial_admin_provisioned` audit event with zero secrets).
- [`backend/app/cli/__init__.py`](file:///d:/Makerspace-Capstone/backend/app/cli/__init__.py) and [`backend/app/cli/bootstrap_admin.py`](file:///d:/Makerspace-Capstone/backend/app/cli/bootstrap_admin.py) — explicit operator CLI (`uv run --project backend python -m app.cli.bootstrap_admin --email ... --full-name ...`) using interactive `getpass.getpass()` with confirmation. Never runs at application startup, accepts no password CLI flag, and uses zero hardcoded/default credentials.
- [`tests/backend/test_bootstrap_admin.py`](file:///d:/Makerspace-Capstone/tests/backend/test_bootstrap_admin.py) — 3 unit tests covering the 23 canonical permissions, CLI input/password-mismatch validation, and `.env.example` variable coverage.
- [`tests/integration/test_postgres_bootstrap_admin.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_bootstrap_admin.py) — PostgreSQL runtime-role test proving first admin provisioning works, weak passwords fail cleanly, Argon2id verification succeeds, audit log leaks zero secrets, and a second provisioning attempt fails safely with `ConflictError`.

---

## 2. Known Deployment Limitation — Single-Worker Rate Limiter
- The current `login_rate_limiter` in `backend/app/core/rate_limit.py` is an **in-memory, process-local** sliding-window limiter.
- It is safe **only** for a **single-worker MVP deployment**.
- **Required before multi-worker or production-scale deployment:**
  - Replace the in-memory store with a shared, atomic backing store (e.g., Redis or PostgreSQL table/advisory-locked counter) so failed login counts are shared across all worker processes and survive restarts.
  - No Redis or extra infrastructure was introduced in this phase.

---

## 3. Verification Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `132 passed, 1 warning in 2.60s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration` | `177 passed, 1 warning in 12.46s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |

**Note on warnings:** Single pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1`.

---

## 4. Remaining Deployment Blockers (for Main `makerspace_v2` Rollout)
1. Apply Alembic migration `9a9a7e530518` (`user_sessions`) to main `makerspace_v2`.
2. Create a dedicated non-owner runtime PostgreSQL role on main `makerspace_v2` using [`001_test_runtime_role_template.sql`](file:///d:/Makerspace-Capstone/infrastructure/sql/001_test_runtime_role_template.sql) (including the narrow `GRANT DELETE ON TABLE public.user_roles`).
3. Run `python -m app.cli.bootstrap_admin` interactively once against main `makerspace_v2` after migration & role setup.
4. Set production `ENVIRONMENT=production`, explicit `https://` `ALLOWED_ORIGINS`, and strong unique secrets in the deployment environment.
5. Move login rate limiting to a shared store before scaling beyond one worker.
6. Commit/review the accumulated uncommitted backend changes on `develop`.

---

## 5. Safety Confirmations
- Migrations run: **None**
- Main `makerspace_v2` database: **Untouched** (never connected)
- V1 database (`5432`), `.env`, Docker resources, database roles, dependencies, and Git history: **Untouched**
