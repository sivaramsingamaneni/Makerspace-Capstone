# Phase 7.4.2.4 — User/RBAC Security Remediation Results

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Audit Reference:** [`phase-7.4.2.3-user-rbac-security-audit.md`](file:///d:/Makerspace-Capstone/docs/audits/phase-7.4.2.3-user-rbac-security-audit.md)  
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`)  
**Alembic Revision:** `9a9a7e530518` (zero migrations, zero new dependencies)  
**Status:** COMPLETE & VERIFIED

---

## 1. Findings Remediated

| Finding | Fix Applied | File(s) |
| --- | --- | --- |
| **H1** (High) | `RoleService.remove_role()` now locks the target `users` row (`SELECT ... FOR UPDATE`) followed by `user_roles` rows in ascending `role_id` order before evaluating `remaining_perms` and deleting. Concurrent removal of two admin-bearing roles allows exactly one to succeed and blocks the second with `409 Conflict`. | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **M1** (Medium) | Added `for_update: bool = False` to `UserService.get_user_by_id()` and enabled `for_update=True` in `set_user_status()`, `assign_role()`, and `remove_role()` using consistent lock ordering (`users` first, then `user_roles` ascending `role_id`). | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **M2** (Medium) | Added `AuthorizationError` (`403 Forbidden`) and enforced a permission-subset check in `RoleService.assign_role()`: actors cannot assign a role containing permissions they do not personally hold. | [`backend/app/services/errors.py`](file:///d:/Makerspace-Capstone/backend/app/services/errors.py), [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py), [`backend/app/api/users.py`](file:///d:/Makerspace-Capstone/backend/app/api/users.py) |
| **M3** (Medium) | Added `_escape_like_pattern()` escaping `\`, `%`, and `_` and passed `escape="\\"` to `.ilike()` in `UserService.list_users()`. | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **L1** (Low) | Replaced weak email check with strict structural validation in `_normalize_email()` (no whitespace, single `@`, local part ≤ 64 chars with no leading/trailing/consecutive dots, valid domain labels with at least one dot). | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **L2** (Low) | `UserService.set_user_status(is_active=False)` now always calls `AuthService.revoke_all_user_sessions()` even when `user.is_active` is already `False`, sweeping stale out-of-band active sessions. | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **L3** (Low) | Added `_is_unique_violation()` checking `sqlstate == "23505"`; `create_user()` and `assign_role()` map only PostgreSQL unique violations to `ConflictError` (`409`) and re-raise unexpected `IntegrityError`s. | [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |
| **L4** (Low) | Registered `"role": Role` and `"permission": Permission` in `ENTITY_MODEL_REGISTRY`. `user.role_assigned` and `user.role_removed` audit entries now use canonical `entity_type="role"`, `entity_id=role.id` with `target_user_id` recorded in JSONB. | [`backend/app/services/references.py`](file:///d:/Makerspace-Capstone/backend/app/services/references.py), [`backend/app/services/users.py`](file:///d:/Makerspace-Capstone/backend/app/services/users.py) |

Also exported `AuthorizationError` from [`backend/app/services/__init__.py`](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py).

---

## 2. Tests Added

- **Unit tests** ([`tests/backend/test_users_rbac_api.py`](file:///d:/Makerspace-Capstone/tests/backend/test_users_rbac_api.py)):
  - `test_escape_like_pattern_neutralizes_wildcards` (M3)
  - `test_normalize_email_rejects_malformed_addresses` (L1)
  - `test_entity_registry_includes_role_and_permission` (L4)
- **PostgreSQL runtime-role concurrency & regression test** ([`tests/integration/test_postgres_users_rbac_api.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_users_rbac_api.py)):
  - `test_security_remediation_h1_m1_m2_m3_l2_l4`:
    - **H1:** Two concurrent threads attempting to remove both admin-bearing roles from the same admin → exactly one `"removed"` and one `"blocked"` (`ConflictError`).
    - **M2:** Actor with `roles.assign` only cannot assign a role containing `users.manage_status` (`AuthorizationError`).
    - **M3:** Searching `"100%_"` and `"%"` matches only the literal user record.
    - **L2:** Calling `set_user_status(is_active=False)` on an already-inactive user sweeps a stale active `UserSession` (`swept == 1`).
    - **L4:** Verifies `user.role_removed` audit row uses `entity_type="role"` and `entity_id in (role_a_id, role_b_id)`.

---

## 3. Verification Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `120 passed, 1 warning in 2.45s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration -v` | `172 passed, 1 warning in 7.40s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |

**Note on warnings:** Single pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1`.

---

## 4. Safety Boundaries
- Main `makerspace_v2` database, V1 (`5432`), `.env`, Docker resources, dependencies, migrations, DB roles, and Git history were untouched.
