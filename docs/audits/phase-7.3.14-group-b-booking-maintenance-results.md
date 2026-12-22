# Phase 7.3.14 — Group B: Booking & Maintenance Consistency Results

**Date:** 2026-12-22
**Branch:** `develop`
**Database Target:** `makerspace_v2_test` (`127.0.0.1:5433`, role `makerspace_v2_test_user`)
**Migration Revision:** `b6da89723292` (unchanged — no migration added)
**Inspection Report:** [phase-7.3.14-group-b-inspection.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.3.14-group-b-inspection.md)

---

## 1. Initial Findings & Existing Protections Discovered

- **Existing DB protections:** `machine_bookings` had GiST `excl_no_overlapping_active_bookings` (`tstzrange '[)'`), `end_time > start_time`, no self-approval, check-in field checks, and `uq_pending_user_asset_slot`. `resource_assets` enforced `bookable_requires_onsite_usage_mode`, `non_bookable_no_max_duration`, and composite FK to `resources`. `maintenance_records` enforced active asset schedule presence (`..._require_bf90`), timestamp ordering, and inspection consistency.
- **Missing protections:** No `BookingService` or `MaintenanceService` existed, leaving **X3** (ineligible asset bookings), **X4a** (overlapping maintenance windows), and **X4b** (booking-vs-maintenance overlap) unguarded at the service layer.

---

## 2. Changes Implemented

| File | Action | Summary |
| :--- | :--- | :--- |
| [guards.py](file:///d:/Makerspace-Capstone/backend/app/services/guards.py) | Modified | Added `lock_assets()` (deterministic ascending ID `SELECT ... FOR UPDATE`) and `assert_asset_bookable()` (**X3**). |
| [bookings.py](file:///d:/Makerspace-Capstone/backend/app/services/bookings.py) | Created | `BookingService.create_booking()` and `BookingService.approve_booking()` (**X3**, **X4b**). |
| [maintenance.py](file:///d:/Makerspace-Capstone/backend/app/services/maintenance.py) | Created | `MaintenanceService.schedule_maintenance()` (**X4a**, **X4b**, paired schedule windows **M8**). |
| [services/\_\_init\_\_.py](file:///d:/Makerspace-Capstone/backend/app/services/__init__.py) | Modified | Exports `BookingService`, `MaintenanceService`, `lock_assets`, and `assert_asset_bookable`. |
| [test_group_b_services.py](file:///d:/Makerspace-Capstone/tests/backend/test_group_b_services.py) | Created | 2 unit test functions covering `assert_asset_bookable()` and input guards. |
| [test_postgres_group_b_services.py](file:///d:/Makerspace-Capstone/tests/integration/test_postgres_group_b_services.py) | Created | 4 PostgreSQL runtime tests covering all 11 required scenarios, including genuine two-session booking-vs-maintenance race. |

### Resolution Details
- **X3 (Booking eligibility):** Both `create_booking()` and `approve_booking()` acquire `lock_assets(session, [asset_id])` before calling `assert_asset_bookable()`, rejecting `is_bookable = FALSE`, `usage_mode = 'take_away'`, any `status != 'available'`, `end_time <= start_time`, and durations exceeding `max_booking_duration_minutes`. Both reuse `require_active_user()` and `require_open_project()`.
- **X4a (Maintenance overlap):** `schedule_maintenance()` acquires `lock_assets(session, [asset_id])` before checking `planned`/`in_progress` maintenance rows for half-open `[start, end)` overlap (`existing_start < new_end AND existing_end > new_start`).
- **X4b (Booking vs. maintenance):** Both `approve_booking()` and `schedule_maintenance()` lock the same `resource_assets` row first and check the opposite table using half-open `[start, end)` semantics.
- **Transaction discipline:** Neither service commits independently or swallows exceptions; both record `BookingEvent` (for bookings), `record_audit_log()`, and `emit_notification()` (on approval) inside the caller's transaction.

### Migration Details
- **None.** No migration was added; `b6da89723292` remains unchanged. `X3` and `X4b` require service-layer `resource_assets` row locking regardless, and that same lock serializes `X4a`.

---

## 3. Verification Results

| Suite | Result | Warnings |
| :--- | --- | --- |
| `tests/backend` (complete unit suite, incl. 2 new Group B tests) | **81 passed in 3.24s** (79 prior + 2 new) | 1 (`StarletteDeprecationWarning` from `fastapi.testclient`) |
| `tests/integration/test_postgres_group_b_services.py` | **4/4 passed in 0.57s** | 0 |
| `tests/integration` (complete suite) | **150 passed in 3.96s** (146 prior + 4 new) | 0 |
| `ruff check backend/app backend/alembic tests/backend tests/integration` | **All checks passed!** | 0 |
| Post-test cleanup on `makerspace_v2_test` | **`TABLES_CHECKED=24 TOTAL_ROWS=0`** | — |

### Genuine Two-Session Concurrency Test
- `test_concurrent_booking_approval_and_maintenance_cannot_both_succeed` ran two independent `Session(pg_engine)` threads via `ThreadPoolExecutor(max_workers=2)` competing to approve a booking and schedule overlapping maintenance on the same asset: **exactly 1 succeeded and 1 was rejected**, leaving `approved_bookings + planned_maintenance == 1`.

---

## 4. Database Identity, Cleanup & Safety Confirmation

- **Database identity:** `makerspace_v2_test` / `makerspace_v2_test_user` (`127.0.0.1:5433`).
- **Cleanup check:** `TABLES_CHECKED=24 TOTAL_ROWS=0`.
- **Protected resources untouched:** V1 PostgreSQL (`5432`), main `makerspace_v2`, migration `b6da89723292`, `.env`, Docker containers/volumes, dependencies, DB roles, and Git history.
- **Scope boundary:** Group A and Group D behavior preserved; Groups C, F2, E, and G were not implemented.

---

## 5. Remaining Limitations (Out of Scope for Group B)

- Optional PostgreSQL GiST exclusion constraint on `maintenance_records` (`X4a` defense-in-depth) remains deferred to optional Group G cleanup.
- Inspection-gated return-to-service (`X5`), damage report cross-linking (`X6`, `X13`), and partial resolution guards (`M6`) belong to **Group C**.
- Booking check-in, no-show sweep, and extension approval workflows can build directly on `BookingService` and `lock_assets()` in a subsequent feature phase.
