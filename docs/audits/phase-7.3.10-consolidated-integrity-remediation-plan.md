# Phase 7.3.10 — Consolidated Integrity Remediation Plan

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Status:** Planning only — awaiting review and approval before implementing any fix.  
**Sources:** Audits and runtime test results from Phases 7.3.4–7.3.9 ([7.3.4 audit](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.4-inventory-allocation-runtime-audit.md), [7.3.4 results](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.4-inventory-allocation-runtime-test-results.md), [7.3.5 audit](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.5-maintenance-damage-project-runtime-audit.md), [7.3.6 results](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.6-maintenance-damage-project-runtime-test-results.md), [7.3.7 audit](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.7-notifications-audit-logs-runtime-audit.md), [7.3.7 results](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.7-notifications-audit-logs-runtime-test-results.md), [7.3.8 audit](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.8-cross-module-integrity-audit.md), [7.3.9 results](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.9-cross-module-runtime-test-results.md)).  
**Baseline Verified:** **129/129** PostgreSQL integration tests passing on `makerspace_v2_test`, **66/66** backend unit tests passing, Ruff clean, all 24 tables at `0` rows post-test.  
**Safety Confirmation:** No code, models, migrations, tests, databases, `.env`, Docker resources, dependencies, DB roles, or Git history were modified in this phase.

---

## 1. Executive Summary

All 24 SQLAlchemy models and initial migration `b6da89723292` have passed runtime PostgreSQL 15 verification. **No Critical schema defect requires rolling back migration `b6da89723292`.**

The remaining integrity work falls into three distinct tracks:

1. **Transactional Service Layer (majority of P0/P1/P2):** Row locking (`SELECT ... FOR UPDATE`), counter synchronization, cross-table conflict checks, return/loss/maintenance state machines, project lifecycle guards, active-user checks, and payload sanitization.
2. **One Targeted Model/Migration Polish (`X9` + optional `X18`/`X19`/`X23`):** Fixing the runtime-verified SQLAlchemy `JSONB(none_as_null=False)` trap on `AuditLog.before_data`/`after_data`, optionally adding `ix_audit_logs_created_at`, and removing redundant 2-column FKs.
3. **Database Operations / Runtime Role Hardening (`X8` / `F7` / `N1`):** Provisioning a least-privilege application DB role without `UPDATE`/`DELETE` on `audit_logs` and `inventory_movements`.

---

## 2. Master Findings Register (Deduplicated)

