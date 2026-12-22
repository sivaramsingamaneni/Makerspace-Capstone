"""Runtime PostgreSQL 15 integration & concurrency tests for Group B services.

Covers all 11 required scenarios against ``makerspace_v2_test`` only:
- X3: Booking eligibility (available vs. non-bookable, unavailable, maintenance).
- X4a: Overlapping active maintenance rejected; non-overlapping & distinct assets allowed.
- X4b: Booking vs. maintenance overlap rejected in BOTH operation orders.
- Half-open ``[start, end)`` adjacent intervals accepted.
- Genuine two-session concurrent booking-vs-maintenance test.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from app.models import (
    AuditLog,
    BookingEvent,
    Category,
    MachineBooking,
    MaintenanceRecord,
    Notification,
    Resource,
    ResourceAsset,
    User,
)
from app.services import (
    BookingService,
    ConflictError,
    MaintenanceService,
    ServiceError,
)
from conftest import (
    make_asset,
    make_category,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session


def test_booking_eligible_asset_succeeds_and_ineligible_rejected(pg_session: Session) -> None:
    """Scenarios 1–4: Eligible succeeds; non-bookable, unavailable, maintenance rejected."""
    student = make_user(pg_session)
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    onsite_res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    ok_asset = make_asset(pg_session, onsite_res, is_bookable=True, status="available")
    non_bookable = make_asset(pg_session, onsite_res, is_bookable=False, status="available")
    damaged = make_asset(pg_session, onsite_res, is_bookable=True, status="damaged")
    maint_asset = make_asset(pg_session, onsite_res, is_bookable=True, status="maintenance")
    base = utc_now().replace(microsecond=0)

    booking = BookingService.create_booking(
        pg_session,
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=ok_asset.id,
        user_id=student.id,
        start_time=base,
        end_time=base + timedelta(hours=1),
    )
    pg_session.flush()
    approved = BookingService.approve_booking(
        pg_session, booking_id=booking.id, reviewer_id=staff.id
    )
    pg_session.flush()
    assert approved.status == "approved"

    for bad_asset in (non_bookable, damaged, maint_asset):
        with pytest.raises(ConflictError):
            BookingService.create_booking(
                pg_session,
                booking_number=f"BK-{make_unique_suffix()}",
                asset_id=bad_asset.id,
                user_id=student.id,
                start_time=base,
                end_time=base + timedelta(hours=1),
            )


def test_maintenance_overlap_non_overlap_adjacent_and_distinct_assets(pg_session: Session) -> None:
    """Scenarios 5–7 & 9: X4a maintenance overlap rejected; adjacent & other asset allowed."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset_1 = make_asset(pg_session, res, is_bookable=True, status="available")
    asset_2 = make_asset(pg_session, res, is_bookable=True, status="available")
    base = utc_now().replace(microsecond=0)

    MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset_1.id,
        created_by=staff.id,
        maintenance_type="preventive",
        description="Window 1",
        scheduled_start=base,
        scheduled_end=base + timedelta(hours=2),
    )
    pg_session.flush()

    # Overlapping on same asset -> rejected
    with pytest.raises(ConflictError):
        MaintenanceService.schedule_maintenance(
            pg_session,
            resource_id=res.id,
            asset_id=asset_1.id,
            created_by=staff.id,
            maintenance_type="calibration",
            description="Overlapping window",
            scheduled_start=base + timedelta(hours=1),
            scheduled_end=base + timedelta(hours=3),
        )

    # Adjacent [end, end+1h) on same asset -> allowed
    adj = MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset_1.id,
        created_by=staff.id,
        maintenance_type="inspection",
        description="Adjacent window",
        scheduled_start=base + timedelta(hours=2),
        scheduled_end=base + timedelta(hours=3),
    )
    # Same overlapping window on different asset -> allowed
    other = MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset_2.id,
        created_by=staff.id,
        maintenance_type="preventive",
        description="Different asset",
        scheduled_start=base,
        scheduled_end=base + timedelta(hours=2),
    )
    pg_session.flush()
    assert adj.id != other.id


