# Phase 7.3.15 — Group C: Returns, Damage & Maintenance Consistency Inspection

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Read-only inspection prior to Group C implementation (`X5`, `X6`, `X13`, `M6`).  
**No application code, models, migrations, tests, databases, `.env`, Docker resources, DB roles, or Git state were modified.**

---

## 1. Existing Protections Discovered

### A. Models & Initial Migration (`b6da89723292`)
- **`damage_reports`** ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py)):
  - `DAMAGE_SEVERITIES = ('low', 'medium', 'high', 'critical')`
  - `DAMAGE_STATUSES = ('open', 'investigating', 'repairing', 'resolved', 'written_off')`
  - Composite FKs (`ON DELETE RESTRICT`):
    - `(resource_id, resource_type) → resources(id, resource_type)`
    - `(asset_id, resource_id) → resource_assets(id, resource_id)`
    - `(allocation_id, resource_id, resource_type) → resource_allocations(id, resource_id, resource_type)`
    - `(return_id, resource_id, resource_type) → resource_returns(id, resource_id, resource_type)`
  - `ck_damage_reports_resolved_requires_details` enforces `resolved_at`, `resolved_by`, and non-empty `resolution_notes` when `status IN ('resolved', 'written_off')`.
  - `ck_damage_reports_resolved_after_reported` enforces `resolved_at >= reported_at`.
- **`maintenance_records`** ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py)):
  - `INSPECTION_OUTCOMES = ('passed', 'failed', 'conditional_hold')`
  - Composite FK `fk_maintenance_records_damage_report_res_type`: `(damage_report_id, resource_id, resource_type) → damage_reports(id, resource_id, resource_type)`.
  - `ck_maintenance_records_completed_requires_details` requires `actual_start`, `actual_end`, non-empty `completion_notes`, `inspection_outcome`, `inspected_by`, and `inspected_at` on `status = 'completed'`.
  - `ck_maintenance_records_inspection_details_consistent` and `inspection_after_actual_end`.

### B. Existing Services
- **`ReturnService.record_return()`** ([returns.py](file:///d:/Makerspace-Capstone/backend/app/services/returns.py)):
  - Already locks `resource_allocations` → `resources` → `resource_assets`.
  - Already blocks asset-less returns for serialized allocations (**X2a / F2**), enforces `remaining` qty (**X2b / F3**), routes `lost` to `lost_qty` (**X11 / F4**), and marks `damaged`/`needs_maintenance` assets as `damaged`/`maintenance` (never `available`).
- **`MaintenanceService.schedule_maintenance()`** ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/services/maintenance.py)):
  - Already acquires `lock_assets()` and prevents overlapping active maintenance (**X4a**) and bookings (**X4b**).
  - Does **not** yet accept `damage_report_id` or implement `complete_maintenance()`.
- **Missing:** No `DamageReportService` (`backend/app/services/damage.py`) exists yet.

---

## 2. Missing Protections Identified

| Finding | Gap | Risk |
| :--- | :--- | :--- |
| **X5** | No `MaintenanceService.complete_maintenance()` exists to enforce that only `inspection_outcome == 'passed'` may restore `resource_assets.status = 'available'` and decrement `resources.unavailable_qty`. | Failed or `conditional_hold` equipment could be restored to service. |
| **X6** | No `DamageReportService.create_damage_report()` validates that `return.allocation_id == allocation_id`, `allocation.asset_id == asset_id`, and `return.asset_id == asset_id`. | Unrelated allocations, returns, and assets of the same resource can be cross-linked. |
| **X13** | `MaintenanceService.schedule_maintenance()` does not yet accept/validate `damage_report_id` (ensuring `damage_report.resource_id == resource_id` and `damage_report.asset_id == asset_id`). | Maintenance on asset B could be linked to a damage report on asset A. |
| **M6** | No `DamageReportService.resolve_damage_report()` guards against: (a) partial resolution fields on non-terminal statuses, or (b) restoring an asset to `available` while other open/unresolved `damage_reports` or active `maintenance_records` exist for that asset. | Premature return-to-service while damage or maintenance remains open. |

---

## 3. Recommended Smallest Safe Implementation

### Migration Decision: **No migration required**
All four items (`X5`, `X6`, `X13`, `M6`) are pure service-layer rules using existing tables, statuses, constraints, `lock_assets()`, `lock_resources()`, `InventoryService.apply_movement()`, `record_audit_log()`, and `emit_notification()`.

### Proposed Changes
1. **`backend/app/services/damage.py` (new `DamageReportService`):**
   - `create_damage_report(...)`:
     - Validates `require_active_user()`, non-empty `description`, valid `severity`, positive `quantity_affected` (integer for non-consumable; `1` if `asset_id` set).
     - Locks `asset_id` via `lock_assets()` (when set).
     - Validates **X6**: if `allocation_id` provided, verifies `allocation.resource_id == resource_id` and matching `asset_id`; if `return_id` provided, verifies `ret.resource_id == resource_id`, matching `asset_id`, and (when both set) `ret.allocation_id == allocation_id`.
     - Records `DamageReport(status='open')` and `record_audit_log()`.
   - `resolve_damage_report(...)`:
     - Validates `require_active_user()`, `status IN ('resolved', 'written_off')`, non-empty `resolution_notes`, `resolved_at >= reported_at`.
     - Locks `asset_id` via `lock_assets()` (when set) and locks the `DamageReport` (`FOR UPDATE`).
     - Marks report resolved/written_off.
     - **M6:** Only transitions `asset.status = 'available'` (and decrements `resources.unavailable_qty` via `InventoryService.apply_movement(..., 'maintenance_complete')`) when `restore_if_clear=True` **AND** `status == 'resolved'` **AND** zero other unresolved `damage_reports` (`open`, `investigating`, `repairing`) **AND** zero active `maintenance_records` (`planned`, `in_progress`) remain for that asset.
     - Never commits independently; records `record_audit_log()` and `emit_notification()`.
2. **`backend/app/services/maintenance.py` (extend `MaintenanceService`):**
   - Extend `schedule_maintenance()` with optional `damage_report_id` validating **X13** (`damage_report.resource_id == resource_id`, `damage_report.resource_type == resource_type`, and `damage_report.asset_id == asset_id` when either is set).
   - Add `complete_maintenance(...)`:
     - Locks `asset_id` via `lock_assets()` first (when set), then `MaintenanceRecord` (`FOR UPDATE`).
     - Rejects completing records not in `('planned', 'in_progress')`.
     - Validates `actual_end >= actual_start`, non-empty `completion_notes`, `inspection_outcome IN ('passed', 'failed', 'conditional_hold')`, active `inspected_by`, and `inspected_at >= actual_end`.
     - **X5:** Only when `inspection_outcome == 'passed'` (and zero other unresolved `damage_reports` / active `maintenance_records` exist for the asset) may the asset transition to `available` and `resources.unavailable_qty` decrement via `InventoryService.apply_movement(..., 'maintenance_complete')`. On `failed` or `conditional_hold`, the asset stays unavailable (`maintenance`).
     - Records `record_audit_log()` and never commits independently.
3. **`backend/app/services/__init__.py`:** Export `DamageReportService`.
4. **Tests:**
   - `tests/backend/test_group_c_services.py` (focused unit tests).
   - `tests/integration/test_postgres_group_c_services.py` (all 12 required scenarios, including genuine two-session concurrent damage/maintenance test on `makerspace_v2_test`).

---

## 4. Inspection Status

Inspection complete. **Stopped before implementation** as requested — awaiting review and approval to proceed.