| Priority | Canonical ID | Original ID(s) | Severity | Description | Affected Tables | DB Enforced? | Service Needed? | Existing Test Coverage | Migration? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **P0** | **X1** | F1 | High | `resources.*_qty` not auto-synced with operational writes; lost-update risk under concurrency | `resources`, `resource_request_items`, `resource_allocations`, `resource_returns`, `inventory_movements` | Partial (single-row CHECKs) | **Yes** (`FOR UPDATE` by `resource_id ASC`) | `test_x1_...` (char.) | No |
| **P0** | **X2a** | F2 | High | `MATCH SIMPLE` skips `fk_returns_allocation_asset` when `resource_returns.asset_id IS NULL` | `resource_allocations`, `resource_returns` | No (nullable FK bypass) | **Yes** | `test_f2_...` (char.) | No |
| **P0** | **X2b** | F3 | High | `SUM(resource_returns.returned_qty)` can exceed `resource_allocations.allocated_qty` | `resource_allocations`, `resource_returns` | No (cross-row sum) | **Yes** (`FOR UPDATE` on allocation) | `test_x2_...` (char.) | No |
| **P0** | **X5** | M4 | High | Maintenance `completed` with `failed`/`conditional_hold` does not block returning asset to `available` | `maintenance_records`, `resource_assets`, `resources` | No | **Yes** | `test_15_m4_...`, `test_x5_...` (char.) | No |
| **P0** | **X11** | F4 | Medium* | `return_condition = 'lost'` must increment `lost_qty`, not `returned_qty`, and never restock `on_hand_qty` | `resource_allocations`, `resource_returns`, `resources` | No | **Yes** | Doc only | No |
| **P1** | **X3** | — | High | `machine_bookings` accepts non-bookable or `maintenance`/`damaged`/`lost`/`retired` assets | `machine_bookings`, `resource_assets` | No | **Yes** (`FOR UPDATE` on asset) | `test_x3_...` (char.) | No |
| **P1** | **X4a** | M2 | High | Overlapping `planned`/`in_progress` maintenance windows allowed on same asset | `maintenance_records`, `resource_assets` | No (no GiST exclusion) | **Yes** (`FOR UPDATE` on asset) | `test_14_m2_...` (char.) | Optional |
| **P1** | **X4b** | M3 | High | Overlapping `machine_bookings` (`approved`/`checked_in`) and `maintenance_records` allowed | `machine_bookings`, `maintenance_records`, `resource_assets` | No (cross-table) | **Yes** (`FOR UPDATE` on asset) | `test_x4_...` (char.) | No |
| **P1** | **X6** | M1 | High | `damage_reports` allows `return.allocation_id != report.allocation_id` and mismatched `asset_id` | `damage_reports`, `resource_allocations`, `resource_returns`, `resource_assets` | Partial (`res_id`, `type` only) | **Yes** | `test_07_m1_...`, `test_x6_...` (char.) | No |
| **P1** | **X7** | M5 | High | `projects.lead_id` can drift from active `project_members` lead row | `projects`, `project_members` | Partial (single active lead) | **Yes** (atomic update) | `test_x7_...` (char.) | No |
| **P1** | **X8** | F7, N1 | High | `audit_logs` and `inventory_movements` accept `UPDATE`/`DELETE` under current DB role | `audit_logs`, `inventory_movements` | No (no role/trigger) | **DB Role** + service policy | `test_14_n1_...`, `test_x8_...` (char.) | Optional trigger |
| **P1** | **X14a** | N2 | High | `audit_logs` JSONB accepts secrets/PII (only checks `jsonb_typeof = 'object'`) | `audit_logs` | No (structure only) | **Yes** (allowlist serializer) | — | No |
| **P1** | **X9** | — | Medium | SQLAlchemy `JSONB(none_as_null=False)` turns Python `None` into `'null'::jsonb`, failing CHECK | `audit_logs` | Rejects `'null'::jsonb` | **Yes** (omit `None`) | `test_x9_...` (char.) | **Model fix** (`none_as_null=True`) |
| **P2** | **X10** | F6, M11 | Medium | Request-backed `allocation.project_id` can differ from `request.project_id` | `resource_requests`, `resource_allocations` | No | **Yes** (copy at checkout) | `test_24_m11_...` (char.) | No |
| **P2** | **X12** | F5 | Medium | `inventory_movements` before/after snapshots not checked for `±quantity` delta math | `inventory_movements`, `resources` | Partial (bounds & non-zero) | **Yes** (`apply_movement()`) | `test_f5_...` (char.) | No |
| **P2** | **X13** | M7 | Medium | `maintenance_records` asset B can link `damage_reports` on asset A | `maintenance_records`, `damage_reports` | Partial (`res_id`, `type` only) | **Yes** | `test_16_m7_...` (char.) | No |
| **P2** | **X14b** | N3 | Medium | Polymorphic `(reference_type, reference_id)` / `(entity_type, entity_id)` have no FK | `notifications`, `audit_logs` | No | **Yes** (validate existence) | `test_07_n3_...`, `test_15_n3_...` (char.) | No |
| **P2** | **X15** | N4, N5 | Medium | Duplicate notifications when `dedupe_key IS NULL`; immutable fields updatable/deletable | `notifications` | Partial (non-null unique) | **Yes** | `test_06_...`, `test_08_n5_...` (char.) | No |
| **P2** | **X16** | M9, M10 | Medium | Terminal projects accept writes; `active` accepts `completed_at` | `projects`, `project_members`, `project_resources`, `resource_requests`, `resource_allocations`, `machine_bookings` | Partial | **Yes** | `test_20_m9_...` (char.) | No |
| **P2** | **X17** | — | Medium | Inactive users (`is_active = FALSE`) accepted on new requests, bookings, and projects | `users` (cross-module) | No | **Yes** | `test_x17_...` (char.) | No |
| **P2** | **M6** | M6 | Medium | `damage_reports` allows partial resolution fields while non-terminal | `damage_reports` | No | **Yes** | — | No |
| **P2** | **M8** | M8 | Medium | `maintenance_records` allows one-sided `scheduled_*` / `actual_*` timestamps | `maintenance_records` | Partial | **Yes** | — | No |
| **P2** | **N6** | N6 | Medium | `notifications.notification_type` & `reference_type` accept arbitrary non-empty strings | `notifications` | No | **Yes** (canonical enum) | `test_07_n3_...` | No |
| **P3** | **X18** | — | Low | Redundant 2-column FKs alongside 3-column FKs (`resource_id, type, usage_mode`) | `resource_request_items`, `resource_allocations` | Yes (subsumed) | No | — | Optional |
| **P3** | **X19** | F8, M12 | Low | 3 PostgreSQL 63-byte truncated constraint names (`_con_95df`, `_unavailab_65d3`, `_require_bf90`) | `inventory_movements`, `maintenance_records` | Yes (active) | No | Verified live | Optional |
| **P3** | **X20** | — | Low | Multi-hop `categories` cycle (`A → B → A`) allowed | `categories` | Direct self-only | **Yes** (category svc) | `test_x20_...` (char.) | No |
| **P3** | **X23** | N7 | Low | Missing standalone `(created_at DESC)` index on `audit_logs` | `audit_logs` | N/A | No | — | Optional |
| **P3** | **F9, F10, M13–M15, N8, N9, X21, X22** | F9, F10, M13–M15, N8, N9, X21, X22 | Low | Reconciliation bounds, idempotency key prefixing, intentional FK/actor design notes | Multiple | Verified | Convention | Verified | No |

