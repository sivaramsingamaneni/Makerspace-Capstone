# Phase 7.3.15 — Group C: Returns, Damage & Maintenance Consistency Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — zero migrations added)
**Inspection Report:** [phase-7.3.15-group-c-inspection.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.15-group-c-inspection.md)

---

## 1. Files Created / Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| [damage.py](file:///d:/Makerspace-Capstone/backend/app/services/damage.py) | Created | `DamageReportService.create_damage_report()` (**X6**) and `DamageReportService.resolve_damage_report()` (**M6**). |
| [maintenance.py](file:///d:/Makerspace-Capstone/backend/app/services/maintenance.py) | Modified | Added `damage_report_id` asset/resource validation (**X13**) to `schedule_maintenance()` and added `complete_maintenance()` (**X5**, **M6**). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exported `DamageReportService`. |
| [test_group_c_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_group_c_services.py) | Created | 2 focused unit tests covering input guards for damage reports and maintenance completion. |
| [test_postgres_group_c_services.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_c_services.py) | Created | 4 PostgreSQL runtime tests including both operation orders and genuine two-session concurrency test. |

---

## 2. Implementation Summary

- **X5 — Inspection-gated maintenance completion (`MaintenanceService.complete_maintenance`):**
  - Acquires `lock_assets()` before locking `MaintenanceRecord` (`FOR UPDATE`).
  - Only `inspection_outcome == 'passed'` permits restoring `resource_assets.status = 'available'` and decrementing `resources.unavailable_qty` via `InventoryService.apply_movement(..., 'maintenance_complete')`.
  - `failed` and `conditional_hold` keep the asset unavailable (`maintenance`).
  - Blocks restoring the asset if another unresolved `DamageReport` (`open`, `investigating`, `repairing`) or active `MaintenanceRecord` (`planned`, `in_progress`) exists.
- **X6 — Damage report reference consistency (`DamageReportService.create_damage_report`):**
  - Locks `asset_id` via `lock_assets()` (when set) and validates `allocation.resource_id`, `allocation.resource_type`, `allocation.asset_id`, `ret.resource_id`, `ret.resource_type`, `ret.asset_id`, and `ret.allocation_id == allocation_id`.
- **X13 — Damage-linked maintenance consistency (`MaintenanceService.schedule_maintenance`):**
  - When `damage_report_id` is supplied, validates matching `resource_id`, `resource_type`, and `asset_id`.
- **M6 — Safe partial damage resolution (`DamageReportService.resolve_damage_report`):**
  - Acquires `lock_assets()` before locking `DamageReport` (`FOR UPDATE`).
  - Requires terminal status (`resolved`/`written_off`), non-empty `resolution_notes`, and `resolved_at >= reported_at`.
  - Only restores the asset when `restore_asset_if_clear=True`, `status == 'resolved'`, and zero other unresolved `damage_reports` or active `maintenance_records` exist.
- **Transaction discipline:** No service commits independently; audit logs and notifications participate in the caller's transaction.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 2 new Group C tests) | **83 passed in 3.41s** (81 prior + 2 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration/test_postgres_group_c_services.py` | **4/4 passed in 0.69s** | 0 |
| `tests/integration` (complete suite) | **154 passed in 3.51s** (150 prior + 4 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### Genuine Two-Session Concurrency Outcome
- `test_concurrent_damage_resolution_and_maintenance_completion` executed both `resolve_damage_report(..., restore_asset_if_clear=True)` and `complete_maintenance(..., inspection_outcome='passed')` concurrently across two independent `Session(pg_engine)` threads. Both committed cleanly (`["ok", "ok"]`), the asset transitioned to `available` once, `unavailable_qty` reached `0`, and **exactly 1** `maintenance_complete` `InventoryMovement` was recorded.

---

## 4. Database Identity, Cleanup & Safety Confirmation

- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker containers/volumes, dependencies, DB roles, and Git history.
- **Scope boundary:** Groups F2, E, and G were not implemented; Groups A, B, and D remain green.
