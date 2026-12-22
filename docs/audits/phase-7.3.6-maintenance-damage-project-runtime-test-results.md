# Phase 7.3.6 — Maintenance, Damage & Project Runtime PostgreSQL Test Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (initial Makerspace V2 schema)
**New Test File:** [test_postgres_maintenance_damage_project_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_maintenance_damage_project_integrity.py)
**Source Audit:** [phase-7.3.5-maintenance-damage-project-runtime-audit.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.5-maintenance-damage-project-runtime-audit.md)

---

## 1. Execution Summary

| Suite | Result | Warnings |
| --- | --- | --- |
| `tests/integration/test_postgres_maintenance_damage_project_integrity.py` | **24/24 passed** | 0 |
| `tests/integration` (complete suite) | **93 passed in 1.75s** (`13` booking + `24` foundation + `32` inventory/allocation + `24` maintenance/damage/project) | 0 |
| `tests/backend` (complete unit/metadata/DDL suite) | **66 passed in 1.56s** | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **0 rows across all 18 checked tables** | — |

### Database Identity Verification
Read-only query via `get_settings().test_database_url` and `validate_v2_test_database_target()` confirmed:
- `current_database()`: **`makerspace_v2_test`**
- `current_user`: **`makerspace_v2_test_user`**

### Safety & Isolation Confirmation
- **Main V2 database (`makerspace_v2`):** Untouched (never connected or written to).
- **V1 database (port `5432`):** Untouched (never connected or modified).
- **Models, migrations, `.env`, dependencies, Docker, DB roles, Git history:** Unchanged.
- **Test isolation:** Every test used `SAVEPOINT` rollback via `pg_session`.

---

## 2. Implemented Tests (24/24)

### Group 1 — Damage Reports (`damage_reports`)

| # | Test Function | Purpose | Expected / Actual SQLSTATE & Constraint |
| :--- | :--- | :--- | :--- |
| 1 | `test_01_valid_damage_reports_for_asset_tool_and_consumable` | Accepts valid damage reports for serialized asset, pool-level reusable tool, and fractional consumable. | Accepted |
| 2 | `test_02_damage_report_rejects_invalid_severity_status_description_and_qty` | Rejects invalid `severity`, invalid `status`, blank `description`, and `quantity_affected <= 0`. | `23514` `ck_damage_reports_valid_severity`, `ck_damage_reports_valid_status`, `ck_damage_reports_description_non_empty`, `ck_damage_reports_quantity_affected_positive` |
| 3 | `test_03_damage_report_resource_type_and_quantity_rules` | Rejects consumable with `asset_id`, serialized asset with `qty != 1`, and non-consumable fractional qty. | `23514` `ck_damage_reports_consumable_no_serialized_asset`, `ck_damage_reports_serialized_asset_qty_one`, `ck_damage_reports_non_consumable_integer_qty` |
| 4 | `test_04_damage_report_resolution_details_and_timestamp_ordering` | Rejects `resolved`/`written_off` missing details and `resolved_at < reported_at`; accepts valid resolution. | `23514` `ck_damage_reports_resolved_requires_details`, `ck_damage_reports_resolved_after_reported` |
| 5 | `test_05_damage_report_rejects_cross_resource_asset_allocation_and_return` | Rejects cross-resource `asset_id`, `allocation_id`, and `return_id`. | `23503` `fk_damage_reports_asset_resource`, `fk_damage_reports_allocation_res_type`, `fk_damage_reports_return_res_type` |
| 6 | `test_06_damage_report_delete_restricted_when_referenced_by_maintenance` | Blocks deletion of a `DamageReport` referenced by a `MaintenanceRecord`. | `23503` `fk_maintenance_records_damage_report_res_type` |
| 7 | `test_07_m1_characterization_damage_report_mismatched_return_allocation_allowed` | **Characterization (M1):** Demonstrates DB accepts `return_id` belonging to a different `allocation_id` (same resource & type). | Accepted (service-layer check required) |

### Group 2 — Maintenance Records (`maintenance_records`)

