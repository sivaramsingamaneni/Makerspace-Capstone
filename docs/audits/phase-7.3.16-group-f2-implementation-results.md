# Phase 7.3.16 — Group F2: Audit & Notification Hardening Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — zero migrations added)
**Inspection Report:** [phase-7.3.16-group-f2-inspection.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.16-group-f2-inspection.md)

---

## 1. Files Created / Modified

| File | Action | Purpose |
| :--- | :--- | :--- |
| [references.py](file:///d:/Makerspace-Capstone/backend/app/services/references.py) | Created | Explicit `ENTITY_MODEL_REGISTRY`, `SYSTEM_ENTITY_TYPES`, `CANONICAL_ENTITY_TYPES`, `CANONICAL_REFERENCE_TYPES`, `CANONICAL_NOTIFICATION_TYPES`, and `validate_entity_reference()` (**X14b**, **N3**, **N6**). |
| [audit.py](file:///d:/Makerspace-Capstone/backend/app/services/audit.py) | Modified | Added recursive `sanitize_audit_payload()` (**X14a**) with key normalization, deep copy immutability, zero payload leakage in errors, and reference validation in `record_audit_log()`. |
| [notifications.py](file:///d:/Makerspace-Capstone/backend/app/services/notifications.py) | Modified | Added canonical type/reference/dedupe validation, SAVEPOINT-protected duplicate-key handling (**X15**), and `NotificationService.mark_as_read()` (**N5**). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exported `NotificationService`, `sanitize_audit_payload`, `validate_entity_reference`, and canonical constants. |
| [test_group_f2_hardening.py](file:///d:/Makerspace-Capstone/tests/backend/test_group_f2_hardening.py) | Created | 14 unit test items covering nested/list/normalized sensitive keys, immutability, unknown types, bad pairs, and blank dedupe keys. |
| [test_postgres_group_f2_hardening.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_f2_hardening.py) | Created | 3 PostgreSQL runtime tests including genuine two-session concurrent `dedupe_key` race. |
| [test_audit_notification_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_audit_notification_services.py) | Modified | Updated two F1 mock assertions for canonical `notification_type` and SAVEPOINT `begin_nested()` on non-null `dedupe_key`. |
| [test_postgres_audit_jsonb_and_helpers.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_audit_jsonb_and_helpers.py) | Modified | Updated three F1 tests to pass a real `project.id`, canonical `"system_notice"`, and direct ORM insert for the DB JSONB CHECK test. |

---

## 2. Implementation Summary

- **X14a — Recursive audit payload sanitization (`sanitize_audit_payload`):**
  - Inspects nested `dict`, `list`, and `tuple` values; normalizes camelCase, kebab-case, whitespace, and uppercase keys.
  - Rejects `password`, `password_hash`, `passwd`, `pwd`, `token`, `secret`, `api_key`, `apikey`, `authorization`, `auth_header`, `cookie`, `set_cookie`, `credential(s)`, `private_key`, `ssh_key`, `session_key`, `session_id`, `csrf`, `bearer`, `jwt` with a generic `ValidationError` containing **no** key names or payload contents.
  - Deep-copies safe payloads so caller-owned dicts/lists are never mutated.
- **X14b / N3 / N6 — Explicit canonical registry (`references.py`):**
  - Explicit static dictionary mapping 13 canonical entity types to SQLAlchemy models (no dynamic imports or unrestricted lookups).
  - Supports `SYSTEM_ENTITY_TYPES = {'session', 'system'}` with `entity_id=None` for global audit events.
  - **Important note:** Service-level validation does **not** create PostgreSQL foreign keys for polymorphic columns.
- **X15 / N5 — Notification integrity (`notifications.py`):**
  - Validates canonical `notification_type`, paired `(reference_type, reference_id)` existence, and non-blank `dedupe_key`.
  - Uses a SAVEPOINT (`session.begin_nested()`) for non-null `dedupe_key` inserts so PostgreSQL `23505` on `uq_notifications_dedupe_key` raises `DuplicateOperationError` without poisoning the caller's transaction; unrelated DB errors are re-raised.
  - `NotificationService.mark_as_read()` locks the row, verifies `recipient_id`, checks `read_at >= created_at`, and updates **only** `is_read` and `read_at`.
- **N1 — Explicitly Deferred:** Database-level append-only permissions on `audit_logs` and `inventory_movements` were **not** implemented here and remain assigned to **Group E**.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 14 new F2 items) | **97 passed in 1.54s** (83 prior + 14 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration/test_postgres_group_f2_hardening.py` | **3/3 passed in 0.43s** | 0 |
| `tests/integration` (complete suite) | **157 passed in 4.16s** (154 prior + 3 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### Genuine Two-Session Concurrency Outcome
- `test_concurrent_duplicate_dedupe_key_allows_exactly_one_insert` raced two independent `Session(pg_engine)` threads with the same `dedupe_key`: returned `["duplicate", "ok"]`, persisting **exactly 1** notification row.

---

## 4. Database Identity, Cleanup & Safety Confirmation

- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker containers/volumes, dependencies, DB roles, and Git history.
- **Groups E and G:** Not implemented.
