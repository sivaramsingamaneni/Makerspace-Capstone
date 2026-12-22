# Phase 7.3.5 — Maintenance, Damage & Project Runtime Integrity Audit

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Scope:** Read-only audit of `maintenance.py`, `projects.py`, `requests.py`, `bookings.py`, initial migration `b6da89723292`, and existing `tests/integration/` tests prior to implementing runtime PostgreSQL 15 integration tests on `makerspace_v2_test`.  
**No models, migrations, databases, Docker resources, `.env`, dependencies, or Git state were modified.**

---

## 1. Existing Schema & Model Structure

| Table | Model | Key Role |
| :--- | :--- | :--- |
| `damage_reports` | `DamageReport` ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py)) | Historical damage record for a resource or serialized asset, with optional `allocation_id` and `return_id` links. |
| `maintenance_records` | `MaintenanceRecord` ([maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py)) | Preventive/corrective/calibration/inspection maintenance record requiring post-maintenance inspection on completion. |
| `projects` | `Project` ([projects.py](file:///d:/Makerspace-Capstone/backend/app/models/projects.py)) | Project header with unique `code`, authoritative `lead_id`, lifecycle `status`, dates, and terminal timestamps. |
| `project_members` | `ProjectMember` ([projects.py](file:///d:/Makerspace-Capstone/backend/app/models/projects.py)) | Membership history supporting leave/rejoin with partial unique indexes for active user and single active lead. |
| `project_resources` | `ProjectResource` ([projects.py](file:///d:/Makerspace-Capstone/backend/app/models/projects.py)) | Planned project resource requirements (`planned_qty` BOM only — separate from inventory counters/allocations). |
| `resource_requests` | `ResourceRequest` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Optional nullable `project_id` FK (`ON DELETE RESTRICT`). |
| `resource_allocations` | `ResourceAllocation` ([requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py)) | Optional nullable `project_id` FK (`ON DELETE RESTRICT`). |
| `machine_bookings` | `MachineBooking` ([bookings.py](file:///d:/Makerspace-Capstone/backend/app/models/bookings.py)) | Optional nullable `project_id` FK (`ON DELETE RESTRICT`). |

---

## 2. Existing Database Constraints (Verified in Migration `b6da89723292`)

### A. Damage Reports (`damage_reports`)
- **Unique constraints:** `uq_damage_reports_id_res_type` on `(id, resource_id, resource_type)`.
- **Foreign keys (all `ON DELETE RESTRICT`):**
  - `fk_damage_reports_resource_type`: `(resource_id, resource_type) → resources(id, resource_type)`
  - `fk_damage_reports_asset_resource`: `(asset_id, resource_id) → resource_assets(id, resource_id)`
  - `fk_damage_reports_allocation_res_type`: `(allocation_id, resource_id, resource_type) → resource_allocations(id, resource_id, resource_type)`
  - `fk_damage_reports_return_res_type`: `(return_id, resource_id, resource_type) → resource_returns(id, resource_id, resource_type)`
  - `fk_damage_reports_reported_by_users`, `fk_damage_reports_resolved_by_users`
- **CHECK constraints:**
  - `quantity_affected_positive`: `quantity_affected > 0`
  - `consumable_no_serialized_asset`: `resource_type <> 'consumable' OR asset_id IS NULL`
  - `serialized_asset_qty_one`: `asset_id IS NULL OR quantity_affected = 1`
  - `non_consumable_integer_qty`: integer check on `quantity_affected` when `resource_type <> 'consumable'`
  - `valid_severity`: `'low'`, `'medium'`, `'high'`, `'critical'`
  - `valid_status`: `'open'`, `'investigating'`, `'repairing'`, `'resolved'`, `'written_off'`
  - `description_non_empty`: `length(btrim(description)) > 0`
  - `resolved_requires_details`: `resolved`/`written_off` require `resolved_at`, `resolved_by`, and non-empty `resolution_notes`
  - `resolved_after_reported`: `resolved_at IS NULL OR resolved_at >= reported_at`
- **Indexes:** `ix_damage_reports_resource_status`, partial `ix_damage_reports_asset_status` (`WHERE asset_id IS NOT NULL`), `ix_damage_reports_status_reported_at`.

### B. Maintenance Records (`maintenance_records`)
- **Foreign keys (all `ON DELETE RESTRICT`):**
  - `fk_maintenance_records_resource_type`: `(resource_id, resource_type) → resources(id, resource_type)`
  - `fk_maintenance_records_asset_resource`: `(asset_id, resource_id) → resource_assets(id, resource_id)`
  - `fk_maintenance_records_damage_report_res_type`: `(damage_report_id, resource_id, resource_type) → damage_reports(id, resource_id, resource_type)`
  - `fk_maintenance_records_created_by_users`, `fk_maintenance_records_assigned_to_users`, `fk_maintenance_records_inspected_by_users`
- **CHECK constraints:**
  - `quantity_affected_positive`, `consumable_no_serialized_asset`, `serialized_asset_qty_one`, `non_consumable_integer_qty`
  - `valid_maintenance_type`: `'preventive'`, `'corrective'`, `'calibration'`, `'inspection'`
  - `valid_status`: `'planned'`, `'in_progress'`, `'completed'`, `'cancelled'`
  - `valid_inspection_outcome`: `NULL` or `'passed'`, `'failed'`, `'conditional_hold'`
  - `description_non_empty`: `length(btrim(description)) > 0`
  - `valid_scheduled_window`: `scheduled_end > scheduled_start` when both populated
  - `valid_actual_window`: `actual_end >= actual_start` when both populated
  - `active_asset_maintenance_requires_schedule`: `planned`/`in_progress` with `asset_id IS NOT NULL` require both `scheduled_start` and `scheduled_end` *(65 chars — truncated in PostgreSQL 15; see Finding M10)*
  - `completed_requires_details`: `completed` requires `actual_start`, `actual_end`, non-empty `completion_notes`, `inspection_outcome`, `inspected_by`, and `inspected_at`
  - `inspection_details_consistent`: all three inspection fields (`inspection_outcome`, `inspected_by`, `inspected_at`) must be all `NULL` or all `NOT NULL`
  - `inspection_after_actual_end`: `inspected_at >= actual_end` when both populated
- **Indexes:** partial `ix_maintenance_records_asset_status_schedule` (`WHERE asset_id IS NOT NULL`), `ix_maintenance_records_resource_status`, partial `ix_maintenance_records_assigned_status` (`WHERE assigned_to IS NOT NULL`).

### C. Projects (`projects`, `project_members`, `project_resources`)
- **`projects`:**
  - Unique: `uq_projects_code`.
  - FKs (`ON DELETE RESTRICT`): `lead_id → users.id`, `created_by → users.id`.
  - CHECKs: `code_non_empty`, `title_non_empty`, `valid_status` (`proposed`, `active`, `on_hold`, `completed`, `cancelled`), `valid_date_range` (`target_end_date >= start_date`), `completed_requires_timestamp`, `cancelled_requires_timestamp`, `terminal_timestamps_mutually_exclusive`.
  - Indexes: `ix_projects_lead_status`, `ix_projects_status_created_at`.
- **`project_members`:**
  - FKs (`ON DELETE RESTRICT`): `project_id → projects.id`, `user_id → users.id`, `assigned_by → users.id`.
  - CHECKs: `valid_role` (`lead`, `supervisor`, `member`), `active_state_consistency`, `left_after_joined`.
  - Partial unique indexes: `uq_project_members_active_user` (`(project_id, user_id) WHERE is_active = true`), `uq_project_members_active_lead` (`(project_id) WHERE role = 'lead' AND is_active = true`).
  - Index: `ix_project_members_user_active`.
- **`project_resources`:**
  - Unique: `uq_project_resources_project_resource` on `(project_id, resource_id)`.
  - FKs (`ON DELETE RESTRICT`): `project_id → projects.id`, `added_by → users.id`, `fk_project_resources_resource_type` (`(resource_id, resource_type) → resources(id, resource_type)`).
  - CHECKs: `planned_qty_positive`, `non_consumable_integer_qty`.
  - Index: `ix_project_resources_resource_id`.

### D. Existing Integration Test Coverage (Already in `test_postgres_integrity_foundation.py`)
Already covered and passing:
- `test_project_rejects_blank_code_title_and_both_terminal_timestamps` (`code_non_empty`, `title_non_empty`, `terminal_timestamps_mutually_exclusive`)
- `test_project_member_partial_unique_indexes_and_history` (leave/rejoin history, `uq_project_members_active_user`, `uq_project_members_active_lead`)
- `test_delete_referenced_category_and_user_are_restricted` (indirectly checks `projects.lead_id` FK restriction on user delete)

No runtime PostgreSQL integration tests currently exist for `damage_reports`, `maintenance_records`, `project_resources`, or cross-module `project_id` references.

---

## 3. Findings & Risk Classification

| ID | Severity | Area | Finding / Scenario | Owner |
| :--- | :--- | :--- | :--- | :--- |
| **M1** | **High** | `damage_reports` cross-reference integrity | Composite FKs guarantee `allocation_id`, `return_id`, and `asset_id` each match `(resource_id, resource_type)` (or `resource_id` for `asset_id`), **not** that `return.allocation_id == damage_report.allocation_id`, nor that `allocation.asset_id == damage_report.asset_id` / `return.asset_id == damage_report.asset_id`. | **Service layer** |
| **M2** | **High** | `maintenance_records` overlapping maintenance windows | Unlike `machine_bookings`, `maintenance_records` has **no** GiST `ExcludeConstraint`. Overlapping `planned`/`in_progress` maintenance windows on the same asset are accepted by PostgreSQL. | **Service layer** (lock `resource_assets` `FOR UPDATE`) |
| **M3** | **High** | `maintenance_records` vs. `machine_bookings` conflict | Maintenance scheduling must be blocked when it overlaps `approved` or `checked_in` bookings. PostgreSQL cannot enforce cross-table exclusion constraints. | **Service layer** (lock `resource_assets` `FOR UPDATE` + query `machine_bookings`) |
| **M4** | **High** | `maintenance_records` failed / `conditional_hold` inspection | PostgreSQL permits `status = 'completed'` with `inspection_outcome IN ('failed', 'conditional_hold')`. Completing maintenance must never auto-restore `resource_assets.status = 'available'`. | **Service layer** |
| **M5** | **High** | `projects.lead_id` vs. `project_members` active lead | `projects.lead_id` is not DB-constrained to equal the active `project_members` row where `role = 'lead' AND is_active = true`. Drift is possible without atomic updates. | **Service layer** |
| **M6** | **Medium** | `damage_reports` partial resolution fields | `resolved_requires_details` only fires when `status IN ('resolved', 'written_off')`; it does not reject setting `resolved_at`/`resolved_by`/`resolution_notes` while status is `open`, `investigating`, or `repairing`. | **Service layer** |
| **M7** | **Medium** | `maintenance_records` vs. `damage_reports` asset mismatch | `fk_maintenance_records_damage_report_res_type` guarantees matching `(resource_id, resource_type)`, **not** matching `asset_id`. A maintenance record for asset B can reference a damage report for asset A of the same resource. | **Service layer** |
| **M8** | **Medium** | `maintenance_records` one-sided timestamps | `valid_scheduled_window` and `valid_actual_window` allow one-sided timestamps (e.g., `actual_end` without `actual_start` while `status <> 'completed'`, or `scheduled_start` without `scheduled_end` for non-asset maintenance). | **Service layer** |
| **M9** | **Medium** | `projects` non-terminal status with terminal timestamp | `completed_requires_timestamp` / `cancelled_requires_timestamp` do not forbid populating `completed_at` while `status = 'active'` (or `cancelled_at` while `status = 'proposed'`). | **Service layer** |
| **M10** | **Medium** | `projects` lifecycle write restrictions | Completed/cancelled projects still accept new `project_members`, `project_resources`, `resource_requests`, `resource_allocations`, and `machine_bookings` at the DB level; completion does not check open allocations/bookings. | **Service layer** |
| **M11** | **Medium** | Cross-module `project_id` consistency | `resource_allocations.project_id` is not FK-locked to `resource_requests.project_id` (same as Phase 7.3.4 **F6**), and nothing restricts linking a non-member user's request/booking to a project. | **Service layer** |
| **M12** | **Low** | PostgreSQL 63-byte identifier truncation | `ck_maintenance_records_active_asset_maintenance_requires_schedule` is **65 chars**, exceeding PostgreSQL's 63-byte identifier limit (`NAMEDATALEN - 1`). PostgreSQL 15 truncates it with a SQLAlchemy hash suffix. Tests must assert the actual DB constraint name. | **Awareness / test helper** |
| **M13** | **Low** | `project_resources.resource_type` explicit CHECK | `project_resources` omits a direct `valid_resource_type` CHECK and relies on `fk_project_resources_resource_type → resources(id, resource_type)`. Safe at runtime, worth confirming in tests. | **Awareness** |
| **M14** | **Low** | `damage_reports` quantity vs. stock | No cross-table bound prevents `quantity_affected > resources.on_hand_qty` (or `allocated_qty`). | **Service layer** |
| **M15** | **Low** | Historical record delete protection | All FKs across `damage_reports`, `maintenance_records`, `projects`, `project_members`, `project_resources`, and cross-module `project_id` columns use `ON DELETE RESTRICT` (only `booking_events.actor_id` uses `SET NULL`). | **Verified** |

---

## 4. Service-Layer Responsibilities

1. **Damage report intake & resolution:** Validate `asset_id` consistency across linked `allocation_id` and `return_id` (`return.allocation_id == allocation_id`), bound `quantity_affected`, prevent partial resolution fields on non-terminal statuses, and coordinate `resources.unavailable_qty`, `resource_assets.status`, and `InventoryMovement` (`damage_mark_unavailable`) inside one transaction.
2. **Maintenance scheduling & completion:** Lock `resource_assets` (`FOR UPDATE`) to block overlapping `planned`/`in_progress` maintenance windows and conflicting `approved`/`checked_in` bookings; verify `damage_report.asset_id == maintenance.asset_id` when linked; require `inspection_outcome = 'passed'` before restoring `resource_assets.status = 'available'` and decrementing `unavailable_qty` (`maintenance_complete`).
3. **Project lifecycle & ownership transfer:** Create the initial active `lead` row in `project_members` atomically with `projects`; update both `projects.lead_id` and active `project_members` lead row together during ownership transfer; block completion while active allocations or approved/checked-in bookings remain; reject new requests/allocations/bookings against `completed`/`cancelled` projects.
4. **Cross-module `project_id` attribution:** Copy `request.project_id` onto request-backed `resource_allocations`; validate `direct_staff` and `machine_bookings` project attribution against active project status and membership.

---

## 5. Proposed PostgreSQL Runtime Test Cases

Target file: `tests/integration/test_postgres_maintenance_damage_project_integrity.py`

### Group 1 — Damage Reports (`damage_reports`)
1. Valid damage report for serialized asset, reusable tool (pool-level), and consumable (fractional qty).
2. Reject invalid `severity`, invalid `status`, blank `description`, and `quantity_affected <= 0` (`23514`).
3. Reject consumable with `asset_id IS NOT NULL`, serialized asset with `quantity_affected != 1`, and non-consumable fractional `quantity_affected` (`23514`).
4. Reject `resolved` / `written_off` missing `resolved_at`, `resolved_by`, or non-empty `resolution_notes`, and reject `resolved_at < reported_at` (`23514`).
5. Reject cross-resource `asset_id`, `allocation_id`, and `return_id` (`23503` via composite FKs).
6. Reject deletion of a `DamageReport` referenced by a `MaintenanceRecord` (`23503`, `fk_maintenance_records_damage_report_res_type`).
7. **M1 Characterization:** Demonstrate that a `DamageReport` with a `return_id` from a different `allocation_id` (same resource & type) is accepted by the DB and requires service-layer validation.

### Group 2 — Maintenance Records (`maintenance_records`)
8. Valid `planned` / `in_progress` asset maintenance with schedule window, and valid `completed` maintenance with inspection details (`passed`).
9. Reject invalid `maintenance_type`, `status`, `inspection_outcome`, blank `description`, `quantity_affected <= 0`, consumable with `asset_id`, serialized asset with `qty != 1`, and non-consumable fractional qty (`23514`).
10. Reject `scheduled_end <= scheduled_start`, `actual_end < actual_start`, and `inspected_at < actual_end` (`23514`).
11. Reject `planned`/`in_progress` asset maintenance missing `scheduled_start` or `scheduled_end` (`23514`, asserting actual truncated PostgreSQL constraint name per **M12**).
12. Reject `completed` maintenance missing completion or inspection fields, and reject partially populated inspection triples (`23514`).
13. Reject cross-resource `asset_id` and cross-resource `damage_report_id` (`23503`).
14. **M2 Characterization:** Demonstrate that overlapping `planned`/`in_progress` maintenance windows on the same asset are accepted by PostgreSQL.
15. **M4 Characterization:** Demonstrate that `status = 'completed'` with `inspection_outcome = 'failed'` or `'conditional_hold'` is accepted by PostgreSQL.
16. **M7 Characterization:** Demonstrate that a `MaintenanceRecord` for asset B referencing a `DamageReport` for asset A (same resource & type) is accepted by PostgreSQL.

### Group 3 — Projects, Membership & Planned Resources (`projects`, `project_members`, `project_resources`)
17. Reject invalid `status`, `target_end_date < start_date`, `completed` without `completed_at`, `cancelled` without `cancelled_at`, and duplicate `code` (`23514` / `23505`). *(Skip blank code/title/both terminal timestamps already tested in foundation.)*
18. Reject `ProjectMember` invalid `role`, `is_active = true` with `left_at IS NOT NULL`, `is_active = false` with `left_at IS NULL`, and `left_at < joined_at` (`23514`). *(Active user/lead uniqueness & leave/rejoin already tested in foundation.)*
19. Valid `ProjectResource` (integer for non-consumable, fractional for consumable), and reject duplicate `(project_id, resource_id)` (`23505`), `planned_qty <= 0`, non-consumable fractional `planned_qty`, and mismatched `resource_type` (`23514` / `23503`).
20. **M9 Characterization:** Demonstrate that `status = 'active'` with `completed_at` populated is accepted by PostgreSQL.

### Group 4 — Cross-Module Project Relationships & Delete Restrictions
21. Valid `project_id` links across `resource_requests`, `resource_allocations`, and `machine_bookings`; reject non-existent `project_id` (`23503`).
22. Reject deleting a `Project` referenced by `project_members`, `project_resources`, `resource_requests`, `resource_allocations`, or `machine_bookings` (`23503`, `ON DELETE RESTRICT`).
23. Reject deleting a `Resource` or `ResourceAsset` referenced by `damage_reports`, `maintenance_records`, or `project_resources` (`23503`).
24. **M11 Characterization:** Demonstrate that a request-backed `ResourceAllocation` with a different `project_id` than its parent `ResourceRequest` is accepted by PostgreSQL.

---

## 6. Recommended Implementation Order

1. **Group 1 — Damage Reports (Cases 1–7):** Establishes damage report fixtures reused by maintenance tests.
2. **Group 2 — Maintenance Records (Cases 8–16):** Includes verifying the exact PostgreSQL-truncated name for `active_asset_maintenance_requires_schedule` (**M12**).
3. **Group 3 — Projects & Planned Resources (Cases 17–20):** Complements existing foundation tests without duplicating them.
4. **Group 4 — Cross-Module Relationships & Delete Restrictions (Cases 21–24):** Validates end-to-end `ON DELETE RESTRICT` protection and cross-table project attribution caveats.
5. **Post-implementation verification:** Run `tests/integration`, `tests/backend`, `ruff check`, and read-only zero-leftover row verification on `makerspace_v2_test`, then publish results in `docs/audits/phase-7.3.5-maintenance-damage-project-runtime-test-results.md`.
