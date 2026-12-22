"""Runtime PostgreSQL 15 booking & scheduling integrity tests on makerspace_v2_test."""

import uuid
from datetime import timedelta

import pytest
from app.models import (
    BookingEvent,
    BookingExtension,
    MachineBooking,
    ResourceAsset,
    User,
)
from conftest import (
    assert_pg_integrity_error,
    make_asset,
    make_category,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _make_bookable_asset(session: Session) -> ResourceAsset:
    cat = make_category(session)
    res = make_resource(session, cat, resource_type="asset", usage_mode="onsite_only")
    return make_asset(
        session,
        res,
        is_bookable=True,
        max_booking_duration_minutes=180,
    )


def _make_booking(
    session: Session,
    asset: ResourceAsset,
    user: User,
    *,
    start_time,
    end_time,
    status: str = "pending",
    reviewed_by: User | None = None,
    checked_in_by: User | None = None,
    checked_in_at=None,
) -> MachineBooking:
    booking = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=user.id,
        start_time=start_time,
        end_time=end_time,
        status=status,
        reviewed_by=reviewed_by.id if reviewed_by else None,
        checked_in_by=checked_in_by.id if checked_in_by else None,
        checked_in_at=checked_in_at,
    )
    session.add(booking)
    session.flush()
    return booking


@pytest.mark.parametrize(
    ("first_status", "second_status"),
    [
        ("approved", "approved"),
        ("approved", "checked_in"),
        ("checked_in", "checked_in"),
    ],
)
def test_overlapping_active_bookings_same_asset_rejected(
    pg_session: Session,
    first_status: str,
    second_status: str,
) -> None:
    """Exclusion constraint blocks overlapping approved/checked_in slots on the same asset."""
    asset = _make_bookable_asset(pg_session)
    user1 = make_user(pg_session)
    user2 = make_user(pg_session)
    staff = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    _make_booking(
        pg_session,
        asset,
        user1,
        start_time=base,
        end_time=base + timedelta(hours=2),
        status=first_status,
        reviewed_by=staff,
        checked_in_by=staff if first_status == "checked_in" else None,
        checked_in_at=base if first_status == "checked_in" else None,
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_booking(
            pg_session,
            asset,
            user2,
            start_time=base + timedelta(hours=1),
            end_time=base + timedelta(hours=3),
            status=second_status,
            reviewed_by=staff,
            checked_in_by=staff if second_status == "checked_in" else None,
            checked_in_at=base + timedelta(hours=1) if second_status == "checked_in" else None,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23P01",
        constraint_name="excl_no_overlapping_active_bookings",
    )


def test_adjacent_active_bookings_accepted(pg_session: Session) -> None:
    """Half-open tstzrange '[)' allows back-to-back active bookings on the same asset."""
    asset = _make_bookable_asset(pg_session)
    user1 = make_user(pg_session)
    user2 = make_user(pg_session)
    staff = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    _make_booking(
        pg_session,
        asset,
        user1,
        start_time=base,
        end_time=base + timedelta(hours=1),
        status="approved",
        reviewed_by=staff,
    )
    second = _make_booking(
        pg_session,
        asset,
        user2,
        start_time=base + timedelta(hours=1),
        end_time=base + timedelta(hours=2),
        status="approved",
        reviewed_by=staff,
    )
    assert second.id is not None


@pytest.mark.parametrize("non_blocking_status", ["pending", "cancelled", "rejected", "no_show", "completed"])
def test_non_active_bookings_do_not_block_active_slot(
    pg_session: Session,
    non_blocking_status: str,
) -> None:
    """Pending, cancelled, rejected, no_show, and completed bookings do not occupy slots."""
    asset = _make_bookable_asset(pg_session)
    user1 = make_user(pg_session)
    user2 = make_user(pg_session)
    staff = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    _make_booking(
        pg_session,
        asset,
        user1,
        start_time=base,
        end_time=base + timedelta(hours=2),
        status=non_blocking_status,
        reviewed_by=staff if non_blocking_status != "pending" else None,
    )
    active = _make_booking(
        pg_session,
        asset,
        user2,
        start_time=base,
        end_time=base + timedelta(hours=2),
        status="approved",
        reviewed_by=staff,
    )
    assert active.id is not None


def test_overlapping_active_bookings_different_assets_accepted(pg_session: Session) -> None:
    """Two distinct assets may hold overlapping approved bookings simultaneously."""
    asset1 = _make_bookable_asset(pg_session)
    asset2 = _make_bookable_asset(pg_session)
    user = make_user(pg_session)
    staff = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    b1 = _make_booking(
        pg_session,
        asset1,
        user,
        start_time=base,
        end_time=base + timedelta(hours=2),
        status="approved",
        reviewed_by=staff,
    )
    b2 = _make_booking(
        pg_session,
        asset2,
        user,
        start_time=base,
        end_time=base + timedelta(hours=2),
        status="approved",
        reviewed_by=staff,
    )
    assert b1.id != b2.id


def test_booking_extension_creating_overlap_rejected(pg_session: Session) -> None:
    """Updating booking.end_time for an extension that overlaps another active slot fails."""
    asset = _make_bookable_asset(pg_session)
    user1 = make_user(pg_session)
    user2 = make_user(pg_session)
    staff = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    first = _make_booking(
        pg_session,
        asset,
        user1,
        start_time=base,
        end_time=base + timedelta(hours=1),
        status="approved",
        reviewed_by=staff,
    )
    _make_booking(
        pg_session,
        asset,
        user2,
        start_time=base + timedelta(hours=1),
        end_time=base + timedelta(hours=2),
        status="approved",
        reviewed_by=staff,
    )
    ext = BookingExtension(
        booking_id=first.id,
        requested_by=user1.id,
        current_end_time=first.end_time,
        requested_end_time=base + timedelta(hours=2),
        status="pending",
    )
    pg_session.add(ext)
    pg_session.flush()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        first.end_time = ext.requested_end_time
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23P01",
        constraint_name="excl_no_overlapping_active_bookings",
    )


