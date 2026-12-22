# Phase 7.4.2.3 — User, Role and Permission APIs Security Audit (READ-ONLY)

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Mode:** Strictly read-only security audit (no code, DB, migration, Docker, or Git modifications)  
**Scope:** Phase 7.4.2.2 implementation (`users`, `roles`, `permissions`, `user_roles`, session revocation, CSRF, audit logging, and runtime-role privileges)

---

## 1. Files Inspected

- [`backend/app/core/permissions.py`](file:///d:/Makerspace-Capstone/backend/app/core/permissions.py)
- [`backend/app/api/deps.py`](file:///d:/Makerspace-Capstone/backend/app/api/deps.py)
- [`backend/app/api/users.py`](file:///d:/Makerspace-Capstone/backend/app/api/users.py)
- [`backend/app/api/roles.py`](file:///d:/Makerspace-Capstone/backend/app/api/roles.py)
- [`backend/app/schemas/users.py`](file:///d:/Makerspace-Capstone/backend/app/schemas/users.py)
- [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py)
- [`backend/app/services/auth.py`](file:///d:/Makerspace-Capstone/backend/app/services/auth.py)
- [`backend/app/services/audit.py`](file:///d:/Makerspace-Capstone/backend/app/services/audit.py)
- [`backend/app/core/security.py`](file:///d:/Makerspace-Capstone/backend/app/core/security.py)
- [`infrastructure/sql/001_test_runtime_role_template.sql`](file:///d:/Makerspace-Capstone/infrastructure/sql/001_test_runtime_role_template.sql)

---

## 2. Findings Summary

| ID | Severity | Area | Summary |
| --- | --- | --- | --- |
| **H1** | **High** | Race condition / Self-lockout | `RoleService.remove_role()` performs no row lock (`SELECT ... FOR UPDATE`) before checking `remaining_perms` and deleting from `user_roles`; concurrent role removals can strip all admin access. |
| **M1** | **Medium** | Race condition (TOCTOU) | `RoleService.assign_role()` and `UserService.set_user_status()` read `User` without `FOR UPDATE`, allowing concurrent role assignment to an inactive user. |
| **M2** | **Medium** | Privilege escalation | `RoleService.assign_role()` allows any holder of `roles.assign` to assign **any** role, even one carrying permissions the actor does not hold. |
| **M3** | **Medium** | Search / DoS | `UserService.list_users()` interpolates raw user input into `ILIKE '%...%'` without escaping `\`, `%`, or `_`. |
| **L1** | **Low** | Input validation | `_normalize_email()` accepts malformed values like `@a.b` or `a@.`. |
| **L2** | **Low** | Deactivation edge case | `UserService.set_user_status(is_active=False)` skips session revocation if `user.is_active` is already `False`. |
| **L3** | **Low** | Error mapping precision | `create_user()` catches all `IntegrityError` exceptions as duplicate email/ID instead of checking `sqlstate == "23505"`. |
| **L4** | **Low** | Audit queryability | Role assignments/removals log under `entity_type="user"` because `role`/`user_role` are not in `ENTITY_MODEL_REGISTRY`. |
| **I1** | **Info** | Verified clean | Runtime role `DELETE` privilege is restricted strictly to `public.user_roles`. |
| **I2** | **Info** | Verified clean | Zero password hash, token hash, or CSRF hash exposure; `extra="forbid"` blocks mass assignment; no IDOR found. |

---

## 3. Detailed Findings & Minimal Remediations

### H1 (High) — Missing Row Lock in `RoleService.remove_role()` Self-Lockout Check
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`RoleService.remove_role`)
- **Evidence:** Checks `remaining_perms` via an unlocked `SELECT`, then runs `DELETE FROM user_roles`. Two concurrent requests removing different admin-bearing roles from the same admin (or mutual removal between two admins) can both pass the check before either commits, resulting in self-lockout or zero active admins.
- **Minimal Remediation:** Lock the target `User` row with `SELECT ... FROM users WHERE id = :target_user_id FOR UPDATE` before checking `remaining_perms` and deleting from `user_roles`.

### M1 (Medium) — Concurrent Deactivation vs. Role Assignment TOCTOU
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`RoleService.assign_role`, `UserService.set_user_status`)
- **Evidence:** Both methods load `User` via `UserService.get_user_by_id()` without `FOR UPDATE`. Under concurrency, a role can be assigned to a user who is simultaneously being deactivated, or a `login()` session insert can race with `revoke_all_user_sessions()` (note: `get_current_user` still blocks and revokes the session on the next request because it re-checks `user.is_active`).
- **Minimal Remediation:** Add `for_update: bool = False` to `UserService.get_user_by_id()` and pass `for_update=True` in `set_user_status()`, `assign_role()`, and `remove_role()`.

### M2 (Medium) — `roles.assign` Has No Permission-Subset Guard
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`RoleService.assign_role`)
- **Evidence:** Any user with `roles.assign` can assign any existing role — including roles holding `users.manage_status` or other permissions the actor does not possess.
- **Minimal Remediation:** Either explicitly document that `roles.assign` is a **super-admin-equivalent** permission in MVP, or verify in `assign_role()` that the target role's permissions are a subset of the actor's current permissions.

### M3 (Medium) — Unescaped `ILIKE` Wildcards in `UserService.list_users()`
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`UserService.list_users`)
- **Evidence:** `pattern = f"%{search.strip()}%"` is passed directly to `.ilike(pattern)` without escaping `\`, `%`, or `_`.
- **Minimal Remediation:** Escape `\`, `%`, and `_` in `search.strip()` and pass `escape="\\"` to `.ilike(pattern, escape="\\")`.

### L1 (Low) — Weak Email Format Check
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`_normalize_email`)
- **Evidence:** `"@" not in cleaned or "." not in cleaned.split("@")[-1]` accepts invalid strings such as `"@a.b"` or `"a@."`.
- **Minimal Remediation:** Use a stricter structural check (single `@`, non-empty local part, non-empty domain labels without leading/trailing dots) or Pydantic `EmailStr` if `email-validator` is approved.

### L2 (Low) — Idempotent Deactivation Does Not Sweep Stale Active Sessions
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`UserService.set_user_status`)
- **Evidence:** `revoke_all_user_sessions()` only runs inside `if before_active != is_active:`.
- **Minimal Remediation:** When `not is_active`, optionally call `revoke_all_user_sessions()` even if `before_active` is already `False` so any out-of-band active sessions are cleaned up.

### L3 (Low) — Broad `IntegrityError` Mapping in `UserService.create_user()`
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`UserService.create_user`)
- **Evidence:** Every `IntegrityError` on flush is mapped to `"A user with this email or student/staff ID already exists."`.
- **Minimal Remediation:** Re-raise unexpected `IntegrityError`s unless `getattr(exc.orig, "sqlstate", None) == "23505"`.

### L4 (Low) — Audit Event `entity_type` for Role Operations
- **File:** [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) (`RoleService.assign_role`, `RoleService.remove_role`)
- **Evidence:** Logs `entity_type="user"` with `role_id` / `role_name` in JSONB because `role`/`user_role` are not registered in `ENTITY_MODEL_REGISTRY`. Safe and accurate, though filtering audit logs *by role* requires JSONB queries.
- **Minimal Remediation:** Acceptable for MVP; keep as-is unless role-centric audit queries are added later.

---

## 4. Controls Verified Clean

- **IDOR:** `GET`/`PATCH /api/v1/users/me` strictly operate on `user` from `get_current_user`. All `/api/v1/users/{user_id}*` endpoints enforce admin permissions and UUID validation.
- **Mass Assignment:** All mutation request schemas (`UpdateSelfProfileRequest`, `CreateUserRequest`, `UpdateUserStatusRequest`, `AssignRoleRequest`) set `ConfigDict(extra="forbid")`.
- **Secret Exposure:** No response schema contains `password_hash`, `token_hash`, or `csrf_token_hash`; `record_audit_log()` runs `sanitize_audit_payload()` and no service logs passwords or hashes.
- **CSRF & Origin:** Every mutation endpoint (`PATCH /users/me`, `POST /users`, `PATCH /users/{user_id}/status`, `POST /users/{user_id}/roles`, `DELETE /users/{user_id}/roles/{role_id}`) enforces `require_csrf` (which runs `validate_origin_header()` + constant-time `X-CSRF-Token` check).
- **Transaction Boundaries:** Services never commit independently; routers commit on success and roll back on domain exceptions (`404`/`409`/`422`). Read-only `GET` endpoints call `db.commit()` to persist the 5-minute throttled session `last_activity_at` slide from `get_current_session`.
- **Least-Privilege Runtime Role:** Only `public.user_roles` has `DELETE`; append-only tables (`audit_logs`, `inventory_movements`, `request_reviews`, `booking_events`) remain `SELECT, INSERT` only.

---

## 5. Recommended Next Step
If approved, apply a small hardening pass (Phase 7.4.2.4) covering **H1**, **M1**, **M3**, **L1**, **L2**, and **L3** (and documenting or enforcing **M2**), with zero migrations and zero new dependencies.
