# Phase 7.3.8 — Cross-Module PostgreSQL Integrity Audit

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only audit of all 24 SQLAlchemy 2.x models, initial migration `b6da89723292`, and all 4 runtime PostgreSQL integration test suites (117 verified tests on `makerspace_v2_test`).  
**Safety Confirmation:** No models, migrations, tests, databases, `.env`, dependencies, Docker resources, DB roles, or Git history were modified. No database connections or SQL writes were executed in this phase.

---

## 1. Executive Summary

The Makerspace V2 schema (`b6da89723292`) provides strong **single-row and intra-module** PostgreSQL integrity: composite foreign keys lock `resource_type` and `usage_mode` across domains, `btree_gist` blocks overlapping active `machine_bookings`, partial unique indexes enforce single active asset allocations and single active project leads, and `ON DELETE RESTRICT` protects historical records across all 24 tables.

However, **cross-module invariants** that span multiple tables, require row locking, or rely on polymorphic/nullable links **cannot be enforced by PostgreSQL alone** and must be guarded by a cohesive transactional service layer (and, for append-only tables, restricted runtime DB roles). This audit consolidates every cross-module finding across all 8 domains into a single prioritized register, including:

- **0 Critical** schema defects requiring immediate rollback.
- **8 High** cross-module integrity risks (mostly transactional service-layer + DB role enforcement).
- **9 Medium** cross-module consistency and usability risks (including the **runtime-verified** `JSONB(none_as_null=False)` bug on `audit_logs`).
- **6 Low** structural, truncation, and redundancy observations.

---

## 2. Modules & Files Inspected

