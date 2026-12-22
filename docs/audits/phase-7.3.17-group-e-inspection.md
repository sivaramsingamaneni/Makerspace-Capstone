# Phase 7.3.17 — Group E: Database Least Privilege Inspection

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only inspection — no roles, grants, tables, migrations, `.env`, Docker resources, code, or tests were modified.  
**Target Inspected:** `makerspace_v2_test` (`127.0.0.1:5433`, read-only metadata queries as `makerspace_v2_test_user`). No credentials or `.env` values were read or displayed.

---

## 1. Current Role, Ownership & Grant Structure

### Roles (Non-`pg_*` roles in V2 PostgreSQL cluster)

| Role | `rolsuper` | `rolcreaterole` | `rolcreatedb` | `rolcanlogin` | `rolbypassrls` | Database Owned |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `makerspace_v2_user` | **`True`** | **`True`** | **`True`** | `True` | **`True`** | `makerspace_v2` |
| `makerspace_v2_test_user` | `False` | `False` | `False` | `True` | `False` | `makerspace_v2_test` |

### Schema & Table Ownership (`makerspace_v2_test`)
- **`public` schema owner:** `pg_database_owner` (resolves to `makerspace_v2_test_user`).
- **Table owner for all 24 app tables + `alembic_version`:** `makerspace_v2_test_user`.
- **No separate runtime application role exists** on either `makerspace_v2` or `makerspace_v2_test`.
- **Current grants on `audit_logs` & `inventory_movements`:** `makerspace_v2_test_user` holds `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER` (all `is_grantable = YES`) by virtue of table ownership.
- **Default privileges (`pg_default_acl`):** None configured.
- **Triggers on `audit_logs` / `inventory_movements`:** None (`[]`).
- **Sequences:** None required for application inserts — all 24 tables use `UUID` primary keys with `gen_random_uuid()`.

---

## 2. Runtime & Migration Connection Architecture