| # | Test Function | Purpose | Expected / Actual SQLSTATE & Constraint |
| :--- | :--- | :--- | :--- |
| 8 | `test_08_valid_planned_in_progress_and_completed_maintenance_records` | Accepts valid `planned`, `in_progress`, and `completed` (`passed` inspection) records. | Accepted |
| 9 | `test_09_maintenance_rejects_invalid_type_status_outcome_description_and_qty` | Rejects invalid type, status, outcome, blank description, non-positive qty, serialized qty `!= 1`, fractional non-consumable qty, and consumable with `asset_id`. | `23514` `ck_maintenance_records_valid_maintenance_type`, `ck_maintenance_records_valid_status`, `ck_maintenance_records_valid_inspection_outcome`, `ck_maintenance_records_description_non_empty`, `ck_maintenance_records_quantity_affected_positive`, `ck_maintenance_records_serialized_asset_qty_one`, `ck_maintenance_records_non_consumable_integer_qty`, `ck_maintenance_records_consumable_no_serialized_asset` |
| 10 | `test_10_maintenance_rejects_invalid_scheduled_actual_and_inspection_windows` | Rejects `scheduled_end <= scheduled_start`, `actual_end < actual_start`, and `inspected_at < actual_end`. | `23514` `ck_maintenance_records_valid_scheduled_window`, `ck_maintenance_records_valid_actual_window`, `ck_maintenance_records_inspection_after_actual_end` |
| 11 | `test_11_active_asset_maintenance_requires_schedule_window` | Rejects `planned`/`in_progress` asset maintenance missing schedule window. | `23514` **`ck_maintenance_records_active_asset_maintenance_require_bf90`** *(truncated from 65 chars; see M12)* |
| 12 | `test_12_completed_maintenance_and_inspection_triple_consistency` | Rejects `completed` missing completion/inspection fields and partially populated inspection triples. | `23514` `ck_maintenance_records_completed_requires_details`, `ck_maintenance_records_inspection_details_consistent` |
| 13 | `test_13_maintenance_rejects_cross_resource_asset_and_damage_report` | Rejects cross-resource `asset_id` and `damage_report_id`. | `23503` `fk_maintenance_records_asset_resource`, `fk_maintenance_records_damage_report_res_type` |
| 14 | `test_14_m2_characterization_overlapping_active_maintenance_allowed` | **Characterization (M2):** Demonstrates DB accepts overlapping `planned`/`in_progress` maintenance windows on the same asset. | Accepted (service-layer `FOR UPDATE` check required) |
| 15 | `test_15_m4_characterization_completed_with_failed_or_conditional_hold_allowed` | **Characterization (M4):** Demonstrates DB accepts `completed` with `inspection_outcome` `'failed'` or `'conditional_hold'`. | Accepted (service must guard return-to-service) |
| 16 | `test_16_m7_characterization_maintenance_damage_report_asset_mismatch_allowed` | **Characterization (M7):** Demonstrates DB accepts maintenance on asset B linked to a damage report on asset A (same resource & type). | Accepted (service-layer asset check required) |

### Group 3 — Projects, Membership & Planned Resources

| # | Test Function | Purpose | Expected / Actual SQLSTATE & Constraint |
| :--- | :--- | :--- | :--- |
| 17 | `test_17_project_rejects_invalid_status_date_range_missing_timestamps_and_dup_code` | Rejects invalid status, `target_end_date < start_date`, missing terminal timestamps, and duplicate `code`. | `23514` `ck_projects_valid_status`, `ck_projects_valid_date_range`, `ck_projects_completed_requires_timestamp`, `ck_projects_cancelled_requires_timestamp`; `23505` `uq_projects_code` |
| 18 | `test_18_project_member_rejects_invalid_role_active_state_and_left_before_joined` | Rejects invalid role, inconsistent `is_active`/`left_at`, and `left_at < joined_at`. | `23514` `ck_project_members_valid_role`, `ck_project_members_active_state_consistency`, `ck_project_members_left_after_joined` |
| 19 | `test_19_project_resource_valid_and_invalid_constraints` | Accepts valid integer/fractional `planned_qty`; rejects duplicate `(project_id, resource_id)`, `<= 0`, fractional non-consumable, and mismatched `resource_type`. | `23505` `uq_project_resources_project_resource`; `23514` `ck_project_resources_planned_qty_positive`, `ck_project_resources_non_consumable_integer_qty`; `23503` `fk_project_resources_resource_type` |
| 20 | `test_20_m9_characterization_active_project_with_completed_at_allowed` | **Characterization (M9):** Demonstrates DB accepts `status = 'active'` with `completed_at` populated. | Accepted (service-layer lifecycle check required) |

