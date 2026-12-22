# Phase 7.3.7 — Notifications & Audit Logs Runtime PostgreSQL Test Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (initial Makerspace V2 schema)
**New Test File:** [test_postgres_notifications_audit_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_notifications_audit_integrity.py)
**Source Audit:** [phase-7.3.7-notifications-audit-logs-runtime-audit.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.7-notifications-audit-logs-runtime-audit.md)

---

## 1. Execution Summary

| Suite | Result | Warnings |
| --- | --- | --- |
| `tests/integration/test_postgres_notifications_audit_integrity.py` | **16 test functions (24 pytest items) — all passed** | 0 |
| `tests/integration` (complete suite) | **117 passed in 2.08s** (`13` booking + `24` foundation + `32` inventory/allocation + `24` maintenance/damage/project + `24` notifications/audit logs) | 0 |
| `tests/backend` (complete unit/metadata/DDL suite) | **66 passed in 1.63s** | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **0 rows across all 20 checked tables** | — |

### Database Identity Verification
Read-only query via `get_settings().test_database_url` and `validate_v2_test_database_target()` confirmed:
- `current_database()`: **`makerspace_v2_test`**
- `current_user`: **`makerspace_v2_test_user`**

### Protected Resources Confirmation
- **Main V2 database (`makerspace_v2`):** Untouched.
- **V1 database (port `5432`):** Untouched.
- **Models, migrations, `.env`, dependencies, Docker, DB roles, Git history:** Unchanged.

---

## 2. Key Runtime Discovery (Actionable for Future Service/Model Phase)

During initial execution, **6 `audit_logs` tests failed** with:

```text
psycopg.errors.CheckViolation: new row for relation "audit_logs" violates check constraint "ck_audit_logs_json_objects_only"
[parameters: {'before_data': Jsonb(None), 'after_data': Jsonb(None), ...}]
```

**Root cause:** In SQLAlchemy, `JSONB` defaults to `none_as_null=False`. Passing Python `None` explicitly to `AuditLog(before_data=None, after_data=None)` sends **JSON `'null'::jsonb`** instead of SQL `NULL`. Because `before_data IS NULL` is `FALSE` and `jsonb_typeof('null'::jsonb)` is `'null'` (`<> 'object'`), PostgreSQL rejects the row!

- **No model or migration was modified in this phase.**
- The test helper `_make_audit_log()` was updated to omit `before_data` / `after_data` when `None` so SQL `NULL` is emitted.
- **Recommended follow-up (future phase):** Set `JSONB(none_as_null=True)` on `AuditLog.before_data` and `AuditLog.after_data` (or ensure `record_audit_log()` omits `None` keys / uses `sqlalchemy.null()`).

---

## 3. Implemented Tests (16 Functions / 24 Pytest Items)

### Group 1 — Notifications (`notifications`)

| # | Test Function | Purpose | Actual PostgreSQL Behavior |
| :--- | :--- | :--- | :--- |
| 1 | `test_01_valid_unread_and_mark_as_read_notification` | Valid unread creation (plain & linked with `dedupe_key`) and mark-as-read transition. | Accepted |
| 2 | `test_02_notification_rejects_blank_type_title_and_message` | Rejects whitespace-only `notification_type`, `title`, and `message`. | `23514` `ck_notifications_notification_type_non_empty`, `ck_notifications_title_non_empty`, `ck_notifications_message_non_empty` |
| 3 | `test_03_notification_rejects_half_populated_reference_pair` | Rejects `(type, NULL)` and `(NULL, id)`. | `23514` `ck_notifications_reference_pair_consistency` |
| 4 | `test_04_notification_read_state_consistency_and_read_after_created` | Rejects `is_read=False` with `read_at`, `is_read=True` without `read_at`, and `read_at < created_at`. | `23514` `ck_notifications_read_state_consistency`, `ck_notifications_read_after_created` |
| 5 | `test_05_notification_rejects_invalid_recipient_and_blocks_user_delete` | Rejects missing `recipient_id` and blocks deleting referenced `User`. | `23503` `fk_notifications_recipient_id_users` |
| 6 | `test_06_notification_dedupe_key_unique_and_multiple_nulls_allowed` | Rejects duplicate non-null `dedupe_key`; allows multiple `NULL` rows (**N4 observation**). | `23505` `uq_notifications_dedupe_key`; multiple `NULL`s accepted |
| 7 | `test_07_n3_characterization_notification_polymorphic_nonexistent_ref_allowed` | **N3 DB observation:** Arbitrary `reference_type` + nonexistent UUID accepted. | Accepted (no FK) |
| 8 | `test_08_n5_characterization_notification_update_and_delete_currently_allowed` | **N5 DB observation:** `UPDATE` on `title`/`message` and `DELETE` succeed under current test role. | Accepted (not DB-restricted) |

