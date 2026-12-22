# Phase 7.3.9 — Cross-Module Runtime PostgreSQL Test Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (initial Makerspace V2 schema)
**New Test File:** [test_postgres_cross_module_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_cross_module_integrity.py)
**Source Audit:** [phase-7.3.8-cross-module-integrity-audit.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.8-cross-module-integrity-audit.md)

---

## 1. Execution Summary

| Suite | Result | Warnings |
| --- | --- | --- |
| `tests/integration/test_postgres_cross_module_integrity.py` | **12/12 passed in 0.49s** | 0 |
| `tests/integration` (complete suite) | **129 passed in 2.25s** (`13` booking + `12` cross-module + `24` foundation + `32` inventory/allocation + `24` maintenance/damage/project + `24` notifications/audit logs) | 0 |
| `tests/backend` (complete unit/metadata/DDL suite) | **66 passed in 3.20s** | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### Database Identity & Safety Confirmation
- `current_database()`: **`makerspace_v2_test`**
- `current_user`: **`makerspace_v2_test_user`**
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, models, migrations, `.env`, dependencies, Docker resources, DB roles, and Git history.
- Every test used `SAVEPOINT` rollback isolation via `pg_session`.

---

## 2. Implemented Tests (12 Non-Duplicate Cross-Module Cases)

| # | Test Function | Finding | Actual PostgreSQL Behavior Verified |
| :--- | :--- | :--- | :--- |
| 1 | `test_x1_characterization_allocation_does_not_auto_update_resource_counters` | **X1** | Inserting a `ResourceAllocation` leaves `resources.on_hand_qty` (`5.000`) and `allocated_qty` (`0.000`) unchanged (service must sync under `FOR UPDATE`). |
| 2 | `test_x2_characterization_cumulative_returns_exceeding_allocation_allowed` | **X2** | Two `ResourceReturn` rows summing to `3` against `allocated_qty = 2` are accepted by PostgreSQL (service must lock `resource_allocations` and check remaining qty). |
| 3 | `test_x3_characterization_booking_non_bookable_and_maintenance_asset_allowed` | **X3** | `machine_bookings` accepts approved bookings on both `is_bookable = FALSE` and `status = 'maintenance'` assets. |
| 4 | `test_x4_characterization_approved_booking_overlapping_maintenance_allowed` | **X4** | An `approved` `MachineBooking` and a `planned` `MaintenanceRecord` with overlapping time windows on the same asset are accepted. |
| 5 | `test_x5_characterization_asset_marked_available_after_failed_inspection_allowed` | **X5** | Updating `resource_assets.status = 'available'` succeeds even when its linked `MaintenanceRecord` is `completed` with `inspection_outcome = 'failed'`. |
| 6 | `test_x6_characterization_damage_report_asset_mismatch_with_allocation_allowed` | **X6** | A `DamageReport` on asset B linking an allocation for asset A (same resource) is accepted. |
| 7 | `test_x7_characterization_project_lead_drift_from_active_member_lead_allowed` | **X7** | `projects.lead_id` and the active `project_members` row (`role = 'lead' AND is_active = true`) can reference different users. |
| 8 | `test_x8_characterization_inventory_movement_update_and_delete_currently_allowed` | **X8** | `UPDATE` and `DELETE` succeed on `inventory_movements` under the current test DB role (no restricted runtime role or trigger yet). |
| 9 | `test_x9_characterization_audit_log_explicit_python_none_fails_json_check` | **X9** | Passing Python `None` to `AuditLog.before_data`/`after_data` serializes as `Jsonb(None)` and fails with **`23514 ck_audit_logs_json_objects_only`**. |
| 10 | `test_x17_characterization_inactive_user_allowed_in_requests_bookings_projects` | **X17** | Inactive users (`is_active = FALSE`) are accepted on new `projects`, `resource_requests`, and `machine_bookings`. |
| 11 | `test_x20_characterization_multi_hop_category_cycle_allowed` | **X20** | Multi-hop category cycle `A → B → A` is accepted (`ck_categories_no_self_parent` only blocks `A → A`). |
| 12 | `test_cross_module_workflow_graph_and_delete_protection` | **All** | Full 8-module graph (RBAC → Catalog → Project/BOM → Request/Review/Allocation/Return → Movement/Notification/Audit) inserts cleanly and blocks deletes of `User`, `Project`, `ResourceRequest`, and `ResourceAllocation` with `23503`. |

### Avoided Duplication
Reused without duplicating:
- `test_f2_match_simple_allows_null_asset_return_for_serialized_allocation` (X2 `MATCH SIMPLE`)
- `test_14_m2_characterization_overlapping_active_maintenance_allowed` (X4 maintenance-vs-maintenance)
- `test_15_m4_characterization_completed_with_failed_or_conditional_hold_allowed` (X5 completion status)
- `test_07_m1_characterization_damage_report_mismatched_return_allocation_allowed` (X6 return/allocation mismatch)
- `test_14_n1_characterization_audit_log_update_and_delete_currently_allowed` (X8 `audit_logs` append-only)

---

## 3. Untested Scenarios (Deferred Until Service Layer Exists)

1. Concurrent `SELECT ... FOR UPDATE` row locking on `resources`, `resource_allocations`, and `resource_assets` (lost-update and race-condition tests).
2. Booking-vs-maintenance conflict rejection at the service layer.
3. Inspection-gated return-to-service enforcement (`inspection_outcome == 'passed'`).
4. `resource_assets.status` reconciliation against `resources` aggregate counters.
5. Runtime DB role privilege enforcement blocking `UPDATE`/`DELETE` on `audit_logs` and `inventory_movements`.
6. Automated 48-hour reservation expiry and 15-minute booking no-show sweeps using the inactive `system` actor.

---

## 4. Post-Test Cleanup Verification

Read-only verification across all **24 application tables** on `makerspace_v2_test` (`makerspace_v2_test_user`):

```text
IDENTITY: makerspace_v2_test makerspace_v2_test_user
TABLES_CHECKED=24 TOTAL_ROWS=0
```