*\*Promoted from Medium to P0 because misrouting `lost` into `returned_qty` or restocking `on_hand_qty` directly corrupts inventory totals.*

No High findings were downgraded.

---

## 3. Implementation Groups

### Group A — Inventory & Allocation Transaction Integrity (`X1`, `X2a`, `X2b`, `X10`, `X11`, `X12`, `F9`, `F10`)
- **Scope (service-only, no migration):**
  - Centralized `InventoryService.apply_movement()` locking `resources` via `SELECT ... FOR UPDATE` ordered by `id ASC` (`X1`, `X12`).
  - `RequestService` pool-level reservation approval + 48-hour expiry sweep using inactive `system` user.
  - `AllocationService` checkout copying `request.project_id` (`X10`), prefixing `idempotency_key` by operation type (`F10`), validating `user.is_active` (`X17`).
  - `ReturnService` locking `resource_allocations` `FOR UPDATE`, rejecting `asset_id IS NULL` for serialized allocations (`X2a`), checking `remaining_qty` (`X2b`), and routing `return_condition = 'lost'` to `lost_qty` without restocking `on_hand_qty` (`X11`).
- **Acceptance criteria:** Concurrent reservation/return tests pass with zero lost updates, zero over-returns, and exact `resources` ↔ `inventory_movements` reconciliation.

### Group B — Asset Booking & Maintenance Conflict Prevention (`X3`, `X4a`, `X4b`, `M8`)
- **Scope (service-only; optional GiST exclusion migration for `M2` later):**
  - Lock `resource_assets` `FOR UPDATE` before creating/approving/extending bookings or scheduling maintenance.
  - Block bookings when `is_bookable = FALSE` or `status IN ('maintenance', 'damaged', 'lost', 'retired')` (`X3`).
  - Reject overlapping `planned`/`in_progress` maintenance windows (`X4a`) and maintenance overlapping `approved`/`checked_in` bookings (`X4b`).
  - Validate paired `scheduled_*` / `actual_*` timestamps (`M8`).
- **Acceptance criteria:** Concurrent booking-vs-maintenance test allows exactly one conflicting operation; non-bookable/unavailable asset bookings are rejected with `409 Conflict` / `422`.

### Group C — Returns, Damage & Maintenance State Consistency (`X5`, `X6`, `X13`, `M6`, `M14`)
- **Scope (service-only):**
  - Enforce `inspection_outcome == 'passed'` before restoring `resource_assets.status = 'available'` and decrementing `unavailable_qty` (`X5`).
  - Validate `return.allocation_id == report.allocation_id` and matching `asset_id` on `damage_reports` (`X6`) and `maintenance_records` (`X13`).
  - Reject partial resolution fields on non-terminal damage report statuses (`M6`).
- **Acceptance criteria:** Failed/`conditional_hold` completions keep assets unavailable; mismatched asset/allocation/return links fail validation atomically.

### Group D — Project & User Ownership Consistency (`X7`, `X16`, `X17`, `X20`)
- **Scope (service-only):**
  - Atomic creation/transfer keeping `projects.lead_id` synchronized with the single active `project_members` lead row (`X7`).
  - Reject new members/resources/requests/allocations/bookings on `completed`/`cancelled` projects; forbid `completed_at` on non-terminal statuses; require zero active allocations/bookings before project completion (`X16`).
  - Reject inactive human users on all new mutating endpoints (`X17`, exempting the inactive `system` actor).
  - Detect multi-hop `categories` cycles via recursive ancestor walk (`X20`).
- **Acceptance criteria:** Ownership transfer is atomic; terminal projects reject new operational links; inactive users and category cycles are rejected.

### Group E — Audit Log & Inventory Ledger Protection (`X8` / `F7` / `N1`)
- **Scope (DB role SQL + ops config; optional trigger):**
  - Provision a dedicated runtime application role with `SELECT`, `INSERT` only (no `UPDATE`/`DELETE`) on `audit_logs` and `inventory_movements`.
  - Keep migration execution role separate from the runtime API role.
- **Acceptance criteria:** Integration test under the runtime role verifies `UPDATE` and `DELETE` on `audit_logs` and `inventory_movements` raise PostgreSQL `42501 insufficient_privilege`.

