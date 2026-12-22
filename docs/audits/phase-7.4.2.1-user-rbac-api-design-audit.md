# Phase 7.4.2.1 — User, Role and Permission API Design Audit (READ-ONLY)

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Mode:** Strictly read-only audit (no code, DB, migration, Docker, or Git modifications)  
**Target Next Phase:** Phase 7.4.2.2 — User, Role and Permission Service + API Implementation

---

## 1. Files Inspected

- Models: [`backend/app/models/identity.py`](file:///d:/Makerspace-Capstone/backend/app/models/identity.py)
- Security & Auth Core:
  - [`backend/app/core/security.py`](file:///d:/Makerspace-Capstone/backend/app/core/security.py)
  - [`backend/app/core/config.py`](file:///d:/Makerspace-Capstone/backend/app/core/config.py)
- API Layer:
  - [`backend/app/main.py`](file:///d:/Makerspace-Capstone/backend/app/main.py)
  - [`backend/app/api/deps.py`](file:///d:/Makerspace-Capstone/backend/app/api/deps.py)
  - [`backend/app/api/auth.py`](file:///d:/Makerspace-Capstone/backend/app/api/auth.py)
  - [`backend/app/schemas/auth.py`](file:///d:/Makerspace-Capstone/backend/app/schemas/auth.py)
- Services:
  - [`backend/app/services/__init__.py`](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py)
  - [`backend/app/services/auth.py`](file:///d:/Makerspace-Capstone/backend/app/services/auth.py)
  - [`backend/app/services/audit.py`](file:///d:/Makerspace-Capstone/backend/app/services/audit.py)
  - [`backend/app/services/errors.py`](file:///d:/Makerspace-Capstone/backend/app/services/errors.py)
  - [`backend/app/services/guards.py`](file:///d:/Makerspace-Capstone/backend/app/services/guards.py)
  - [`backend/app/services/references.py`](file:///d:/Makerspace-Capstone/backend/app/services/references.py)
- Runtime Role Privileges:
  - [`infrastructure/sql/001_test_runtime_role_template.sql`](file:///d:/Makerspace-Capstone/infrastructure/sql/001_test_runtime_role_template.sql)
- Existing Tests:
  - [`tests/backend/test_identity_models.py`](file:///d:/Makerspace-Capstone/tests/backend/test_identity_models.py)
  - [`tests/backend/test_auth_api.py`](file:///d:/Makerspace-Capstone/tests/backend/test_auth_api.py)
  - [`tests/backend/test_security_hardening.py`](file:///d:/Makerspace-Capstone/tests/backend/test_security_hardening.py)
  - [`tests/integration/test_postgres_auth_flow.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_auth_flow.py)
  - [`tests/integration/test_postgres_group_e_privileges.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_e_privileges.py)

---

## 2. Existing Foundation & Constraints Verified

| Area | Current State |
| --- | --- |
| `users` table | UUID PK (`gen_random_uuid()`), `email` (`VARCHAR(255)` NOT NULL), `full_name` (`VARCHAR(150)` NOT NULL), `password_hash` (`TEXT` NOT NULL), `student_or_staff_id` (`VARCHAR(64)` nullable, **UNIQUE**), `department` (`VARCHAR(100)` nullable), `is_active` (`BOOLEAN` default `true`), `last_login_at`, `created_at`, `updated_at`. |
| Email uniqueness | Case-insensitive unique index `uq_users_email_lower` on `lower(email)`. |
| `roles` table | UUID PK, `name` (`VARCHAR(50)` NOT NULL, UNIQUE), `description`, `created_at`. |
| `permissions` table | UUID PK, `code` (`VARCHAR(100)` NOT NULL, UNIQUE), `description`, `created_at`. |
| `role_permissions` table | Composite PK `(role_id, permission_id)`, `role_id` FK `ON DELETE RESTRICT`, `permission_id` FK `ON DELETE CASCADE`, `created_at`. |
| `user_roles` table | Composite PK `(user_id, role_id)`, `user_id` FK `ON DELETE RESTRICT`, `role_id` FK `ON DELETE RESTRICT`, `assigned_by` FK `ON DELETE SET NULL`, `assigned_at`. Index `ix_user_roles_role_id`. **No soft-delete column.** |
| Password hashing | `hash_password()` in `core/security.py` enforces 12–128 chars and returns Argon2id hash via `pwdlib[argon2]`. |
| Audit logging | `record_audit_log()` validates canonical `entity_type` via `ENTITY_MODEL_REGISTRY` and recursively rejects sensitive keys (`password`, `password_hash`, `token`, `secret`, etc.) via `sanitize_audit_payload()`. |
| Auth & RBAC deps | `get_current_session`, `get_current_user` (revokes session if `not user.is_active`), `require_csrf` (Origin + constant-time `X-CSRF-Token`), `require_permission(code)` (queries DB live on every request). |
| Service error taxonomy | `ServiceError`, `NotFoundError`, `ValidationError`, `InactiveUserError`, `ConflictError`, `AuthenticationError`. **No global HTTP exception handler yet.** |

---

## 3. Critical Gaps & Security Risks

### G1 — CRITICAL BLOCKER: Runtime Role Lacks `DELETE` on `public.user_roles`
In [`infrastructure/sql/001_test_runtime_role_template.sql`](file:///d:/Makerspace-Capstone/infrastructure/sql/001_test_runtime_role_template.sql#L32-L54), `makerspace_v2_test_runtime` is granted only `SELECT, INSERT, UPDATE` on `public.user_roles`. Because `user_roles` has no `is_active`/`revoked_at` column, hard-deleting a role assignment via the runtime role will fail with PostgreSQL SQLSTATE `42501` (`InsufficientPrivilege`).

- **Recommended smallest safe fix (Option A — no migration):** Explicitly grant `DELETE` **only** on `public.user_roles` to the runtime role (update `001_test_runtime_role_template.sql` and apply via owner role when approved). Keep `DELETE` revoked on all other 24 tables.
- **Alternative (Option B — migration):** Add `revoked_at`/`revoked_by` soft-removal columns to `user_roles` and redesign the composite PK / partial unique index and `AuthService.get_user_roles_and_permissions()`. Larger blast radius; **not recommended** for MVP.

### G2 — Missing `revoke_all_user_sessions()` Helper
`AuthService.revoke_session()` only revokes a single `UserSession`. When an admin deactivates a user, **all** active sessions for that user must be revoked atomically in the same transaction (`revoked_at = max(now, created_at)`, `revoked_reason = 'user_deactivated'`), with an audit log entry.

### G3 — `ENTITY_MODEL_REGISTRY` Missing `role` / `permission` / `user_role`
In [`backend/app/services/references.py`](file:///d:/Makerspace-Capstone/backend/app/services/references.py#L29-L44), `"user"` and `"user_session"` are registered, but `"role"`, `"permission"`, and `"user_role"` are not.
- For MVP user/role assignment audit logs, use `entity_type="user"`, `entity_id=target_user.id` with `after_data={"role_id": str(role.id), "role_name": role.name}` — works immediately with zero registry change.

### G4 — No Canonical Permission Code Constants / Naming Drift
Existing tests mix colon and dot notation:
- [`test_identity_models.py`](file:///d:/Makerspace-Capstone/tests/backend/test_identity_models.py#L103): `"requests:approve"`
- [`test_auth_api.py`](file:///d:/Makerspace-Capstone/tests/backend/test_auth_api.py#L61) & [`test_postgres_auth_flow.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_auth_flow.py#L67): `"booking.create"`, `"booking.approve"`

Adopt canonical **dot-separated** permission codes (consistent with `auth.login` / `auth.logout` audit actions) in a single module constant set before implementing endpoints:
- `users.read`
- `users.create`
- `users.manage_status`
- `roles.read`
- `roles.assign`

### G5 — Self-Lockout & Privilege-Escalation Protections
- **Self-deactivation block:** An admin must not be allowed to deactivate their own account (`actor_id == target_user.id`) via `PATCH /api/v1/users/{user_id}/status`.
- **Self-role-removal guard:** Block an admin from removing a role from themselves if it would remove their own `roles.assign` or `users.manage_status` permission (or require another active admin to hold it).
- **Mass assignment prevention:** `PATCH /api/v1/users/me` must use an explicit allowlist Pydantic schema permitting **only** `full_name` and `department`. Never accept `email`, `is_active`, `password_hash`, `roles`, or `student_or_staff_id` on self-update.
- **No role/permission mutation endpoints in MVP:** Creating/editing/deleting `roles` and `permissions` rows is out of scope for Phase 7.4.2; roles and permissions are read-only via the API.

### G6 — Missing Non-Empty DB CHECK Constraints on `users.email` / `users.full_name`
`users` has `NOT NULL` on `email` and `full_name`, but no `length(btrim(...)) > 0` CHECK constraint. Validate non-empty trimmed strings and basic email format in Pydantic schemas and the service layer.

### G7 — Uniqueness & Error-Leak Prevention
- Normalize `email = email.strip().lower()` before lookup/insert.
- Normalize `student_or_staff_id = val.strip() if val else None`.
- Pre-check for duplicate `lower(email)` and `student_or_staff_id`, **and** catch `IntegrityError` to roll back cleanly and map to `409 Conflict` without leaking raw SQL/constraint internals.
- Never include `password`, `password_hash`, or raw session tokens in responses or `record_audit_log()` payloads.

### G8 — CSRF & Origin Enforcement on All Mutations
All state-changing endpoints (`POST`, `PATCH`, `DELETE`) must depend on `require_csrf` (which runs both `validate_origin_header()` and constant-time `X-CSRF-Token` verification).

### G9 — No User/RBAC Service Exists Yet
Only `AuthService` exists. Introduce a dedicated `UserService` (`backend/app/services/users.py`) and `RoleService` (or keep read-only role/permission queries + assignment methods in `UserService` / `rbac.py`) that follow the established convention: **never commit inside service methods**, accept `db: Session`, record audit logs in the same transaction, and raise `ServiceError` subclasses.

---

## 4. Proposed Smallest Safe API Scope

All endpoints are mounted under `/api/v1` and never expose `password_hash`, `token_hash`, or `csrf_token_hash`.

| # | Method & Path | Auth / Permission | CSRF | Behavior |
| --- | --- | --- | --- | --- |
| 1 | `GET /api/v1/users/me` | `get_current_user` | No | Return authenticated user profile (`id`, `email`, `full_name`, `student_or_staff_id`, `department`, `is_active`, `last_login_at`, `created_at`, `updated_at`). |
| 2 | `PATCH /api/v1/users/me` | `get_current_user` | **Yes** | Self-update allowlist fields **only**: `full_name`, `department`. Reject empty/whitespace-only `full_name`. Audit `user.profile_updated`. |
| 3 | `GET /api/v1/users` | `require_permission("users.read")` | No | Paginated admin list (`limit` 1–100 default 20, `offset >= 0`). Optional filters: `is_active` (bool), `role` (role name), `q` (case-insensitive substring on `email`, `full_name`, `student_or_staff_id`). Returns `{items, total, limit, offset}`. |
| 4 | `GET /api/v1/users/{user_id}` | `require_permission("users.read")` | No | Fetch single user with assigned roles. Returns `404` if missing. |
| 5 | `POST /api/v1/users` | `require_permission("users.create")` | **Yes** | Create user with `email`, `full_name`, `password` (validated by `hash_password()` 12–128 chars), optional `student_or_staff_id`, optional `department`. Returns `201`. Duplicate email / ID → `409`. Audits `user.created` (no password/hash). |
| 6 | `PATCH /api/v1/users/{user_id}/status` | `require_permission("users.manage_status")` | **Yes** | Activate or deactivate user (`is_active: bool`, optional `reason`). Rejects self-deactivation (`409`). When setting `is_active=False`, atomically revokes **all** active `user_sessions` for that user (`revoked_reason="user_deactivated"`). Audits `user.activated` / `user.deactivated`. |
| 7 | `GET /api/v1/roles` | `require_permission("roles.read")` | No | List all roles ordered by `name` with their assigned permission codes. |
| 8 | `GET /api/v1/permissions` | `require_permission("roles.read")` | No | List all permissions ordered by `code`. |
| 9 | `POST /api/v1/users/{user_id}/roles` | `require_permission("roles.assign")` | **Yes** | Assign `role_id` to `user_id` with `assigned_by=actor.id`. Duplicate assignment → `409`. Rejects inactive target user (`409`) or missing user/role (`404`). Audits `user.role_assigned`. |
| 10 | `DELETE /api/v1/users/{user_id}/roles/{role_id}` | `require_permission("roles.assign")` | **Yes** | Remove role assignment from `user_id`. Guards against self-removal of admin permissions (`409`). Missing assignment → `404`. Audits `user.role_removed`. **Requires G1 `DELETE` privilege on `public.user_roles`.** |

**Explicitly Out of Scope for Phase 7.4.2 (keep MVP minimal):**
- Creating, editing, or deleting `roles` or `permissions` records.
- Email-change flow or password-reset/change-password flow (separate security phase).
- Hard-deleting users (users are soft-deactivated only to preserve FK history).
- Bulk CSV user import or self-registration.

---

## 5. Required Tests

### Unit Tests (`tests/backend/test_users_rbac_api.py`)
1. Self-update schema strictly ignores/rejects forbidden fields (`email`, `is_active`, `password_hash`, `roles`, `student_or_staff_id`).
2. User creation schema validates email normalization, non-empty `full_name`, and password policy (12–128 chars).
3. Response schemas never serialize `password_hash`, `token_hash`, or `csrf_token_hash`.
4. Pagination bounds enforce `1 <= limit <= 100` and `offset >= 0`.
5. Canonical permission constants follow dot-separated naming with no duplicates.

### PostgreSQL Integration Tests (`tests/integration/test_postgres_users_rbac_api.py`, using `makerspace_v2_test_runtime`)
1. `GET /api/v1/users/me` returns profile; `PATCH /api/v1/users/me` updates `full_name`/`department`, writes `audit_logs`, and rejects missing/invalid CSRF (`403`).
2. `GET /api/v1/users` enforces `users.read` (`403` without permission), paginates accurately, and filters by `is_active`, `role`, and `q`.
3. `POST /api/v1/users` creates user with Argon2id hash (never echoed in response or audit log), rejects weak password (`422`), rejects duplicate case-insensitive `email` (`409`), and rejects duplicate `student_or_staff_id` (`409`).
4. `PATCH /api/v1/users/{user_id}/status` blocks self-deactivation (`409`), deactivates target user, **revokes all active sessions** of that user (subsequent `/auth/me` returns `401`), and writes audit record; reactivation allows fresh login.
5. `GET /api/v1/roles` and `GET /api/v1/permissions` enforce `roles.read` (`403` without permission).
6. `POST /api/v1/users/{user_id}/roles` enforces `roles.assign` & CSRF, prevents duplicates (`409`), rejects inactive user (`409`), records `assigned_by`, and writes audit log; new permission takes effect immediately.
7. `DELETE /api/v1/users/{user_id}/roles/{role_id}` enforces `roles.assign` & CSRF, prevents self-lockout (`409`), revokes role immediately (next request returns `403`), and succeeds **as `makerspace_v2_test_runtime`** after G1 privilege update.
8. Audit-log verification: confirm no sensitive fields appear in `audit_logs.before_data`/`after_data` across all user/role mutations.
9. Cleanup verification: all tests leave `TABLES_CHECKED=25 TOTAL_ROWS=0`.

---

## 6. Recommended Implementation Sequence

1. **Approval gate — G1 runtime-role privilege:** Approve updating `infrastructure/sql/001_test_runtime_role_template.sql` to grant `DELETE` strictly on `public.user_roles` to `makerspace_v2_test_runtime` (no migration, no other table gets `DELETE`).
2. **Canonical permission constants & `revoke_all_user_sessions()`:** Add canonical dot-separated permission constants and extend `AuthService` with `revoke_all_user_sessions()`.
3. **Service layer:** Create `backend/app/services/users.py` (`UserService` / `RoleService`) with transactional audit logging, case-insensitive email/ID conflict handling, self-deactivation & self-lockout guards, and zero internal commits.
4. **Pydantic schemas:** Create `backend/app/schemas/users.py` with explicit allowlists and zero secret fields.
5. **FastAPI routers:** Create `backend/app/api/users.py` and `backend/app/api/roles.py`; wire both under `/api/v1` in `backend/app/main.py` with `require_permission(...)` and `require_csrf`.
6. **Tests & verification:** Add unit and PostgreSQL runtime-role integration tests; run Ruff, full unit suite, full integration suite, and verify `TABLES_CHECKED=25 TOTAL_ROWS=0`.
7. **Results report:** Record results in `docs/audits/phase-7.4.2.2-user-rbac-api-results.md`.
