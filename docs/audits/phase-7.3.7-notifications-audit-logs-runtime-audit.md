# Phase 7.3.7 — Notifications & Audit Logs Runtime Integrity Audit

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Scope:** Read-only audit of `notifications.py`, `audit.py`, initial migration `b6da89723292`, existing unit/integration tests, and prior audit reports (Phases 7.3.1–7.3.6).  
**No models, migrations, databases, Docker resources, `.env`, dependencies, or Git state were modified.**

---

## 1. Existing Model & Database Structure

| Table | Model | Key Role |
| :--- | :--- | :--- |
| `notifications` | `Notification` ([notifications.py](file:///d:/Makerspace-Capstone/backend/app/models/notifications.py)) | In-app-only user notifications (no email/push delivery in MVP) with optional polymorphic `(reference_type, reference_id)` link and optional `dedupe_key`. |
| `audit_logs` | `AuditLog` ([audit.py](file:///d:/Makerspace-Capstone/backend/app/models/audit.py)) | Cross-cutting operational/security audit trail with `JSONB` `before_data`, `after_data`, and `metadata` (`metadata_` in Python), `correlation_id`, and optional `idempotency_key`. |

### Column Overview
- **`notifications`:**
  - **Required:** `id` (`UUID`, `gen_random_uuid()`), `recipient_id` (`UUID` FK → `users.id`, `ON DELETE RESTRICT`), `notification_type` (`VARCHAR(50)`), `title` (`VARCHAR(150)`), `message` (`TEXT`), `is_read` (`BOOLEAN`, default `false`), `created_at` (`TIMESTAMPTZ`, default `now()`).
  - **Nullable:** `reference_type` (`VARCHAR(50)`), `reference_id` (`UUID`), `read_at` (`TIMESTAMPTZ`), `dedupe_key` (`VARCHAR(150)`).
  - **No `updated_at`** column.
- **`audit_logs`:**
  - **Required:** `id` (`UUID`, `gen_random_uuid()`), `actor_id` (`UUID` FK → `users.id`, `ON DELETE RESTRICT`), `action` (`VARCHAR(80)`), `entity_type` (`VARCHAR(50)`), `metadata` (`JSONB`, default `'{}'::jsonb`), `created_at` (`TIMESTAMPTZ`, default `now()`).
  - **Nullable:** `entity_id` (`UUID`), `before_data` (`JSONB`), `after_data` (`JSONB`), `reason` (`TEXT`), `correlation_id` (`VARCHAR(100)`), `idempotency_key` (`VARCHAR(120)`).
  - **No `updated_at`** column.

### Existing Test Coverage
- Unit/DDL: [test_notification_models.py](file:///d:/Makerspace-Capstone/tests/backend/test_notification_models.py) (3 tests) and [test_audit_models.py](file:///d:/Makerspace-Capstone/tests/backend/test_audit_models.py) (3 tests).
- Runtime PostgreSQL: Only `test_audit_and_inventory_reject_invalid_actor_fk` in [test_postgres_integrity_foundation.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_integrity_foundation.py) covers `audit_logs`. **No** runtime PostgreSQL tests exist yet for `notifications` or for `audit_logs` CHECKs, JSONB rules, indexes, `idempotency_key`, or append-only behavior.

---

## 2. PostgreSQL-Enforced Constraints & Indexes (Verified in Migration `b6da89723292`)

All constraint names are well under PostgreSQL's 63-byte identifier limit (no truncation).

### A. `notifications`
- **CHECK constraints:**
  - `ck_notifications_notification_type_non_empty`: `length(btrim(notification_type)) > 0`
  - `ck_notifications_title_non_empty`: `length(btrim(title)) > 0`
  - `ck_notifications_message_non_empty`: `length(btrim(message)) > 0`
  - `ck_notifications_reference_pair_consistency`: `(reference_type IS NULL) = (reference_id IS NULL)`
  - `ck_notifications_read_state_consistency`: `(is_read = FALSE AND read_at IS NULL) OR (is_read = TRUE AND read_at IS NOT NULL)`
  - `ck_notifications_read_after_created`: `read_at IS NULL OR read_at >= created_at`
- **Unique & FK:**
  - `uq_notifications_dedupe_key` (`UNIQUE (dedupe_key)`, nullable — multiple `NULL`s permitted)
  - `fk_notifications_recipient_id_users`: `recipient_id → users(id)` (`ON DELETE RESTRICT`)
- **Indexes:**
  - `ix_notifications_recipient_unread_created`: `(recipient_id, created_at) WHERE is_read = false`
  - `ix_notifications_recipient_created`: `(recipient_id, created_at)`
  - `ix_notifications_reference`: `(reference_type, reference_id) WHERE reference_id IS NOT NULL`

### B. `audit_logs`
- **CHECK constraints:**
  - `ck_audit_logs_action_non_empty`: `length(btrim(action)) > 0`
  - `ck_audit_logs_entity_type_non_empty`: `length(btrim(entity_type)) > 0`
  - `ck_audit_logs_json_objects_only`: `before_data` (if non-null), `after_data` (if non-null), and `metadata` must satisfy `jsonb_typeof(...) = 'object'`
- **Unique & FK:**
  - `uq_audit_logs_idempotency_key` (`UNIQUE (idempotency_key)`, nullable — multiple `NULL`s permitted)
  - `fk_audit_logs_actor_id_users`: `actor_id → users(id)` (`ON DELETE RESTRICT`)
- **Indexes:**
  - `ix_audit_logs_entity_created`: `(entity_type, entity_id, created_at) WHERE entity_id IS NOT NULL`
  - `ix_audit_logs_actor_created`: `(actor_id, created_at)`
  - `ix_audit_logs_action_created`: `(action, created_at)`
  - `ix_audit_logs_correlation_id`: `(correlation_id) WHERE correlation_id IS NOT NULL`

---

## 3. Service-Layer-Only Requirements

1. **Append-only enforcement on `audit_logs`:** Service layer must only `INSERT` audit records; never `UPDATE` or `DELETE`.
2. **Allowlist payload serialization:** `before_data`, `after_data`, and `metadata` must never include password hashes, secrets, tokens, or unnecessary personal data.
3. **Notification immutability (except read state):** Only `is_read` and `read_at` should change after creation.
4. **Canonical `notification_type`, `reference_type`, `entity_type`, and `action` registries:** Enforce application-level enums/constants when emitting events.
5. **Deterministic `dedupe_key` and `idempotency_key` generation:** Always populate keys for retryable/scheduled workflows (e.g., reservation expiry, booking no-show, approval notifications).
6. **Polymorphic reference existence validation:** Verify target records exist in the originating transaction when creating `notifications` and `audit_logs`.
7. **System-generated events:** Use the dedicated inactive, non-loginable `system` user UUID for `audit_logs.actor_id` (consistent with `inventory_movements.actor_id NOT NULL`).

---

## 4. Findings & Risk Classification

| ID | Severity | Area | Finding / Scenario | Owner |
| :--- | :--- | :--- | :--- | :--- |
| **N1** | **High** | `audit_logs` append-only enforcement | PostgreSQL does **not** block `UPDATE` or `DELETE` on `audit_logs` (no trigger or restricted runtime role yet; aligns with Phase 7.3.4 **F7**). | **Ops / DB role phase** (optional trigger) |
| **N2** | **High** | Sensitive data in `audit_logs` JSONB | `ck_audit_logs_json_objects_only` ensures JSON objects only — it does **not** reject keys like `password_hash`, `token`, or `secret`. | **Service layer** (allowlist serializer) |
| **N3** | **Medium** | Polymorphic reference integrity | Neither `notifications.(reference_type, reference_id)` nor `audit_logs.(entity_type, entity_id)` has a FK; rows can reference nonexistent UUIDs or arbitrary type strings. | **Service layer** |
| **N4** | **Medium** | `notifications` duplicate risk when `dedupe_key IS NULL` | Because `dedupe_key` is nullable `UNIQUE`, PostgreSQL allows unlimited duplicate notifications with `dedupe_key = NULL`. | **Service layer** |
| **N5** | **Medium** | `notifications` mutation / deletion | PostgreSQL allows `UPDATE` on immutable columns (`recipient_id`, `title`, `message`, `notification_type`) and `DELETE` of unread notifications. Retention policy is not DB-enforced. | **Service layer** / **Ops** |
| **N6** | **Medium** | `notifications.notification_type` & `reference_type` unconstrained | Only non-empty trimmed length is checked; typos like `'bokking_approved'` or `'resorce_request'` are accepted. | **Service layer** |
| **N7** | **Low** | `audit_logs` missing standalone `(created_at)` index | Existing indexes lead with `entity_type`, `actor_id`, `action`, or `correlation_id`. Global chronological admin audit feeds may perform sequential scans as the table grows. | **Optional schema change** |
| **N8** | **Low** | `audit_logs.entity_id` optionality vs. `notifications` | `audit_logs` allows `entity_type` with `entity_id IS NULL` (useful for system-wide events such as login or policy updates), unlike `notifications` which requires both or neither. | **Intentional / documented** |
| **N9** | **Low** | System-actor design consistency | `audit_logs.actor_id` is `NOT NULL` (`ON DELETE RESTRICT`, matching `inventory_movements`), whereas `booking_events.actor_id` is nullable (`ON DELETE SET NULL`). Service layer should consistently use the inactive `system` user for automated `audit_logs` entries. | **Awareness** |

---

## 5. Proposed PostgreSQL Runtime Integration Tests (No Duplication)

Target file: `tests/integration/test_postgres_notifications_audit_integrity.py`

*(Skips `test_audit_and_inventory_reject_invalid_actor_fk`, which already exists in `test_postgres_integrity_foundation.py`.)*

### Group 1 — Notifications (`notifications`)
1. Valid unread notification creation (with and without polymorphic `(reference_type, reference_id)` and `dedupe_key`) and valid mark-as-read transition (`is_read = True`, `read_at >= created_at`).
2. Reject blank/whitespace-only `notification_type`, `title`, and `message` (`23514`).
3. Reject half-populated `(reference_type, reference_id)` in both directions (`23514`, `ck_notifications_reference_pair_consistency`).
4. Reject `is_read = False` with `read_at IS NOT NULL`, `is_read = True` with `read_at IS NULL`, and `read_at < created_at` (`23514`).
5. Reject invalid `recipient_id` (`23503`) and block deleting a `User` referenced by a `Notification` (`23503`, `fk_notifications_recipient_id_users`).
6. Reject duplicate non-null `dedupe_key` (`23505`, `uq_notifications_dedupe_key`), while allowing multiple notifications with `dedupe_key IS NULL` (**N4 characterization**).
7. **N3 Characterization:** Demonstrate that a polymorphic `(reference_type, reference_id)` pointing to a nonexistent UUID is accepted by PostgreSQL.
8. **N5 Characterization:** Demonstrate that `UPDATE` on `title`/`message` and `DELETE` on `notifications` currently succeed under the test DB role.

### Group 2 — Audit Logs (`audit_logs`)
9. Valid `audit_logs` creation with `metadata` default (`{}`), `before_data`/`after_data` objects, `reason`, `correlation_id`, `idempotency_key`, and `entity_id IS NULL`.
10. Reject blank/whitespace-only `action` and `entity_type` (`23514`).
11. Reject non-object JSONB (`[]`, `"str"`, `123`) in `before_data`, `after_data`, and `metadata` (`23514`, `ck_audit_logs_json_objects_only`).
12. Reject duplicate non-null `idempotency_key` (`23505`, `uq_audit_logs_idempotency_key`), while allowing multiple entries with `idempotency_key IS NULL`.
13. Block deleting a `User` referenced by an `AuditLog` (`23503`, `fk_audit_logs_actor_id_users`).
14. **N1 Characterization:** Demonstrate that `UPDATE` and `DELETE` on `audit_logs` currently succeed under the test DB role (no append-only trigger/privilege restriction yet).
15. **N3 Characterization:** Demonstrate that `audit_logs.(entity_type, entity_id)` pointing to a nonexistent UUID is accepted by PostgreSQL.

### Group 3 — Cross-Module Query & Index Sanity
16. Verify unread/recent notification listing and `audit_logs` lookup by `(entity_type, entity_id, created_at)` and `correlation_id` return exact expected rows across multiple users and entities.

---

## 6. Recommendations (Separated)

### A. Optional Future Schema / Database Changes (Not Required for Current Phase)
1. Provision restricted runtime PostgreSQL role(s) with `INSERT`/`SELECT` only (no `UPDATE`/`DELETE`) on `audit_logs` and `inventory_movements` — resolves **N1** / **F7**.
2. Consider adding `ix_audit_logs_created_at` on `audit_logs (created_at DESC)` if global chronological admin audit browsing becomes a frequent query (**N7**).
3. Optionally add a PostgreSQL `BEFORE UPDATE OR DELETE` trigger on `audit_logs` (or enforce solely via DB role privileges + partitioning for retention).

### B. Service-Layer Recommendations
1. Implement centralized `emit_notification()` and `record_audit_log()` helpers using canonical event/type registries and allowlist payload sanitization (**N2**, **N6**).
2. Always populate deterministic `dedupe_key` / `idempotency_key` for retryable and scheduled operations (**N4**).
3. Validate referenced entity existence before inserting polymorphic links (**N3**).
4. Restrict notification mutation endpoints to `is_read` / `read_at` only (**N5**).
5. Use the dedicated inactive, non-loginable `system` user for automated `audit_logs` events (**N9**).