### Group F — Notification & Audit Payload Validation (`X9`, `X14a`, `X14b`, `X15`, `N6`)
- **Scope (1 small model/migration fix + service helpers):**
  - **Model polish (`X9`):** Change `AuditLog.before_data` and `AuditLog.after_data` to `JSONB(none_as_null=True)` (no DDL change needed in PostgreSQL; SQLAlchemy serialization fix only!).
  - Centralized `record_audit_log()` with explicit field allowlist (strips `password_hash`, tokens, secrets — `X14a`) and target existence check (`X14b`).
  - Centralized `emit_notification()` with canonical `notification_type`/`reference_type` enums (`N6`), deterministic `dedupe_key` (`X15`), and read-state-only mutation endpoint (`is_read`, `read_at`).
- **Acceptance criteria:** `AuditLog(before_data=None, after_data=None)` persists cleanly as SQL `NULL`; secret keys are stripped; duplicate retryable notifications are idempotent.

### Group G — Schema Naming, Redundant Constraints & Indexing (`X18`, `X19`, `X23`) — *Optional*
- **Scope (single optional Alembic cleanup migration):**
  - Drop redundant 2-column FKs `fk_request_items_resource_type` and `fk_allocations_resource_type` (`X18`).
  - Optionally shorten the 3 >63-byte CHECK constraint names (`X19`).
  - Optionally add `ix_audit_logs_created_at` on `(created_at DESC)` (`X23`).
- **Acceptance criteria:** Clean `alembic upgrade` and `alembic downgrade` round-trip on `makerspace_v2_test`; update corresponding assertion names in integration tests.

---

## 4. Dependency Graph & Recommended Execution Order

```mermaid
flowchart TD
    F["Group F: AuditLog JSONB fix + emit_notification/record_audit_log"]
    A["Group A: InventoryService + Request/Allocation/Return"]
    B["Group B: Booking + Maintenance Conflict Locks"]
    C["Group C: Damage + Return + Inspection State Guards"]
    D["Group D: Project + User + Category Guards"]
    E["Group E: Least-Privilege DB Runtime Role"]
    G["Group G: Optional Schema/Index Cleanup Migration"]

    F --> A
    F --> B
    F --> C
    F --> D
    A --> C
    D --> A
    D --> B
    A --> E
    F --> E
    E --> G
```

### Key Dependencies
1. **Start with Group F (`X9` + audit/notification helpers):** Every domain service in Groups A–D emits `audit_logs` and `notifications`, and `X9` prevents `AuditLog(before_data=None)` crashes immediately.
2. **Group D helpers (`require_active_user`, `require_open_project`)** feed into Groups A and B.
3. **Group A (`InventoryService.apply_movement`)** must precede **Group C** (damage/maintenance stock adjustments).
4. **Group E (DB roles)** should be applied after services are implemented and verified so runtime privilege tests cover real `INSERT`-only workflows.
5. **Group G (optional migration)** is independent and low-risk; defer until after core MVP services pass.

### Migration Impact Summary
- **No migration required:** Groups **A, B, C, D**, and **`X9`** (`JSONB(none_as_null=True)` is Python/SQLAlchemy-side only).
- **Optional migration only:** Group **E** (only if adding a DB trigger beyond role grants) and Group **G** (`X18`, `X19`, `X23`).

---

## 5. Test, Regression & Rollback Strategy

- **Preserve baseline:** Keep all **66** unit tests and **129** existing PostgreSQL characterization/integrity tests passing. When a service layer is introduced, add **service-level rejection & concurrency tests** (using two independent DB sessions / `ThreadPoolExecutor` against `makerspace_v2_test`) rather than deleting DB characterization tests.
- **New test suites required:**
  - Concurrency tests for Group A (`FOR UPDATE` stock reservation, double-return race) and Group B (booking vs. maintenance race).
  - Privilege test for Group E (`42501 insufficient_privilege` on `UPDATE`/`DELETE`).
  - `AuditLog(before_data=None)` persistence test once `X9` is fixed.
- **Migration rollback (if Group G is executed):** Run `alembic downgrade -1` on `makerspace_v2_test` first, verify schema diff matches `b6da89723292`, and re-run all 129 integration tests before touching `makerspace_v2`.
- **Fixture impact:** Existing test helpers in [conftest.py](file:///d:/Makerspace-Capstone/tests/integration/conftest.py) remain compatible; Group G constraint renames would only update assertion strings in `test_postgres_integrity_foundation.py`, `test_postgres_inventory_allocation_integrity.py`, and `test_postgres_maintenance_damage_project_integrity.py`.

---

## 6. Plan Status

Planning complete. **No remediation implemented.** Waiting for review and approval before starting Group F or any subsequent group.
