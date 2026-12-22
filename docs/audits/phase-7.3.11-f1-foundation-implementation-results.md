# Phase 7.3.11 — F1: AuditLog JSONB Fix & Shared Audit/Notification Foundation Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — no new migration required)

---

## 1. Files Changed

| File | Action | Summary |
| :--- | :--- | :--- |
| [audit.py](file:///d:/Makerspace-Capstone/backend/app/models/audit.py) | Modified | Changed `AuditLog.before_data` and `AuditLog.after_data` from `JSONB` to `JSONB(none_as_null=True)` (**X9** fix). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Created | Exports `record_audit_log` and `emit_notification`. |
| [services/audit.py](file:///d:/Makerspace-Capstone/backend/app/services/audit.py) | Created | Minimal `record_audit_log()` helper adding `AuditLog` to caller's transaction. |
| [services/notifications.py](file:///d:/Makerspace-Capstone/backend/app/services/notifications.py) | Created | Minimal `emit_notification()` helper adding `Notification` to caller's transaction. |
| [test_audit_notification_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_audit_notification_services.py) | Created | 7 focused unit tests for `JSONB(none_as_null=True)` metadata and both helpers. |
| [test_postgres_audit_jsonb_and_helpers.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_audit_jsonb_and_helpers.py) | Created | 5 focused PostgreSQL runtime integration tests for X9 JSONB behavior and savepoint rollback integration. |
| [test_postgres_cross_module_integrity.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_cross_module_integrity.py) | Modified | Updated `test_x9_...` to assert the fixed SQL `NULL` persistence behavior instead of the old `Jsonb(None)` failure. |

---

## 2. Implementation Details

### X9 — `JSONB(none_as_null=True)`
- `AuditLog.before_data` and `AuditLog.after_data` now emit SQL `NULL` when given Python `None` instead of JSON `'null'::jsonb`.
- `AuditLog.metadata_` (`metadata`) remains `NOT NULL` with `none_as_null=False` and default `'{}'::jsonb`.
- `ck_audit_logs_json_objects_only` remains unchanged and continues rejecting non-object JSONB values (`[]`, strings, numbers).

### Transaction Behaviour
- **`record_audit_log()`:** Calls `session.add(entry)` only — never calls `session.commit()` or `session.flush()`, never catches/swallows exceptions, defaults `metadata` to `{}`.
- **`emit_notification()`:** Calls `session.add(notification)` only — never calls `session.commit()` or `session.flush()`, never catches/swallows exceptions.
- Full payload allowlist, canonical enums, deduplication policy, and polymorphic reference validation remain intentionally deferred to a later Group F step.

### Migration Impact
- **None.** `JSONB(none_as_null=True)` is a SQLAlchemy Python-side serialization flag; PostgreSQL DDL, column types, defaults, and constraints are unchanged. Migration `b6da89723292` was not modified and no new migration was generated.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 7 new F1 tests) | **73 passed in 3.43s** (66 prior + 7 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration` (complete suite, incl. 5 new F1 tests) | **134 passed in 2.65s** (129 prior + 5 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### New Tests Added
- **Unit (`test_audit_notification_services.py` — 7 tests):**
  1. `test_audit_log_nullable_jsonb_uses_none_as_null`
  2. `test_record_audit_log_constructs_and_adds_without_commit`
  3. `test_record_audit_log_defaults_optional_fields`
  4. `test_record_audit_log_propagates_session_errors`
  5. `test_emit_notification_constructs_and_adds_without_commit`
  6. `test_emit_notification_defaults_optional_fields`
  7. `test_emit_notification_propagates_session_errors`
- **PostgreSQL Integration (`test_postgres_audit_jsonb_and_helpers.py` — 5 tests):**
  1. `test_audit_log_both_jsonb_explicit_none_persist_as_sql_null`
  2. `test_audit_log_only_before_data_or_only_after_data_set`
  3. `test_audit_log_both_valid_json_objects_persist`
  4. `test_audit_log_invalid_jsonb_structure_still_rejected`
  5. `test_helpers_participate_in_caller_savepoint_rollback`

---

## 4. Database Identity, Cleanup & Safety Confirmation

- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker resources, dependencies, DB roles, and Git pushes/merges.
- **Scope boundary:** Stopped after F1 results report; did not proceed to Group A or remaining Group F items.
