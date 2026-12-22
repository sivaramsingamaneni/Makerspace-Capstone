"""Focused unit tests for Phase 7.4.5 Bookings, Damage & Maintenance schemas/permissions."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.core.permissions import OPERATIONS_PERMISSIONS
from app.schemas.operations import (
    CompleteMaintenancePayload,
    CreateBookingPayload,
    CreateDamageReportPayload,
    ResolveDamagePayload,
)
from pydantic import ValidationError


def test_operations_permissions_dotted_and_unique() -> None:
    assert len(OPERATIONS_PERMISSIONS) == len(set(OPERATIONS_PERMISSIONS))
    for code in OPERATIONS_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()


def test_operations_payloads_forbid_extra_fields_and_invalid_enums() -> None:
    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        CreateBookingPayload(
            asset_id=uuid.uuid4(),
            start_time=now,
            end_time=now + timedelta(hours=1),
            status="approved",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        CreateDamageReportPayload(
            resource_id=uuid.uuid4(),
            severity="extreme",  # type: ignore[arg-type]
            description="Crack",
        )

    with pytest.raises(ValidationError):
        ResolveDamagePayload(
            status="open",  # type: ignore[arg-type]
            resolution_notes="Nope",
        )

    with pytest.raises(ValidationError):
        CompleteMaintenancePayload(
            actual_start=now,
            actual_end=now + timedelta(hours=1),
            completion_notes="Done",
            inspection_outcome="unknown",  # type: ignore[arg-type]
            inspected_at=now + timedelta(hours=2),
        )