| Domain Module | Model File | Tables (24 total) | Runtime Integration Test Coverage |
| :--- | :--- | :--- | :--- |
| Identity & RBAC | [identity.py](file:///d:/Makerspace-Capstone/backend/app/models/identity.py) | `roles`, `permissions`, `role_permissions`, `users`, `user_roles` | Partial ([foundation](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_integrity_foundation.py)) |
| Resource Catalog & Assets | [catalog.py](file:///d:/Makerspace-Capstone/backend/app/models/catalog.py) | `categories`, `resources`, `resource_assets` | Strong ([foundation](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_integrity_foundation.py)) |
| Requests, Reviews, Allocations & Returns | [requests.py](file:///d:/Makerspace-Capstone/backend/app/models/requests.py) | `resource_requests`, `resource_request_items`, `request_reviews`, `resource_allocations`, `resource_returns` | Strong ([inventory/alloc](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_inventory_allocation_integrity.py)) |
| Inventory Movement Ledger | [inventory.py](file:///d:/Makerspace-Capstone/backend/app/models/inventory.py) | `inventory_movements` | Strong ([foundation](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_integrity_foundation.py), [inventory/alloc](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_inventory_allocation_integrity.py)) |
| Machine Bookings & Extensions | [bookings.py](file:///d:/Makerspace-Capstone/backend/app/models/bookings.py) | `machine_bookings`, `booking_extensions`, `booking_events` | Strong ([booking](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_booking_integrity.py)) |
| Damage Reports & Maintenance | [maintenance.py](file:///d:/Makerspace-Capstone/backend/app/models/maintenance.py) | `damage_reports`, `maintenance_records` | Strong ([maint/dmg/proj](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_maintenance_damage_project_integrity.py)) |
| Projects & Planned Resources | [projects.py](file:///d:/Makerspace-Capstone/backend/app/models/projects.py) | `projects`, `project_members`, `project_resources` | Strong ([foundation](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_integrity_foundation.py), [maint/dmg/proj](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_maintenance_damage_project_integrity.py)) |
| Notifications & Audit Logs | [notifications.py](file:///d:/Makerspace-Capstone/backend/app/models/notifications.py), [audit.py](file:///d:/Makerspace-Capstone/backend/app/models/audit.py) | `notifications`, `audit_logs` | Strong ([notif/audit](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_notifications_audit_integrity.py)) |

Also inspected: initial migration [b6da89723292_initial_makerspace_v2_schema.py](file:///d:/Makerspace-Capstone/backend/alembic/versions/b6da89723292_initial_makerspace_v2_schema.py) and prior audit reports Phases 7.3.4–7.3.7.

---

## 3. Cross-Module Relationship Map

```text
users ◄───(RESTRICT)─── resource_requests / request_reviews / resource_allocations / resource_returns
  ▲                     machine_bookings / booking_extensions / damage_reports / maintenance_records
  │                     projects / project_members / project_resources / notifications / audit_logs
  │                     inventory_movements / user_roles (user_id)
  ├───(SET NULL)─────── booking_events.actor_id, user_roles.assigned_by

categories ◄──(RESTRICT)── resources (on_hand, reserved, allocated, unavailable)
                              ▲
   ┌──────────────────────────┼───────────────────────────────┐
   │ (id, type, usage)        │ (id, type, usage)             │ (id, type)
resource_assets        resource_request_items          project_resources (BOM only)
   ▲                   resource_allocations            inventory_movements
   │ (id, resource_id)        │                        damage_reports
   ├── resource_allocations   ├── resource_returns     maintenance_records
   ├── resource_returns       │     ▲
   ├── inventory_movements    │     └── damage_reports (return_id, res, type)
   ├── damage_reports         └── damage_reports (allocation_id, res, type)
   ├── maintenance_records
   └── machine_bookings (asset_id only — no is_bookable/status FK guard)

projects ◄──(RESTRICT)── project_members, project_resources
         ◄──(RESTRICT)── resource_requests.project_id, resource_allocations.project_id, machine_bookings.project_id
```

---

## 4. Prioritized Cross-Module Findings

### High Severity (8 Findings)

| ID | Affected Tables | Finding & Evidence | Enforcement Boundary | Recommended Remediation |
| :--- | :--- | :--- | :--- | :--- |
| **X1** | `resources`, `resource_request_items`, `resource_allocations`, `resource_returns`, `inventory_movements` | **No DB-level counter synchronization.** PostgreSQL cannot atomically keep `resources.*_qty` aligned with operational tables or concurrent writers. *(Prior ref: 7.3.4 F1)* | **Service layer** (`SELECT ... FOR UPDATE` on `resources` ordered by `id ASC`) | Centralize all stock mutations in one transactional inventory service + reconciliation test helper. |
| **X2** | `resource_allocations`, `resource_returns` | **Nullable `asset_id` `MATCH SIMPLE` bypass & cross-row return sum.** Composite FK `fk_returns_allocation_asset` skips validation when `resource_returns.asset_id IS NULL`. Also, DB does not check `SUM(resource_returns.returned_qty)` against `resource_allocations.allocated_qty`. *(Verified in Phase 7.3.4 `test_f2_...`; prior ref: F2, F3)* | **Service layer** (`FOR UPDATE` on `resource_allocations` + reject `asset_id IS NULL` for serialized allocations) | Enforce inside return service; add concurrency test once service exists. |
| **X3** | `machine_bookings`, `resource_assets` | **Non-bookable or unavailable asset can be booked.** `machine_bookings.asset_id` is a single-column FK to `resource_assets.id` with no DB guard checking `is_bookable = TRUE` or `status NOT IN ('damaged', 'maintenance', 'lost', 'retired')`. | **Service layer** (lock `resource_assets` `FOR UPDATE`) | Validate `asset.is_bookable` and operational status on booking create/approve/check-in. |
| **X4** | `maintenance_records`, `machine_bookings`, `resource_assets` | **No cross-table overlap check between maintenance and bookings.** Approved/checked-in bookings can overlap `planned`/`in_progress` maintenance windows, and `maintenance_records` itself lacks a GiST `ExcludeConstraint`. *(M2 verified in Phase 7.3.6 `test_14_...`; prior ref: M2, M3)* | **Service layer** (lock `resource_assets` `FOR UPDATE` + range query both tables) | Serialize booking and maintenance writes by locking `resource_assets` first. |
| **X5** | `maintenance_records`, `resource_assets`, `resources` | **Failed / `conditional_hold` maintenance completion does not block return-to-service.** DB permits `status = 'completed'` with `inspection_outcome IN ('failed', 'conditional_hold')`. *(Verified in Phase 7.3.6 `test_15_...`; prior ref: M4)* | **Service layer** | Only restore `resource_assets.status = 'available'` and decrement `unavailable_qty` when `inspection_outcome == 'passed'`. |
| **X6** | `damage_reports`, `resource_allocations`, `resource_returns`, `resource_assets` | **Mismatched `allocation_id`, `return_id`, and `asset_id` links.** Composite FKs verify matching `(resource_id, resource_type)` only, not `return.allocation_id == report.allocation_id` or matching `asset_id`. *(Verified in Phase 7.3.6 `test_07_...`; prior ref: M1)* | **Service layer** | Validate exact allocation/return/asset linkage during damage report intake. |
| **X7** | `projects`, `project_members` | **`projects.lead_id` can drift from active `project_members` lead row.** Partial unique index guarantees at most one active lead per project, not that it equals `projects.lead_id`. *(Prior ref: M5)* | **Service layer** | Update `projects.lead_id` and `project_members` lead row inside one transaction. |
| **X8** | `audit_logs`, `inventory_movements` | **Append-only enforcement not yet active in PostgreSQL.** Both tables accept `UPDATE` and `DELETE` under the current DB role. *(Verified on `audit_logs` in Phase 7.3.7 `test_14_...`; prior ref: F7, N1)* | **DB role / Ops** (optional trigger) | Provision restricted runtime DB role with `INSERT`/`SELECT` only on `audit_logs` and `inventory_movements`. |

### Medium Severity (9 Findings)

| ID | Affected Tables | Finding & Evidence | Enforcement Boundary | Recommended Remediation |
| :--- | :--- | :--- | :--- | :--- |
| **X9** | `audit_logs` | **Runtime-verified SQLAlchemy `JSONB(none_as_null=False)` trap.** Passing Python `None` to `AuditLog.before_data` or `after_data` sends JSON `'null'::jsonb`, which **fails** `ck_audit_logs_json_objects_only`. *(Verified at runtime in Phase 7.3.7)* | **Model / Service** | Set `JSONB(none_as_null=True)` on nullable `AuditLog` JSONB columns in a future migration/model polish phase, and omit `None` keys in `record_audit_log()`. |
| **X10** | `resource_requests`, `resource_allocations` | **Request-backed `allocation.project_id` not locked to `request.project_id`.** *(Verified in Phase 7.3.6 `test_24_...`; prior ref: F6, M11)* | **Service layer** | Copy `request.project_id` automatically on request-backed checkout. |
| **X11** | `resource_allocations`, `resource_returns`, `resources` | **Lost-item accounting overloading.** `resource_returns.returned_qty` holds lost count when `return_condition = 'lost'`. *(Prior ref: F4)* | **Service layer** | Increment `allocation.lost_qty` (not `returned_qty`) and do not restore `on_hand_qty`. |
| **X12** | `inventory_movements`, `resources` | **Snapshot delta math not DB-checked.** DB checks non-negativity, `reserved + unavailable <= on_hand`, and non-zero change, not `after - before == ±quantity`. *(Verified in Phase 7.3.4 `test_f5_...`; prior ref: F5)* | **Service layer** | Route all writes through a single `apply_movement()` helper. |
| **X13** | `maintenance_records`, `damage_reports` | **Asset mismatch on linked damage report.** Maintenance for asset B can reference damage report for asset A of the same resource. *(Verified in Phase 7.3.6 `test_16_...`; prior ref: M7)* | **Service layer** | Assert `maintenance.asset_id == damage_report.asset_id` when both are non-null. |
| **X14** | `notifications`, `audit_logs` | **Polymorphic references have no FK & no payload secret redaction.** Nonexistent UUIDs are accepted; sensitive keys in `audit_logs` JSONB are not rejected. *(Verified in Phase 7.3.7 `test_07_...`, `test_15_...`; prior ref: N2, N3)* | **Service layer** | Validate target existence before insert; serialize audit payloads via explicit allowlist. |
| **X15** | `notifications` | **Duplicate notifications when `dedupe_key IS NULL` & mutable content.** *(Verified in Phase 7.3.7 `test_06_...`, `test_08_...`; prior ref: N4, N5)* | **Service layer** | Always emit deterministic `dedupe_key` for retryable events; restrict updates to `is_read`/`read_at`. |
| **X16** | `projects`, `resource_requests`, `resource_allocations`, `machine_bookings` | **No DB lifecycle guard on terminal projects.** `completed`/`cancelled` projects still accept new members, planned resources, requests, allocations, and bookings; `active` accepts `completed_at`. *(Verified in Phase 7.3.6 `test_20_...`; prior ref: M9, M10)* | **Service layer** | Block writes on terminal projects; block completion while active allocations/bookings exist. |
| **X17** | `users` (all modules) | **No DB guard preventing inactive users from receiving new assignments/approvals/bookings.** `users.is_active = FALSE` is soft-deactivation only; FKs accept inactive users. | **Service layer** | Check `user.is_active` for all human-initiated operations (exempting the inactive `system` actor on automated sweeps). |

### Low Severity (6 Findings)

| ID | Affected Tables | Finding & Evidence | Category |
| :--- | :--- | :--- | :--- |
| **X18** | `resource_request_items`, `resource_allocations` | **Redundant 2-column FKs.** Both tables carry `(resource_id, resource_type)` FK *and* `(resource_id, resource_type, usage_mode)` FK targeting `resources`. The 3-column FK strictly subsumes the 2-column FK. (`uq_resources_id_resource_type` itself is *not* redundant — used by 4 other tables.) | Redundancy |
| **X19** | `inventory_movements`, `maintenance_records` | **3 PostgreSQL 63-byte truncated constraint names** verified live: `..._requires_con_95df`, `..._unavailab_65d3`, and `..._require_bf90`. | Naming / Awareness |
| **X20** | `categories` | `ck_categories_no_self_parent` prevents `A → A`, **not** multi-hop cycles (`A → B → A`). Handle in category service. | Cycle check |
| **X21** | `audit_logs`, `inventory_movements`, `booking_events`, `user_roles` | **Intentional actor-delete asymmetry:** `audit_logs.actor_id` & `inventory_movements.actor_id` are `NOT NULL ON DELETE RESTRICT` (use inactive `system` user); `booking_events.actor_id` & `user_roles.assigned_by` are nullable `ON DELETE SET NULL`. | Design note |
| **X22** | `role_permissions` | `permission_id` uses `ON DELETE CASCADE` (definition table cleanup), whereas `role_id` and all business tables use `ON DELETE RESTRICT`. | Design note |
| **X23** | `audit_logs` | Missing standalone `(created_at)` index for global chronological admin audit browsing. | Query perf |

---

## 5. Existing vs. Missing Cross-Module Integration Coverage

All **117** existing PostgreSQL integration tests pass on `makerspace_v2_test`. The following **cross-module** scenarios are **not yet covered** and are recommended for Phase 7.3.9 (or alongside service-layer implementation):

| # | Proposed Cross-Module Test | Related Finding | Type |
| :--- | :--- | :--- | :--- |
| 1 | Booking referencing an asset with `is_bookable = FALSE` or `status = 'maintenance'` (characterize DB accepts it). | **X3** | DB characterization |
| 2 | Overlapping `machine_bookings` (`approved`) and `maintenance_records` (`planned`) on the same asset (characterize DB accepts it). | **X4** | DB characterization |
| 3 | `AuditLog(before_data=None, after_data=None)` serialization check confirming SQLAlchemy `Jsonb(None)` violates `ck_audit_logs_json_objects_only`. | **X9** | DB characterization |
| 4 | Inactive user (`is_active = FALSE`) referenced by `resource_requests`, `machine_bookings`, and `project_members` (characterize DB accepts it). | **X17** | DB characterization |
| 5 | Multi-hop category cycle (`A → B → A`) accepted by DB (`ck_categories_no_self_parent` only blocks `A → A`). | **X20** | DB characterization |
| 6 | Full end-to-end happy-path cross-module workflow row graph (User + Role → Category → Resource + Asset → Project + Member + BOM → Request + Review + Allocation + Return → Movement + Notification + AuditLog) asserting `ON DELETE RESTRICT` integrity across the chain. | **All** | Runtime workflow smoke |
| 7 | *Deferred until service layer exists:* concurrent `SELECT ... FOR UPDATE` stock reservation, double-return prevention, booking-vs-maintenance serialization, and `resource_assets` vs. `resources` reconciliation checks. | **X1–X4, X11, X12** | Service concurrency tests |

---

## 6. Database vs. Service-Layer Enforcement Summary

- **PostgreSQL-enforced (verified across 117 tests):** Non-negativity and `reserved + unavailable <= on_hand` checks; integer vs. consumable precision; composite `resource_type`/`usage_mode` consistency; single active asset allocation; single active project lead; `btree_gist` non-overlapping active bookings; `ON DELETE RESTRICT` history protection; non-null idempotency/dedupe uniqueness; JSONB object typing; self-review/self-approval blocks.
- **Service-layer / DB-role responsibilities:** Multi-table counter synchronization with `FOR UPDATE` locking (`X1`), `MATCH SIMPLE` nullable `asset_id` return guard (`X2`), `is_bookable`/asset-status checks on booking (`X3`), maintenance overlap & maintenance-vs-booking conflict checks (`X4`), inspection-gated return-to-service (`X5`), cross-table asset/allocation/return/project matching (`X6`, `X7`, `X10`, `X13`), append-only runtime DB roles (`X8`), JSONB `none_as_null` handling & secret allowlist (`X9`, `X14`), lost-item counter routing (`X11`), movement snapshot math (`X12`), notification dedupe/immutability (`X15`), terminal project write guards (`X16`), and active-user checks (`X17`).

---

## 7. Audit Status

Read-only audit complete. No files were modified other than creating this report. Stopped before implementing any fixes or starting Phase 7.3.9.
