# Phase 7.3.14 — Group B: Booking & Maintenance Consistency Inspection

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Read-only inspection prior to Group B implementation.  
**No application code, models, migrations, tests, databases, `.env`, Docker resources, DB roles, or Git state were modified.**

---

## 1. Existing Protections Discovered

### A. Models & Initial Migration (`b6da89723292`)
- **`resource_assets`** ([catalog.py](file:///d:/Makerspace-Capstone/backend/app/models/catalog.py)):
  - `ASSET_STATUSES = ('available', 'reserved', 'allocated', 'maintenance', 'damaged', 'lost', 'retired')`.
  - `ck_resource_assets_bookable_requires_onsite_usage_mode`: `NOT is_bookable OR usage_mode IN ('onsite_only', 'both')`.
  - `ck_resource_assets_non_bookable_no_max_duration` and `ck_resource_assets_positive_max_booking_duration`.
  - Composite FK `fk_resource_assets_resource_id_type_usage_resources` locks `(resource_id, resource_type, usage_mode)` to `resources`.
- **`machine_bookings` / `booking_extensions` / `booking_events`** ([bookings.py](file:///d:/Makerspace-Capstone/backend/app/models/bookings.py)):
  - GiST exclusion constraint `excl_no_overlapping_active_bookings` (requires `btree_gist`): blocks overlapping `tstzrange(start_time, end_time, '[)')` on the same `asset_id` when `status IN ('approved', 'checked_in')`.
  - `ck_machine_bookings_valid_time_range` (`end_time > start_time`).
  - `ck_machine_bookings_no_self_approval` (`reviewed_by IS NULL OR reviewed_by <> user_id`).
  - `ck_machine_bookings_checked_in_requires_actor_and_timestamp`.
  - Partial unique index `uq_pending_user_asset_slot`.
  - `ON DELETE RESTRICT` on all FKs (except `booking_events.actor_id` `SET NULL`).
- **`maintenance_records`** ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py)):
  - `ck_maintenance_records_valid_scheduled_window` (`scheduled_end > scheduled_start`).
  - `ck_maintenance_records_valid_actual_window` (`actual_end >= actual_start`).
  - `ck_maintenance_records_active_asset_maintenance_require_bf90` (65-char name truncated by PostgreSQL 15): requires both `scheduled_start` and `scheduled_end` when `status IN ('planned', 'in_progress') AND asset_id IS NOT NULL`.
  - `ck_maintenance_records_completed_requires_details`, `inspection_details_consistent`, `inspection_after_actual_end`.
  - Composite FKs to `resources`, `resource_assets`, and `damage_reports`.

### B. Existing Services (`backend/app/services/`)
Present: `errors.py`, `guards.py` (`require_active_user`, `require_open_project`), `inventory.py` (`lock_resources`), `requests.py`, `allocations.py`, `returns.py`, `projects.py`, `categories.py`, `audit.py`, `notifications.py`.  
**Missing:** No `bookings.py` or `maintenance.py` service exists yet.

### C. Existing Tests
- [test_postgres_booking_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_booking_integrity.py): 13 passing tests covering `excl_no_overlapping_active_bookings`, adjacent `[start, end)` slots, non-active statuses, extensions, checks, FKs, and `booking_events` retention.
- [test_postgres_maintenance_damage_project_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_maintenance_damage_project_integrity.py): 24 passing tests covering checks, composite FKs, and characterizations (`M2` overlapping maintenance, `M4` failed inspection).
- [test_postgres_cross_module_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_cross_module_integrity.py): Characterization tests `test_x3_...` (non-bookable/maintenance booking allowed) and `test_x4_...` (booking-vs-maintenance overlap allowed).

---

## 2. Missing Protections Identified

| Finding | Gap | Risk |
| :--- | :--- | :--- |
| **X3** | `machine_bookings.asset_id` is a single-column FK to `resource_assets.id`. Nothing blocks booking an asset with `is_bookable = FALSE`, `usage_mode = 'take_away'`, or `status != 'available'` (`reserved`, `allocated`, `maintenance`, `damaged`, `lost`, `retired`), or exceeding `max_booking_duration_minutes`. | Non-bookable or out-of-service equipment can be scheduled. |
| **X4a** | `maintenance_records` has **no** GiST `ExcludeConstraint` and no service lock checking overlapping `planned`/`in_progress` windows for the same `asset_id`. | Double-booked maintenance schedules on the same asset. |
| **X4b** | PostgreSQL cannot enforce cross-table overlap exclusion between `machine_bookings` (`approved`/`checked_in`) and `maintenance_records` (`planned`/`in_progress`). | Active bookings can overlap scheduled/in-progress maintenance. |
| **Concurrency** | Without a shared `SELECT ... FOR UPDATE` lock on `resource_assets`, concurrent booking and maintenance transactions can both pass conflict queries and commit overlapping windows. | Race condition / schedule corruption. |

---

## 3. Recommended Smallest Safe Implementation

### Migration Decision: **No migration required**
- `X3` and `X4b` (cross-table overlap) **must** be enforced in the service layer under `SELECT ... FOR UPDATE` on `resource_assets` regardless of any constraint.
- Adding a GiST exclusion constraint on `maintenance_records` for `X4a` is optional and deferred (keeps migration `b6da89723292` completely untouched and avoids extra DDL churn while `resource_assets` row locking already serializes both `X4a` and `X4b`).

### Proposed Files & Helpers
1. **`backend/app/services/guards.py` (minimal extension):**
   - Add `lock_assets(session, asset_ids)` using `SELECT ... FROM resource_assets WHERE id IN (...) ORDER BY id ASC FOR UPDATE` (matches `lock_resources()` deterministic lock ordering).
   - Add `has_time_overlap()` helper documenting PostgreSQL half-open `[start, end)` semantics: `existing_start < new_end AND existing_end > new_start`.
2. **`backend/app/services/bookings.py` (`BookingService`):**
   - `create_booking(...)` and `approve_booking(...)`.
   - Always acquires `lock_assets(session, [asset_id])` **before** any eligibility or conflict check.
   - Reuses `require_active_user()` and `require_open_project()` (when `project_id` is set).
   - Enforces **X3** (`asset.is_bookable is True`, `asset.usage_mode in ('onsite_only', 'both')`, `asset.status == 'available'`, `end_time > start_time`, `max_booking_duration_minutes` when set).
   - Enforces **X4b** (rejects overlap with `planned`/`in_progress` `MaintenanceRecord` rows for the same `asset_id`).
   - Enforces active booking overlap check (`approved`/`checked_in` `MachineBooking`) and self-approval block on `approve_booking()`.
   - Writes `BookingEvent`, `record_audit_log()`, and `emit_notification()` in the caller's transaction; never commits independently.
3. **`backend/app/services/maintenance.py` (`MaintenanceService`):**
   - `schedule_maintenance(...)` (minimal Group B scope; inspection-gated return-to-service & damage-report linkage remain in **Group C**).
   - Always acquires `lock_assets(session, [asset_id])` **before** conflict checks when `asset_id` is set.
   - Reuses `require_active_user()`, enforces paired `scheduled_start`/`scheduled_end` with `scheduled_end > scheduled_start` (`M8`).
   - Enforces **X4a** (no overlapping `planned`/`in_progress` `MaintenanceRecord` on same `asset_id`).
   - Enforces **X4b** (no overlapping `approved`/`checked_in` `MachineBooking` on same `asset_id`).
   - Writes `record_audit_log()` in the caller's transaction; never commits independently.
4. **Tests:**
   - `tests/backend/test_group_b_services.py` (focused unit tests).
   - `tests/integration/test_postgres_group_b_services.py` (covers all 11 required scenarios, including genuine two-session concurrent booking-vs-maintenance and maintenance-vs-maintenance tests on `makerspace_v2_test`).

---

## 4. Inspection Status

Inspection complete. **Stopped before implementation** as requested — awaiting review and approval to proceed.
