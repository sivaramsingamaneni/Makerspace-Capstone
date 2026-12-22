# Phase 7.3.16 — Group F2: Audit & Notification Hardening Inspection

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only inspection — no code, models, migrations, tests, databases, `.env`, Docker resources, DB roles, or Git state were modified.  
**Findings Reviewed:** `X14a`, `X14b`, `X15`, `N1`, `N3`, `N5`, `N6`.

*(Note: the notification model file is `backend/app/models/notifications.py` — plural.)*

---

## 1. Current Implementation Architecture

- **Audit model:** [audit.py](file:///d:/Makerspace-Capstone/backend/app/models/audit.py) (`AuditLog` → `audit_logs`, `JSONB(none_as_null=True)` on `before_data`/`after_data`, `JSONB` `NOT NULL` default `'{}'::jsonb` on `metadata`, no `updated_at`, `actor_id` `NOT NULL ON DELETE RESTRICT`).
- **Audit helper:** [services/audit.py](file:///d:/Makerspace-Capstone/backend/app/services/audit.py) (`record_audit_log()` — enqueues `AuditLog` via `session.add()`, never commits, never swallows errors). **No** payload allowlist, secret stripping, or entity-reference validation yet.
- **Notification model:** [notifications.py](file:///d:/Makerspace-Capstone/backend/app/models/notifications.py) (`Notification` → `notifications`, in-app only, nullable `(reference_type, reference_id)` and `dedupe_key`, no `updated_at`, `recipient_id` `NOT NULL ON DELETE RESTRICT`).
- **Notification helper:** [services/notifications.py](file:///d:/Makerspace-Capstone/backend/app/services/notifications.py) (`emit_notification()` — enqueues `Notification` via `session.add()`, never commits, never swallows errors). **No** canonical enum, reference validation, or `mark_as_read()` service yet.

---

## 2. All Current Call Sites

### A. `record_audit_log()` (16 call sites across 8 files)

| Service File | Action(s) | `entity_type` |
| :--- | :--- | :--- |
| [allocations.py](file:///d:/Makerspace-Capstone/backend/app/services/allocations.py) | `allocation.request_checkout`, `allocation.direct_staff` | `resource_allocation` |
| [bookings.py](file:///d:/Makerspace-Capstone/backend/app/services/bookings.py) | `booking.submitted`, `booking.approved` | `machine_booking` |
| [categories.py](file:///d:/Makerspace-Capstone/backend/app/services/categories.py) | `category.parent_updated` | `category` |
| [damage.py](file:///d:/Makerspace-Capstone/backend/app/services/damage.py) | `damage_report.created`, `damage_report.{resolved,written_off}` | `damage_report` |
| [maintenance.py](file:///d:/Makerspace-Capstone/backend/app/services/maintenance.py) | `maintenance.scheduled`, `maintenance.completed` | `maintenance_record` |
| [projects.py](file:///d:/Makerspace-Capstone/backend/app/services/projects.py) | `project.created`, `project.lead_transferred`, `project_member.added`, `project_resource.added`, `project.completed`, `project.cancelled` | `project` |
| [requests.py](file:///d:/Makerspace-Capstone/backend/app/services/requests.py) | `request_item.{approved,partially_approved}`, `request_item.reservation_expired` | `resource_request_item` |
| [returns.py](file:///d:/Makerspace-Capstone/backend/app/services/returns.py) | `allocation.return_{condition}` | `resource_return` |

Currently no call site passes credentials/tokens, **but nothing prevents a future caller from passing sensitive keys**.

### B. `emit_notification()` (10 call sites across 6 files)

| Service File | `notification_type` | `reference_type` |
| :--- | :--- | :--- |
| [allocations.py](file:///d:/Makerspace-Capstone/backend/app/services/allocations.py) | `allocation_created` (×2) | `resource_allocation` |
| [bookings.py](file:///d:/Makerspace-Capstone/backend/app/services/bookings.py) | `booking_approved` | `machine_booking` |
| [damage.py](file:///d:/Makerspace-Capstone/backend/app/services/damage.py) | `damage_report_resolved`, `damage_report_written_off` | `damage_report` |
| [projects.py](file:///d:/Makerspace-Capstone/backend/app/services/projects.py) | `project_lead_assigned` (×2), `project_completed` | `project` |
| [requests.py](file:///d:/Makerspace-Capstone/backend/app/services/requests.py) | `request_item_approved`, `request_item_partially_approved`, `reservation_expired` | `resource_request` |
| [returns.py](file:///d:/Makerspace-Capstone/backend/app/services/returns.py) | `return_recorded` | `resource_allocation` |

No service currently updates `notifications` (e.g., `mark_as_read()`) or deletes them.

---

## 3. Existing PostgreSQL Enforcement vs. Missing Protections

### PostgreSQL-Enforced (`b6da89723292`)
- `audit_logs`: `ck_audit_logs_action_non_empty`, `ck_audit_logs_entity_type_non_empty`, `ck_audit_logs_json_objects_only`, `uq_audit_logs_idempotency_key` (nullable `UNIQUE`), `fk_audit_logs_actor_id_users` (`ON DELETE RESTRICT`), 4 query indexes.
- `notifications`: `ck_notifications_notification_type_non_empty`, `ck_notifications_title_non_empty`, `ck_notifications_message_non_empty`, `ck_notifications_reference_pair_consistency`, `ck_notifications_read_state_consistency`, `ck_notifications_read_after_created`, `uq_notifications_dedupe_key` (nullable `UNIQUE`), `fk_notifications_recipient_id_users` (`ON DELETE RESTRICT`), 3 query indexes.
- **Not DB-enforced:** Secret/PII filtering, canonical `notification_type`/`entity_type`/`reference_type` values, polymorphic target existence, append-only `UPDATE`/`DELETE` blocking (deferred to Group E DB roles), immutable notification content protection.

---

## 4. Findings Mapped to `X14a`, `X14b`, `X15`, `N1`, `N3`, `N5`, `N6`

| ID | Risk | Smallest Safe Layer | Recommended Resolution |
| :--- | :--- | :--- | :--- |
| **X14a** (N2) | **High** — Secrets/PII can enter `audit_logs` JSONB | Service layer | Add `sanitize_audit_payload()` rejecting/redacting sensitive keys (`password`, `password_hash`, `token`, `secret`, `api_key`, `authorization`, `cookie`, `credential`, `private_key`, etc.) recursively across `before_data`, `after_data`, and `metadata` inside `record_audit_log()`. |
| **X14b / N3** | **Medium** — Polymorphic refs can point to nonexistent entities | Service layer | Add `validate_entity_reference(session, entity_type, entity_id)` using an explicit registry mapping canonical entity types (`resource_allocation`, `machine_booking`, `category`, `damage_report`, `maintenance_record`, `project`, `resource_request`, `resource_request_item`, `resource_return`, `resource`, `resource_asset`, `user`, `session`) to SQLAlchemy models. Validate existence when `validate_reference=True` (skip for non-table types like `session`). |
| **X15 / N4** | **Medium** — Nullable `dedupe_key` allows duplicate notifications | Service layer | Require non-empty `dedupe_key` when `require_dedupe=True` (default `True` or keep optional for ad-hoc notices while enforcing on all workflow emits), and document PostgreSQL `uq_notifications_dedupe_key` handling for concurrent inserts. |
| **N5** | **Medium** — Notification content fields are mutable / deletable | Service layer | Add `NotificationService.mark_as_read(session, *, notification_id, recipient_id, read_at=None)` that updates **only** `is_read` and `read_at` (never `title`, `message`, `recipient_id`, `notification_type`, or `reference_*`). |
| **N6** | **Medium** — Arbitrary `notification_type` / `reference_type` strings | Service layer | Define `CANONICAL_NOTIFICATION_TYPES` and `CANONICAL_REFERENCE_TYPES` covering all active call sites plus core MVP types; validate inside `emit_notification()`. |
| **N1** | **High** — `audit_logs` append-only not DB-enforced yet | **Group E** (DB role / Ops) | Out of scope for F2 code changes; keep **Group E** responsible for least-privilege runtime DB role without `UPDATE`/`DELETE` on `audit_logs` and `inventory_movements`. |

---

## 5. Migration Decision: **No migration required**

All Group F2 protections (`X14a`, `X14b`/`N3`, `X15`/`N4`, `N5`, `N6`) belong in the service layer using existing tables, constraints, and unique indexes. `N1` belongs to Group E (PostgreSQL runtime role grants, optionally a trigger later). Migration `b6da89723292` remains completely untouched.

---

## 6. Dependencies & Security/Privacy Risks

- **Privacy risk:** Any future API layer passing raw Pydantic/ORM dicts into `record_audit_log()` could leak `password_hash`, JWT tokens, or session secrets — `sanitize_audit_payload()` eliminates that risk at the single choke point.
- **Dependency:** `X14b` (model registry) should validate `entity_type` / `reference_type` **before** checking row existence, and `N6` should reuse the same `CANONICAL_REFERENCE_TYPES` map.
- **Existing test impact:** Existing `test_postgres_notifications_audit_integrity.py` tests bypass `emit_notification()`/`record_audit_log()` and insert directly via ORM, so all 154 existing integration tests remain unaffected.

---

## 7. Required Tests After Approval

- **Unit tests (`tests/backend/test_group_f2_hardening.py`):**
  - Sensitive key redaction/rejection in `before_data`, `after_data`, `metadata` (including nested dicts/lists).
  - Canonical `notification_type`, `reference_type`, and `entity_type` validation.
  - Rejecting half-populated `(reference_type, reference_id)` and blank `dedupe_key`.
  - `mark_as_read()` updates only `is_read` and `read_at`.
- **PostgreSQL integration tests (`tests/integration/test_postgres_group_f2_hardening.py` on `makerspace_v2_test`):**
  - Valid & nonexistent polymorphic reference rejection via `record_audit_log()` and `emit_notification()`.
  - `sanitize_audit_payload()` ensures sensitive keys are never persisted to `audit_logs`.
  - Concurrent duplicate `emit_notification()` with the same `dedupe_key` across two independent sessions allows exactly 1 insert.
  - `mark_as_read()` enforces recipient ownership and preserves immutable content.

---

## 8. Inspection Status

Read-only inspection complete. **Stopped before implementation** — awaiting explicit approval to proceed with Group F2.
