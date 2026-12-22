"""Focused unit tests for Group C DamageReportService and MaintenanceService completion."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from app.services import DamageReportService, MaintenanceService, ValidationError


def test_damage_report_service_input_guards() -> None:
    session = MagicMock()
    uid = uuid.uuid4()

    with pytest.raises(ValidationError):
        DamageReportService.create_damage_report(
            session,
            resource_id=uid,
            reported_by=uid,
            severity="catastrophic",
            description="Bad severity",
        )

    with pytest.raises(ValidationError):
        DamageReportService.create_damage_report(
            session,
            resource_id=uid,
            reported_by=uid,
            severity="high",
            description="   ",
        )

    with pytest.raises(ValidationError):
        DamageReportService.resolve_damage_report(
            session,
            damage_report_id=uid,
            resolved_by=uid,
            status="open",
            resolution_notes="Invalid terminal status",
        )

    with pytest.raises(ValidationError):
        DamageReportService.resolve_damage_report(
            session,
            damage_report_id=uid,
            resolved_by=uid,
            status="resolved",
            resolution_notes="   ",
        )


def test_complete_maintenance_input_guards() -> None:
    session = MagicMock()
    uid = uuid.uuid4()
    now = datetime.now(UTC)

    with pytest.raises(ValidationError):
        MaintenanceService.complete_maintenance(
            session,
            maintenance_id=uid,
            actual_start=now,
            actual_end=now - timedelta(minutes=1),
            completion_notes="Bad actual window",
            inspection_outcome="passed",
            inspected_by=uid,
            inspected_at=now,
        )

    with pytest.raises(ValidationError):
        MaintenanceService.complete_maintenance(
            session,
            maintenance_id=uid,
            actual_start=now - timedelta(hours=1),
            actual_end=now,
            completion_notes="   ",
            inspection_outcome="passed",
            inspected_by=uid,
            inspected_at=now,
        )

    with pytest.raises(ValidationError):
        MaintenanceService.complete_maintenance(
            session,
            maintenance_id=uid,
            actual_start=now - timedelta(hours=1),
            actual_end=now,
            completion_notes="Done",
            inspection_outcome="unknown",
            inspected_by=uid,
            inspected_at=now,
        )

    with pytest.raises(ValidationError):
        MaintenanceService.complete_maintenance(
            session,
            maintenance_id=uid,
            actual_start=now - timedelta(hours=1),
            actual_end=now,
            completion_notes="Done",
            inspection_outcome="passed",
            inspected_by=uid,
            inspected_at=now - timedelta(minutes=5),
        )