- [config.py](file:///d:/Makerspace-Capstone/backend/app/core/config.py) currently exposes only two URLs:
  - `database_url` (`POSTGRES_*`) — used by **both** the FastAPI runtime ([database.py](file:///d:/Makerspace-Capstone/backend/app/core/database.py)) **and** Alembic ([env.py](file:///d:/Makerspace-Capstone/backend/alembic/env.py)).
  - `test_database_url` (`TEST_POSTGRES_*`) — used by `tests/integration/conftest.py` and `alembic -x target=test`.
- [.env.example](file:///d:/Makerspace-Capstone/.env.example) documents `POSTGRES_*` and `TEST_POSTGRES_*` only.
- **Privilege escalation risk:** Because `makerspace_v2_user` is a **superuser** and is currently shared by both migrations and runtime API code, any runtime compromise grants unrestricted `DROP`, `TRUNCATE`, `ALTER`, `UPDATE`/`DELETE` on `audit_logs`/`inventory_movements`, and cross-database access.

---

## 3. Actual Runtime Permission Requirements by Table

All services in `backend/app/services/` were inspected: **zero** legitimate runtime workflows execute `UPDATE` or `DELETE` on `audit_logs` or `inventory_movements` (or `request_reviews` / `booking_events`).

| Table Group | Required Runtime Grants | Notes |
| :--- | :--- | :--- |
| `audit_logs`, `inventory_movements` | **`SELECT`, `INSERT` only** | Strictly append-only. No `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`. |
| `request_reviews`, `booking_events` | **`SELECT`, `INSERT` only** | Also append-only by design (good defense-in-depth candidate). |
| `notifications` | `SELECT`, `INSERT`, `UPDATE` | `UPDATE` required for `NotificationService.mark_as_read()` (`is_read`, `read_at`). |
| Operational tables (`resources`, `resource_assets`, `resource_requests`, `resource_request_items`, `resource_allocations`, `resource_returns`, `machine_bookings`, `booking_extensions`, `damage_reports`, `maintenance_records`, `projects`, `project_members`, `project_resources`, `categories`, `users`, `roles`, `permissions`, `role_permissions`, `user_roles`) | `SELECT`, `INSERT`, `UPDATE` | `DELETE` not required by runtime workflows (history preserved via status/soft-deactivation and `ON DELETE RESTRICT`). |
| `alembic_version` | None (or `SELECT` only) | Migration-role only. |
| Schema `public` | `USAGE` only | No `CREATE` privilege for runtime role. |

---

## 4. Recommended Least-Privilege & Append-Only Design

### Why Grants/Ownership Separation (Primary) > Revoking from Owner
In PostgreSQL, a table owner **always** retains `ALL` privileges (or can re-grant them to itself) and can disable triggers. Therefore, append-only enforcement **requires role separation**:

1. **Migration / Owner Role (unchanged):** Owns the database and tables; runs Alembic migrations and test cleanup only.
2. **Dedicated Non-Owner Runtime Role (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION LOGIN`):**
   - Test DB: `makerspace_v2_test_runtime` (leaves `makerspace_v2_test_user` intact so all 157 existing integration tests and fixture cleanups continue passing!).
   - App DB (operational rollout): `makerspace_v2_runtime` (separate from `makerspace_v2_user`).
3. **Explicit Grants (run by DB owner/superuser):**
   - `REVOKE CREATE ON SCHEMA public FROM PUBLIC;`
   - `GRANT USAGE ON SCHEMA public TO <runtime_role>;`
   - `GRANT SELECT, INSERT ON audit_logs, inventory_movements, request_reviews, booking_events TO <runtime_role>;`
   - `GRANT SELECT, INSERT, UPDATE ON <other 20 domain tables> TO <runtime_role>;`
   - **No** `UPDATE`/`DELETE`/`TRUNCATE` on append-only tables, **no** `DELETE` on domain tables, **no** access to `alembic_version`.
   - Configure `ALTER DEFAULT PRIVILEGES FOR ROLE <owner_role> IN SCHEMA public` so future tables do not silently receive unsafe grants.
4. **Optional Defense-in-Depth Trigger (Deferred):** A `BEFORE UPDATE OR DELETE` trigger raising an exception on `audit_logs` / `inventory_movements` is optional and **not required** once the runtime role lacks those grants.
5. **Configuration Separation (Deferred / Small Update When Approved):** Support optional `APP_POSTGRES_USER` / `APP_POSTGRES_PASSWORD` (or `RUNTIME_*`) in `config.py` so runtime API traffic and Alembic migrations use distinct credentials.

---

## 5. Proposed PostgreSQL Verification Test Plan (`test_postgres_group_e_privileges.py`)

Authenticated as the **non-owner runtime role** (`makerspace_v2_test_runtime`):
1. Runtime role can `SELECT` and `INSERT` into `audit_logs` and `inventory_movements`.
2. Runtime role can perform legitimate `SELECT`, `INSERT`, and `UPDATE` workflows (e.g., `ProjectService`, `NotificationService.mark_as_read`, `InventoryService.apply_movement`).
3. Runtime role **cannot** `UPDATE` or `DELETE` `audit_logs` (`42501 insufficient_privilege`).
4. Runtime role **cannot** `UPDATE` or `DELETE` `inventory_movements` (`42501 insufficient_privilege`).
5. Runtime role **cannot** `TRUNCATE` `audit_logs` or `inventory_movements`, `CREATE` tables in `public`, or modify `alembic_version` (`42501`).
6. Runtime role has **no** superuser/createrole/createdb/bypassrls attributes and **no** unintended membership in the owner role.
7. Owner/migration role (`makerspace_v2_test_user`) retains full schema and migration privileges.

---

## 6. Deployment & Rollback Implications

- **No Alembic migration required** — role creation and `GRANT`/`REVOKE` scripts belong in version-controlled SQL under `infrastructure/` (never hardcoding passwords).
- **Rollback:** `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM <runtime_role>; REVOKE USAGE ON SCHEMA public FROM <runtime_role>; DROP ROLE <runtime_role>;` (leaves all tables, data, and owner roles completely untouched).
- **Unresolved risk until deployed:** Until `makerspace_v2_runtime` is provisioned and wired into `.env` / `config.py` for the main V2 DB, the main V2 API still connects as superuser `makerspace_v2_user`.

---

## 7. Inspection Status

Read-only inspection complete. **Stopped before changing any roles, grants, configuration, or migrations** — awaiting explicit approval to proceed.