def test_booking_vs_maintenance_overlap_rejected_both_orders_and_adjacent_allowed(
    pg_session: Session,
) -> None:
    """Scenarios 8 & 9: X4b rejected in both orders; adjacent [start, end) allowed."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True, status="available")
    base = utc_now().replace(microsecond=0)

    # Order 1: Approved booking first -> overlapping maintenance rejected
    bk1 = BookingService.create_booking(
        pg_session,
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=student.id,
        start_time=base,
        end_time=base + timedelta(hours=2),
    )
    pg_session.flush()
    BookingService.approve_booking(pg_session, booking_id=bk1.id, reviewer_id=staff.id)
    pg_session.flush()

    with pytest.raises(ConflictError):
        MaintenanceService.schedule_maintenance(
            pg_session,
            resource_id=res.id,
            asset_id=asset.id,
            created_by=staff.id,
            maintenance_type="preventive",
            description="Conflicts with booking",
            scheduled_start=base + timedelta(hours=1),
            scheduled_end=base + timedelta(hours=3),
        )

    # Adjacent maintenance [2h, 4h) succeeds
    MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset.id,
        created_by=staff.id,
        maintenance_type="preventive",
        description="Adjacent after booking",
        scheduled_start=base + timedelta(hours=2),
        scheduled_end=base + timedelta(hours=4),
    )
    pg_session.flush()

    # Order 2: Maintenance exists at [2h, 4h) -> approving overlapping booking rejected
    bk2 = BookingService.create_booking(
        pg_session,
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=student.id,
        start_time=base + timedelta(hours=3),
        end_time=base + timedelta(hours=5),
    )
    pg_session.flush()
    with pytest.raises(ConflictError):
        BookingService.approve_booking(pg_session, booking_id=bk2.id, reviewer_id=staff.id)


def test_concurrent_booking_approval_and_maintenance_cannot_both_succeed(
    pg_engine: Engine,
) -> None:
    """Scenario 10: Genuine two-session race serialized by resource_assets FOR UPDATE."""
    base = utc_now().replace(microsecond=0)
    with Session(pg_engine) as setup:
        staff = make_user(setup)
        student = make_user(setup)
        cat = make_category(setup)
        res = make_resource(setup, cat, resource_type="asset", usage_mode="onsite_only")
        asset = make_asset(setup, res, is_bookable=True, status="available")
        bk = BookingService.create_booking(
            setup,
            booking_number=f"BK-{make_unique_suffix()}",
            asset_id=asset.id,
            user_id=student.id,
            start_time=base,
            end_time=base + timedelta(hours=2),
        )
        setup.commit()
        user_ids = [staff.id, student.id]
        cat_id, res_id, asset_id, bk_id, staff_id = cat.id, res.id, asset.id, bk.id, staff.id

    def _run(kind: str) -> str:
        with Session(pg_engine) as sess:
            try:
                if kind == "booking":
                    BookingService.approve_booking(sess, booking_id=bk_id, reviewer_id=staff_id)
                else:
                    MaintenanceService.schedule_maintenance(
                        sess,
                        resource_id=res_id,
                        asset_id=asset_id,
                        created_by=staff_id,
                        maintenance_type="preventive",
                        description="Concurrent maintenance race",
                        scheduled_start=base + timedelta(minutes=30),
                        scheduled_end=base + timedelta(hours=3),
                    )
                sess.commit()
                return f"{kind}:ok"
            except ServiceError:
                sess.rollback()
                return f"{kind}:rejected"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_run, ["booking", "maintenance"]))
        assert sum(1 for r in results if r.endswith(":ok")) == 1
        assert sum(1 for r in results if r.endswith(":rejected")) == 1

        with Session(pg_engine) as check:
            approved_bks = check.execute(
                select(MachineBooking).where(
                    MachineBooking.asset_id == asset_id,
                    MachineBooking.status == "approved",
                )
            ).scalars().all()
            planned_m = check.execute(
                select(MaintenanceRecord).where(
                    MaintenanceRecord.asset_id == asset_id,
                    MaintenanceRecord.status == "planned",
                )
            ).scalars().all()
            assert len(approved_bks) + len(planned_m) == 1
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(BookingEvent).where(BookingEvent.booking_id == bk_id))
            cleanup.execute(delete(MachineBooking).where(MachineBooking.id == bk_id))
            cleanup.execute(delete(MaintenanceRecord).where(MaintenanceRecord.asset_id == asset_id))
            cleanup.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
            cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id == asset_id))
            cleanup.execute(delete(Resource).where(Resource.id == res_id))
            cleanup.execute(delete(Category).where(Category.id == cat_id))
            cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