def test_booking_duplicate_pending_and_extension_constraints(pg_session: Session) -> None:
    """Duplicate pending slots, non-owner extensions, and self-approval are rejected."""
    asset = _make_bookable_asset(pg_session)
    owner = make_user(pg_session)
    other = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    booking = _make_booking(
        pg_session,
        asset,
        owner,
        start_time=base,
        end_time=base + timedelta(hours=1),
        status="pending",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_booking(
            pg_session,
            asset,
            owner,
            start_time=base,
            end_time=base + timedelta(hours=1),
            status="pending",
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_pending_user_asset_slot",
    )

    # Non-owner extension rejected by composite FK
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            BookingExtension(
                booking_id=booking.id,
                requested_by=other.id,
                current_end_time=booking.end_time,
                requested_end_time=booking.end_time + timedelta(hours=1),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_booking_extensions_booking_requester",
    )

    # Self-approval on extension rejected
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            BookingExtension(
                booking_id=booking.id,
                requested_by=owner.id,
                current_end_time=booking.end_time,
                requested_end_time=booking.end_time + timedelta(hours=1),
                reviewed_by=owner.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_booking_extensions_no_self_approval",
    )

    # At most one pending extension per booking
    pg_session.add(
        BookingExtension(
            booking_id=booking.id,
            requested_by=owner.id,
            current_end_time=booking.end_time,
            requested_end_time=booking.end_time + timedelta(hours=1),
            status="pending",
        )
    )
    pg_session.flush()
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            BookingExtension(
                booking_id=booking.id,
                requested_by=owner.id,
                current_end_time=booking.end_time,
                requested_end_time=booking.end_time + timedelta(hours=2),
                status="pending",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_pending_booking_extension",
    )


def test_booking_checks_fks_and_event_history_retention(pg_session: Session) -> None:
    """Verify time range, self-approval, check-in fields, invalid FKs, and RESTRICT delete."""
    asset = _make_bookable_asset(pg_session)
    owner = make_user(pg_session)
    base = utc_now().replace(microsecond=0)

    # Invalid time range (end <= start)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_booking(pg_session, asset, owner, start_time=base, end_time=base)
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_machine_bookings_valid_time_range",
    )

    # Self-approval on booking
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_booking(
            pg_session,
            asset,
            owner,
            start_time=base,
            end_time=base + timedelta(hours=1),
            status="approved",
            reviewed_by=owner,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_machine_bookings_no_self_approval",
    )

    # checked_in requires both checked_in_at and checked_in_by
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_booking(
            pg_session,
            asset,
            owner,
            start_time=base,
            end_time=base + timedelta(hours=1),
            status="checked_in",
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_machine_bookings_checked_in_requires_actor_and_timestamp",
    )

    # Invalid asset FK
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            MachineBooking(
                booking_number=f"BK-{make_unique_suffix()}",
                asset_id=uuid.uuid4(),
                user_id=owner.id,
                start_time=base,
                end_time=base + timedelta(hours=1),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_machine_bookings_asset_id_resource_assets",
    )

    # Event history blocks hard-deleting booking
    booking = _make_booking(
        pg_session,
        asset,
        owner,
        start_time=base,
        end_time=base + timedelta(hours=1),
        status="no_show",
    )
    pg_session.add(
        BookingEvent(
            booking_id=booking.id,
            actor_id=None,
            event_type="no_show",
            from_status="approved",
            to_status="no_show",
        )
    )
    pg_session.flush()
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(MachineBooking).where(MachineBooking.id == booking.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_booking_events_booking_id_machine_bookings",
    )
