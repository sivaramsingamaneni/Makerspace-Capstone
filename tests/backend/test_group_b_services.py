"""Focused unit tests for Group B guards, BookingService, and MaintenanceService."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from app.models.catalog import ResourceAsset
from app.services import (
    BookingService,
    ConflictError,
    MaintenanceService,
    ValidationError,
    assert_asset_bookable,
)


def _asset(
    *,
    is_bookable: bool = True,
    usage_mode: str = "onsite_only",
    status: str = "available",
    max_minutes: int | None = 120,
) -> ResourceAsset:
    return ResourceAsset(
        id=uuid.uuid4(),
        resource_id=uuid.uuid4(),
        resource_type="asset",
        usage_mode=usage_mode,
        asset_tag="TAG-UNIT",
        is_bookable=is_bookable,
        status=status,
        max_booking_duration_minutes=max_minutes,
    )


def test_assert_asset_bookable_enforces_x3_rules() -> None:
    now = datetime.now(UTC)
    end = now + timedelta(hours=1)

    assert_asset_bookable(_asset(), start_time=now, end_time=end)

    with pytest.raises(ValidationError):
        assert_asset_bookable(_asset(), start_time=now, end_time=now)

    with pytest.raises(ConflictError):
        assert_asset_bookable(_asset(is_bookable=False), start_time=now, end_time=end)

    with pytest.raises(ConflictError):
        assert_asset_bookable(_asset(usage_mode="take_away"), start_time=now, end_time=end)

    for bad_status in ("reserved", "allocated", "maintenance", "damaged", "lost", "retired"):
        with pytest.raises(ConflictError):
            assert_asset_bookable(_asset(status=bad_status), start_time=now, end_time=end)

    with pytest.raises(ValidationError):
        assert_asset_bookable(_asset(max_minutes=30), start_time=now, end_time=end)


def test_booking_and_maintenance_input_guards() -> None:
    session = MagicMock()
    uid = uuid.uuid4()
    now = datetime.now(UTC)

    with pytest.raises(ValidationError):
        BookingService.create_booking(
            session,
            booking_number="   ",
            asset_id=uid,
            user_id=uid,
            start_time=now,
            end_time=now + timedelta(hours=1),
        )

    with pytest.raises(ValidationError):
        BookingService.create_booking(
            session,
            booking_number="BK-1",
            asset_id=uid,
            user_id=uid,
            start_time=now,
            end_time=now,
        )

    with pytest.raises(ValidationError):
        MaintenanceService.schedule_maintenance(
            session,
            resource_id=uid,
            created_by=uid,
            maintenance_type="invalid",
            description="Test",
        )

    with pytest.raises(ValidationError):
        MaintenanceService.schedule_maintenance(
            session,
            resource_id=uid,
            created_by=uid,
            maintenance_type="preventive",
            description="Test",
            status="completed",
        )

    with pytest.raises(ValidationError):
        MaintenanceService.schedule_maintenance(
            session,
            resource_id=uid,
            created_by=uid,
            maintenance_type="preventive",
            description="Test",
            scheduled_start=now,
            scheduled_end=None,
        )