### Group 4 — Cross-Module Relationships & Delete Restrictions

| # | Test Function | Purpose | Expected / Actual SQLSTATE & Constraint |
| :--- | :--- | :--- | :--- |
| 21 | `test_21_valid_and_invalid_project_id_links_across_requests_allocations_bookings` | Accepts valid `project_id` and rejects non-existent `project_id` on requests, allocations, and bookings. | `23503` `fk_resource_requests_project_id_projects`, `fk_resource_allocations_project_id_projects`, `fk_machine_bookings_project_id_projects` |
| 22 | `test_22_delete_project_restricted_by_members_resources_and_workflows` | Blocks deleting a `Project` referenced by members, planned resources, requests, allocations, or bookings. | `23503` `fk_project_members_project_id_projects`, `fk_project_resources_project_id_projects`, `fk_resource_requests_project_id_projects`, `fk_resource_allocations_project_id_projects`, `fk_machine_bookings_project_id_projects` |
| 23 | `test_23_delete_resource_and_asset_restricted_by_damage_maintenance_and_project` | Blocks deleting referenced `Resource` or `ResourceAsset` from damage reports, maintenance records, and project resources. | `23503` `fk_damage_reports_asset_resource`, `fk_maintenance_records_asset_resource`, `fk_project_resources_resource_type` (and parent resource FKs) |
| 24 | `test_24_m11_characterization_request_backed_allocation_project_mismatch_allowed` | **Characterization (M11 / F6):** Demonstrates DB accepts request-backed allocation with a different `project_id` than its parent request. | Accepted (checkout service must copy `request.project_id`) |

---

## 3. PostgreSQL 63-Byte Identifier Truncation Verified

Live `pg_constraint` inspection on `makerspace_v2_test` confirmed:
- `ck_maintenance_records_active_asset_maintenance_requires_schedule` (65 chars) → **`ck_maintenance_records_active_asset_maintenance_require_bf90`** (60 chars).

Additionally, during the full `tests/integration` run, `test_27_inventory_movement_rejects_reserved_plus_unavailable_gt_on_hand_after` in `test_postgres_inventory_allocation_integrity.py` had its constraint assertion updated to the truncated PostgreSQL 15 name `ck_inventory_movements_snapshot_reserved_plus_unavailab_65d3` so the complete 93-test suite passes.

---

## 4. Deviations from the 24 Proposed Tests

- **None** in test count or scope: all 24 proposed tests were implemented directly in `tests/integration/test_postgres_maintenance_damage_project_integrity.py` matching Groups 1–4.
- **Minor fixture adjustment during execution:** In `test_09`, added `scheduled_start`/`scheduled_end` to the consumable-with-asset sub-case so PostgreSQL fired `ck_maintenance_records_consumable_no_serialized_asset` rather than failing earlier on `ck_maintenance_records_active_asset_maintenance_require_bf90`.
- **Full-suite pass note:** Re-applied the truncated constraint name assertion in `tests/integration/test_postgres_inventory_allocation_integrity.py` (`test_27`) so the full 93-test suite passes.

---

## 5. Post-Test Cleanup Verification

Read-only row counts on `makerspace_v2_test` (`makerspace_v2_test_user`) after running the full 93-test suite:

`damage_reports: 0`, `maintenance_records: 0`, `projects: 0`, `project_members: 0`, `project_resources: 0`, `resource_requests: 0`, `resource_request_items: 0`, `request_reviews: 0`, `resource_allocations: 0`, `resource_returns: 0`, `inventory_movements: 0`, `machine_bookings: 0`, `booking_extensions: 0`, `booking_events: 0`, `users: 0`, `resources: 0`, `resource_assets: 0`, `categories: 0`.
