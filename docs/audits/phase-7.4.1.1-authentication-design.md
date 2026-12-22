# Phase 7.4.1.1 — Authentication Schema & Security Design (READ-ONLY)

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only inspection and design — no code, models, migrations, dependencies, tests, `.env`, Docker resources, DB roles, databases, or Git state were modified.

---

## 1. Existing Schema Findings

Inspected [identity.py](file:///d:/Makerspace-Capstone/backend/app/models/identity.py) and [audit.py](file:///d:/Makerspace-Capstone/backend/app/models/audit.py):

| Table / Model | Relevant Auth & RBAC Columns | Constraints / Indexes | Missing for Auth |
| :--- | :--- | :--- | :--- |
| `users` (`User`) | `id` (UUID PK), `email` (`VARCHAR(255)`), `full_name` (`VARCHAR(150)`), `password_hash` (`TEXT NOT NULL`), `student_or_staff_id` (unique nullable), `department`, `is_active` (`BOOLEAN`, default `true`), `last_login_at` (`TIMESTAMPTZ`), `created_at`, `updated_at`. | `uq_users_email_lower` (`UNIQUE lower(email)`), `uq_users_student_or_staff_id`. | No `email_verified_at` (optional for MVP), no `failed_login_attempts` / `locked_until` (if DB-backed lockout is chosen), no `password_changed_at` (useful to invalidate old sessions). |
| `roles` (`Role`) | `id` (UUID PK), `name` (`VARCHAR(50)` unique), `description`, `created_at`. | `uq_roles_name`. | Ready as-is. |
| `permissions` (`Permission`) | `id` (UUID PK), `code` (`VARCHAR(100)` unique), `description`, `created_at`. | `uq_permissions_code`. | Ready as-is. |
| `role_permissions` (`RolePermission`) | `role_id` (`RESTRICT`), `permission_id` (`CASCADE`), `created_at`. | PK `(role_id, permission_id)`. | Ready as-is. |
| `user_roles` (`UserRole`) | `user_id` (`RESTRICT`), `role_id` (`RESTRICT`), `assigned_by` (`SET NULL`), `assigned_at`. | PK `(user_id, role_id)`, `ix_user_roles_role_id`. | Ready as-is. |
| `audit_logs` (`AuditLog`) | `actor_id` (`NOT NULL RESTRICT`), `action`, `entity_type`, `entity_id`, `before_data`/`after_data` (`JSONB(none_as_null=True)`), `metadata`, `reason`, `correlation_id`, `idempotency_key`, `created_at`. | `ck_audit_logs_json_objects_only`, `uq_audit_logs_idempotency_key`, 4 indexes. | Already sanitized by `sanitize_audit_payload()` (`X14a`); **never** log passwords, session tokens, token hashes, or CSRF tokens. |

---

## 2. Proposed `UserSession` Model (`user_sessions`)

New PostgreSQL-backed opaque session table in [identity.py](file:///d:/Makerspace-Capstone/backend/app/models/identity.py):

| Column | Type | Null / Default | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PK`, `gen_random_uuid()` | Session identifier (safe to reference in `audit_logs` / logs — never the secret token). |
| `user_id` | `UUID` | `NOT NULL`, FK → `users.id` (`ON DELETE RESTRICT`) | Owning user. |
| `token_hash` | `CHAR(64)` | `NOT NULL`, `UNIQUE` | Hex-encoded **SHA-256** of a 256-bit `secrets.token_urlsafe(32)` opaque token. **Raw token is never stored.** |
| `csrf_token_hash` | `CHAR(64)` | `NOT NULL` | Hex-encoded SHA-256 of per-session CSRF token (bound to session). |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, `now()` | Session creation time (UTC). |
| `last_activity_at` | `TIMESTAMPTZ` | `NOT NULL`, `now()` | Updated on authenticated requests (throttled e.g. every 5 min to reduce write load). |
| `idle_expires_at` | `TIMESTAMPTZ` | `NOT NULL` | Sliding idle expiration (e.g. `last_activity_at + 60 min`, capped at `absolute_expires_at`). |
| `absolute_expires_at` | `TIMESTAMPTZ` | `NOT NULL` | Hard maximum lifetime (e.g. `created_at + 24 h`). |
| `revoked_at` | `TIMESTAMPTZ` | `NULL` | Non-null once logged out, rotated, or revoked on password/role change. |
| `revoked_reason` | `VARCHAR(50)` | `NULL` | e.g. `'logout'`, `'rotated'`, `'password_change'`, `'admin_revoke'`, `'expired'`. |
| `user_agent` | `VARCHAR(255)` | `NULL` | Optional truncated UA string (privacy-safe; omit full header). |
| `ip_address` | `VARCHAR(64)` | `NULL` | Optional IP (consider truncating/masking or short retention for privacy). |

### Required Constraints & Indexes
- `uq_user_sessions_token_hash` (`UNIQUE (token_hash)`).
- `ck_user_sessions_token_hash_hex64`: `token_hash ~ '^[0-9a-f]{64}$'` (or length check `length(token_hash) = 64`).
- `ck_user_sessions_idle_within_absolute`: `idle_expires_at <= absolute_expires_at`.
- `ck_user_sessions_absolute_after_created`: `absolute_expires_at > created_at`.
- `ck_user_sessions_last_activity_after_created`: `last_activity_at >= created_at`.
- `ck_user_sessions_revoked_after_created`: `revoked_at IS NULL OR revoked_at >= created_at`.
- Partial index `ix_user_sessions_user_active`: `(user_id, idle_expires_at) WHERE revoked_at IS NULL`.
- Partial index `ix_user_sessions_expiry_sweep`: `(idle_expires_at, absolute_expires_at) WHERE revoked_at IS NULL`.

---

## 3. Required Migration Changes

- **One new Alembic revision** (leaving `b6da89723292` completely untouched):
  - `upgrade()`: Create `user_sessions` table + CHECKs + partial indexes, and grant `SELECT, INSERT, UPDATE` (no `DELETE`/`TRUNCATE`) to the runtime role (`makerspace_v2_test_runtime` on test DB; `makerspace_v2_runtime` on main V2 when provisioned).
  - `downgrade()`: Drop `user_sessions` indexes and table cleanly.
- **Note on `users`:** Keep existing `users` table unchanged in the initial auth migration unless DB-backed lockout (`failed_login_attempts`, `locked_until`) is approved for the same revision.
- **Entity registry update (during implementation):** Add `"user_session": UserSession` to `ENTITY_MODEL_REGISTRY` in `backend/app/services/references.py`.

---

## 4. Password Security Design

- **Hashing:** **Argon2id** via `pwdlib[argon2]` (using `PasswordHash.recommended()` defaults; verify `argon2` backend). Never store plaintext or reversible encryption.
- **Validation policy:**
  - Minimum length: **12 characters** (NIST SP 800-63B friendly); maximum length: **128 characters** (prevents DoS hashing).
  - Do **not** force arbitrary complexity rules over length; strip nothing from passwords.
- **Generic login failure:** Always return HTTP `401 Unauthorized` with identical body (`{"detail": "Invalid email or password."}`) for unknown email, wrong password, or inactive user. Execute a dummy Argon2id verify when the user is not found to mitigate timing enumeration.
- **Rehashing on login:** If `hasher.verify_and_update()` returns an updated hash (e.g., parameter upgrade), update `user.password_hash` in the login transaction.
- **Rate limiting & lockout:**
  - Rate-limit `POST /api/v1/auth/login` by IP + normalized email (in-memory/reverse-proxy for MVP; optional Redis later).
  - Optional soft lockout: 5 consecutive failures → 15-minute cooldown (prefer returning generic `429 Too Many Requests` without confirming account existence).
- **Password reset (deferred to post-MVP auth step):** Separate `password_reset_tokens` table storing SHA-256 hash only, 30-min expiry, single-use, revokes **all** active `user_sessions` upon successful reset.

---

## 5. Cookie & CSRF Architecture

| Setting | Local Development | Production |
| :--- | :--- | :--- |
| Session cookie name | `ms_session` | `__Host-ms_session` |
| `HttpOnly` | `True` | `True` |
| `Secure` | `False` (HTTP `127.0.0.1` only) | **`True`** (HTTPS required) |
| `SameSite` | `"lax"` | `"lax"` (or `"strict"` if same-site API) |
| `Path` | `"/"` | `"/"` |
| `Domain` | `None` (host-only) | `None` (host-only; required for `__Host-`) |
| `Max-Age` | `absolute_ttl_seconds` (e.g. `86400`) | `absolute_ttl_seconds` |

### CSRF & Origin Protection
- **Mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`):**
  1. Require `X-CSRF-Token` header matching the session's `csrf_token_hash` (via constant-time `hmac.compare_digest()`).
  2. Return the raw CSRF token in the `POST /auth/login` and `GET /auth/me` JSON response (and/or a non-`HttpOnly` `ms_csrf` cookie if preferred by the React/macOS frontend).
  3. Validate `Origin` (fallback `Referer`) against an explicit `ALLOWED_ORIGINS` allowlist in `Settings`.
- **Lifecycle & rotation:**
  - **Login (`POST /auth/login`):** Verify credentials → create fresh `UserSession` (new random opaque token + new CSRF token) → update `user.last_login_at` → record `audit_logs` (`auth.login`) → set `HttpOnly` cookie.
  - **Logout (`POST /auth/logout`):** Set `revoked_at = now()`, `revoked_reason = 'logout'` → clear cookie → record `audit_logs` (`auth.logout`).
  - **Privilege / password change:** Rotate session token (revoke old with `'rotated'` / `'password_change'`, issue new or require re-login).

---

## 6. Authentication & RBAC Dependencies

1. **`get_current_session(request, db) -> UserSession`:**
   - Reads opaque token from cookie → computes SHA-256 hex digest → queries `user_sessions` where `token_hash == digest`, `revoked_at IS NULL`, `idle_expires_at > now`, `absolute_expires_at > now`.
   - Raises `401 Unauthorized` if missing, malformed, revoked, or expired.
   - Throttled sliding update: if `now - last_activity_at >= 5 min`, updates `last_activity_at = now` and `idle_expires_at = min(now + idle_ttl, absolute_expires_at)`.
2. **`get_current_user(session = Depends(get_current_session), db) -> User`:**
   - Loads `User` by `session.user_id`; verifies `user.is_active is True` (else revokes session & raises `401`).
   - Eager-loads roles & permissions cleanly via `User.user_roles -> Role -> RolePermission -> Permission` in one query (`select(Permission.code)` joined through `RolePermission` and `UserRole`) to avoid N+1 queries.
3. **`require_permission(permission_code: str)` dependency factory:**
   - Returns a FastAPI dependency that calls `get_current_user()`, queries effective distinct `Permission.code` set for that user from PostgreSQL, and raises `403 Forbidden` if `permission_code` is missing.
   - Never trusts client-supplied roles or headers.

---

## 7. Database Security Separation

- **Runtime API:** Connects via restricted non-owner runtime role (`makerspace_v2_test_runtime` in test; `makerspace_v2_runtime` on main V2 before production rollout). Needs `SELECT, INSERT, UPDATE` on `user_sessions` (no `DELETE`/`TRUNCATE`).
- **Alembic migrations:** Uses owner/migration role only (`makerspace_v2_user` / `makerspace_v2_test_user`).
- **Integration tests:** Use `makerspace_v2_test_user` for cleanup/setup and `makerspace_v2_test_runtime` for runtime auth verification.
- **No owner credentials** are ever exposed in responses, logs, exceptions, or `audit_logs`.

---

## 8. New Dependencies Required (To Approve Before Phase 7.4.1.2)

- **`pwdlib[argon2]`** — modern Argon2id password hashing (maintained, FastAPI-recommended).
- *(No JWT library needed because sessions are PostgreSQL-backed opaque tokens using Python stdlib `secrets` + `hashlib.sha256` + `hmac.compare_digest`.)*

---

## 9. Unit & PostgreSQL Test Plan

- **Unit tests:** Argon2id hash/verify/rehash, password length policy, token generation/SHA-256 hashing, constant-time CSRF comparison, `Origin` validation, cookie attribute settings (dev vs. prod), RBAC permission set checks.
- **PostgreSQL integration tests (`makerspace_v2_test`):**
  - `user_sessions` CHECKs, `uq_user_sessions_token_hash`, partial indexes, `ON DELETE RESTRICT` on `users`.
  - Full login → `GET /auth/me` → CSRF-protected mutation → logout → reuse rejected (`401`).
  - Expired idle/absolute session rejected (`401`); revoked session rejected (`401`).
  - Inactive user rejected (`401`); unknown email / wrong password return identical generic `401`.
  - Missing/invalid `X-CSRF-Token` or bad `Origin` rejected (`403`).
  - `require_permission()` allows authorized role and rejects unauthorized role (`403`).
  - Runtime role (`makerspace_v2_test_runtime`) succeeds on full auth flow while `audit_logs` remains append-only (`42501`).

---

## 10. Recommended Implementation Sequence

1. **7.4.1.2 — Dependencies & `UserSession` Model + Migration** (`pwdlib[argon2]`, `user_sessions` migration applied to `makerspace_v2_test` first, runtime grants updated).
2. **7.4.1.3 — Security & Session Service** (`core/security.py`, `services/auth.py`, `sanitize_audit_payload()` extended if needed for session keys).
3. **7.4.1.4 — FastAPI Dependencies, CSRF Middleware, Exception Handlers & `/api/v1/auth/*` Endpoints** (`login`, `logout`, `me`).
4. **7.4.1.5 — Full Unit, Integration & Runtime-Role Auth Tests.**

---

## 11. Risks & Unresolved Decisions

- **Decision 1:** Approve adding `pwdlib[argon2]` to `backend/pyproject.toml`.
- **Decision 2:** Confirm exact TTLs (proposed: **60 min idle**, **24 h absolute**, **5 min sliding update throttle**).
- **Decision 3:** Confirm frontend dev origin(s) for CORS/CSRF `ALLOWED_ORIGINS` (e.g., `http://localhost:5173`, `http://127.0.0.1:5173`).
- **Decision 4:** Confirm whether `failed_login_attempts` / `locked_until` columns on `users` should be included in the auth migration or handled via rate limiting first.
- **Decision 5:** Confirm whether CSRF token is returned solely in JSON body (`X-CSRF-Token`) or also mirrored in a readable cookie (`ms_csrf`).

---

## 12. Read-Only Confirmation

No source code, models, migrations, dependencies, tests, `.env`, Docker resources, DB roles, databases, or Git history were modified. **Stopped after creating this design report — awaiting review and approval.**
