# Phase 7.4.3 — Projects APIs Results

**Repository:** `D:/Makerspace-Capstone`  
**Branch:** `develop`  
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, runtime role `makerspace_v2_test_runtime`, owner `makerspace_v2_test_user`)  
**Alembic Revision:** `9a9a7e530518` (zero migrations, zero new dependencies, zero grant changes)  
**Status:** COMPLETE & VERIFIED

---

## 1. Design Decisions & Existing Infrastructure Reused
- **No schema change needed:** Existing `ck_projects_valid_status` permits `('proposed', 'active', 'on_hold', 'completed', 'cancelled')`. Admin **approve** transitions `proposed -> active` (audit `project.approved`); admin **reject** transitions `proposed -> cancelled` with `cancelled_at` and `reason` (audit `project.rejected`).
- **Least-privilege compatibility:** Member removal uses soft-deactivation (`is_active=False`, `left_at=now`) and planned resource updates use `UPDATE`. No `DELETE` privilege required on `projects`, `project_members`, or `project_resources`.
- **Reused existing `ProjectService` methods:** `create_project`, `transfer_lead`, `add_member`, `add_planned_resource`, `complete_project`, and `cancel_project`.

---

## 2. Files Added / Modified

### New Files
- [`backend/app/schemas/projects.py`](file:///d:/Makerspace-Capstone/backend/app/schemas/projects.py) — strict `extra="forbid"` request schemas and public response models.
- [`backend/app/api/projects.py`](file:///d:/Makerspace-Capstone/backend/app/api/projects.py) — 11 FastAPI endpoints under `/api/v1/projects`.
- [`tests/backend/test_projects_api.py`](file:///d:/Makerspace-Capstone/tests/backend/test_projects_api.py) — 3 unit tests for permission constants and request validation.
- [`tests/integration/test_postgres_projects_api.py`](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_projects_api.py) — full end-to-end runtime-role & concurrency integration test.

### Modified Files
- [`backend/app/core/permissions.py`](file:///d:/Makerspace-Capstone/backend/app/core/permissions.py) — added `projects.create`, `projects.read_all`, `projects.approve`, `projects.manage` (`PROJECT_PERMISSIONS`).
- [`backend/app/services/projects.py`](file:///d:/Makerspace-Capstone/backend/app/services/projects.py) — added unique-violation (`23505`) mapping on `create_project` plus `get_project_by_id`, `is_active_member`, `list_projects` (LIKE-escaped), `approve_project`, `reject_project`, `update_status`, `remove_member` (soft-remove), and `update_planned_resource`.
- [`backend/app/main.py`](file:///d:/Makerspace-Capstone/backend/app/main.py) — registered `projects_router` under `/api/v1`.

---

## 3. Endpoints Implemented (`/api/v1/projects`)

| Method & Path | Authorization | CSRF | Notes |
| --- | --- | --- | --- |
| `POST /api/v1/projects` | `projects.create` | Yes | Starts as `proposed`; creator is initial lead; duplicate `code` → `409`. |
| `GET /api/v1/projects` | Authenticated | No | Paginated (`limit` 1–100, `offset >= 0`); filters `status`, `lead_id`, LIKE-escaped `q`; non-`read_all` users see only their own/joined projects. |
| `GET /api/v1/projects/{project_id}` | `projects.read_all` or active member/lead | No | Returns detail with active members and planned resources. |
| `POST /api/v1/projects/{project_id}/approve` | `projects.approve` | Yes | `proposed -> active`; blocks self-approval (`403`); non-`proposed` → `409`. |
| `POST /api/v1/projects/{project_id}/reject` | `projects.approve` | Yes | `proposed -> cancelled`; blocks self-rejection (`403`); sets `cancelled_at`. |
| `PATCH /api/v1/projects/{project_id}/status` | `projects.manage` | Yes | Allowed: `active <-> on_hold`, `active/on_hold -> completed`, `open -> cancelled`. Rejects invalid transitions & terminal projects (`409`). |
| `POST /api/v1/projects/{project_id}/lead` | Lead or `projects.manage` | Yes | Atomic lead transfer + active `project_members` sync. |
| `POST /api/v1/projects/{project_id}/members` | Lead or `projects.manage` | Yes | Adds `member`/`supervisor` (use `/lead` for lead). Duplicate → `409`. |
| `DELETE /api/v1/projects/{project_id}/members/{member_user_id}` | Lead or `projects.manage` | Yes | Soft-removes non-lead member; blocks removing active lead (`409`). |
| `POST /api/v1/projects/{project_id}/resources` | Active member/lead or `projects.manage` | Yes | Adds planned BOM resource; non-consumable integer check (`422`); duplicate → `409`. |
| `PATCH /api/v1/projects/{project_id}/resources/{resource_id}` | Active member/lead or `projects.manage` | Yes | Updates `planned_qty` / `notes` on open projects. |

---

## 4. Verification Results

| Check | Command | Result |
| --- | --- | --- |
| Ruff lint | `uv run --project backend ruff check backend/app backend/alembic tests/backend tests/integration` | `All checks passed!` |
| Backend unit tests | `uv run --project backend pytest -c backend/pyproject.toml tests/backend` | `123 passed, 1 warning in 2.60s` |
| PostgreSQL integration tests | `uv run --project backend pytest -c backend/pyproject.toml tests/integration -v` | `173 passed, 1 warning in 10.66s` |
| DB identity & cleanup | Read-only check against `makerspace_v2_test` | `DB: ('makerspace_v2_test', 'makerspace_v2_test_user')`, `ALEMBIC_REVISION: 9a9a7e530518`, `TABLES_CHECKED=25 TOTAL_ROWS=0` |

**Note on warnings:** Single pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py:1`.

---

## 5. Safety Boundaries
- Main `makerspace_v2` database, V1 (`5432`), `.env`, Docker resources, dependencies, migrations, DB roles, and Git history were untouched.