### Group 2 — Audit Logs (`audit_logs`)

| # | Test Function | Purpose | Actual PostgreSQL Behavior |
| :--- | :--- | :--- | :--- |
| 9 | `test_09_valid_audit_log_creation_and_defaults` | Valid `audit_logs` with default `metadata = {}`, `entity_id IS NULL`, JSON objects, `correlation_id`, `idempotency_key`. | Accepted (when `before_data`/`after_data` omitted rather than `Jsonb(None)`) |
| 10 | `test_10_audit_log_rejects_blank_action_and_entity_type` | Rejects whitespace-only `action` and `entity_type`. | `23514` `ck_audit_logs_action_non_empty`, `ck_audit_logs_entity_type_non_empty` |
| 11 | `test_11_audit_log_rejects_non_object_jsonb_values` | Parametrized (3 fields × 3 non-objects = **9 items**): rejects `[]`, `"text"`, `123` in `before_data`, `after_data`, `metadata`. | `23514` `ck_audit_logs_json_objects_only` |
| 12 | `test_12_audit_log_idempotency_key_unique_and_multiple_nulls_allowed` | Rejects duplicate non-null `idempotency_key`; allows multiple `NULL` rows. | `23505` `uq_audit_logs_idempotency_key`; multiple `NULL`s accepted |
| 13 | `test_13_audit_log_blocks_referenced_user_delete` | Blocks deleting a `User` referenced by an `AuditLog`. | `23503` `fk_audit_logs_actor_id_users` |
| 14 | `test_14_n1_characterization_audit_log_update_and_delete_currently_allowed` | **N1 / F7 DB observation:** `UPDATE` and `DELETE` succeed on `audit_logs` under current test role. | Accepted (no trigger / restricted role yet) |
| 15 | `test_15_n3_characterization_audit_log_polymorphic_nonexistent_entity_allowed` | **N3 DB observation:** Nonexistent `entity_id` accepted. | Accepted (no FK) |

### Group 3 — Cross-Module Query & Index Sanity

| # | Test Function | Purpose | Actual PostgreSQL Behavior |
| :--- | :--- | :--- | :--- |
| 16 | `test_16_notification_and_audit_log_query_patterns` | Verifies unread notification listing, entity history ordering, and `correlation_id` lookup. | Exact expected rows returned |

---

## 4. Deviations from Proposed Cases

- **None** in test count or scope (all 16 proposed functions implemented, with `test_11` expanded into 9 parametrized items).
- `_make_audit_log()` omits `before_data` / `after_data` when `None` to avoid SQLAlchemy's default `JSONB(none_as_null=False)` behavior documented in Section 2.
- No duplicate of `test_audit_and_inventory_reject_invalid_actor_fk` was added.

---

## 5. Post-Test Cleanup Verification

Read-only count check on `makerspace_v2_test` (`makerspace_v2_test_user`) confirmed **0 rows** across all 20 checked tables:

`notifications: 0`, `audit_logs: 0`, `damage_reports: 0`, `maintenance_records: 0`, `projects: 0`, `project_members: 0`, `project_resources: 0`, `resource_requests: 0`, `resource_request_items: 0`, `request_reviews: 0`, `resource_allocations: 0`, `resource_returns: 0`, `inventory_movements: 0`, `machine_bookings: 0`, `booking_extensions: 0`, `booking_events: 0`, `users: 0`, `resources: 0`, `resource_assets: 0`, `categories: 0`.
