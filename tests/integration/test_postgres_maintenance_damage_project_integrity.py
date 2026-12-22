"""Runtime PostgreSQL 15 integrity tests for damage reports, maintenance, and projects.

Uses ONLY the isolated ``makerspace_v2_test`` database with SAVEPOINT rollback
isolation. Characterization tests (``m1``, ``m2``, ``m4``, ``m7``, ``m9``, ``m11``)
explicitly document limitations that PostgreSQL cannot enforce and that belong
to the transactional service layer.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    DamageReport,
    MachineBooking,
    MaintenanceRecord,
    Project,
    ProjectMember,
    ProjectResource,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    ResourceReturn,
)
from conftest import (
    assert_pg_integrity_error,
    make_asset,
    make_category,
    make_project,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _make_allocation(
    session: Session,
    *,
    resource: Resource,
    staff_id: uuid.UUID,
    recipient_id: uuid.UUID,
    asset: ResourceAsset | None = None,
    allocated_qty: Decimal = Decimal(1),
    project_id: uuid.UUID | None = None,
    notes: str = "Integration test direct allocation",
) -> ResourceAllocation:
    alloc = ResourceAllocation(
        allocation_source="direct_staff",
        resource_id=resource.id,
        resource_type=resource.resource_type,
        usage_mode=resource.usage_mode,
        asset_id=asset.id if asset else None,
        project_id=project_id,
        allocated_by=staff_id,
        allocated_to=recipient_id,
        allocated_qty=allocated_qty,
        notes=notes,
    )
    session.add(alloc)
    session.flush()
    return alloc


def _make_return(
    session: Session,
    *,
    allocation: ResourceAllocation,
    received_by: uuid.UUID,
    returned_qty: Decimal = Decimal(1),
    return_condition: str = "damaged",
) -> ResourceReturn:
    ret = ResourceReturn(
        allocation_id=allocation.id,
        resource_id=allocation.resource_id,
        resource_type=allocation.resource_type,
        asset_id=allocation.asset_id,
        received_by=received_by,
        returned_qty=returned_qty,
        return_condition=return_condition,
    )
    session.add(ret)
    session.flush()
    return ret


def _make_damage_report(
    session: Session,
    *,
    resource: Resource,
    reported_by: uuid.UUID,
    asset: ResourceAsset | None = None,
    allocation_id: uuid.UUID | None = None,
    return_id: uuid.UUID | None = None,
    quantity_affected: Decimal = Decimal(1),
    severity: str = "medium",
    status: str = "open",
    description: str = "Reported damage during integration test",
    resolved_by: uuid.UUID | None = None,
    resolved_at=None,
    resolution_notes: str | None = None,
    reported_at=None,
) -> DamageReport:
    kwargs: dict[str, object] = {}
    if reported_at is not None:
        kwargs["reported_at"] = reported_at
    report = DamageReport(
        resource_id=resource.id,
        resource_type=resource.resource_type,
        asset_id=asset.id if asset else None,
        allocation_id=allocation_id,
        return_id=return_id,
        reported_by=reported_by,
        resolved_by=resolved_by,
        quantity_affected=quantity_affected,
        severity=severity,
        status=status,
        description=description,
        resolved_at=resolved_at,
        resolution_notes=resolution_notes,
        **kwargs,
    )
    session.add(report)
    session.flush()
    return report


def _make_maintenance(
    session: Session,
    *,
    resource: Resource,
    created_by: uuid.UUID,
    asset: ResourceAsset | None = None,
    damage_report_id: uuid.UUID | None = None,
    maintenance_type: str = "corrective",
    status: str = "planned",
    quantity_affected: Decimal = Decimal(1),
    description: str = "Scheduled maintenance during integration test",
    scheduled_start=None,
    scheduled_end=None,
    actual_start=None,
    actual_end=None,
    completion_notes: str | None = None,
    inspection_outcome: str | None = None,
    inspected_by: uuid.UUID | None = None,
    inspected_at=None,
) -> MaintenanceRecord:
    record = MaintenanceRecord(
        resource_id=resource.id,
        resource_type=resource.resource_type,
        asset_id=asset.id if asset else None,
        damage_report_id=damage_report_id,
        created_by=created_by,
        maintenance_type=maintenance_type,
        status=status,
        quantity_affected=quantity_affected,
        description=description,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
        actual_start=actual_start,
        actual_end=actual_end,
        completion_notes=completion_notes,
        inspection_outcome=inspection_outcome,
        inspected_by=inspected_by,
        inspected_at=inspected_at,
    )
    session.add(record)
    session.flush()
    return record


# ==============================================================================
# Group 1 — Damage Reports (Audit Cases 1–7)
# ==============================================================================


def test_01_valid_damage_reports_for_asset_tool_and_consumable(pg_session: Session) -> None:
    """Case 1: Valid damage reports for serialized asset, reusable tool, and consumable."""
    reporter = make_user(pg_session)
    cat = make_category(pg_session)

    asset_res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    asset = make_asset(pg_session, asset_res)
    tool_res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))
    cons_res = make_resource(
        pg_session,
        cat,
        resource_type="consumable",
        usage_mode="take_away",
        on_hand_qty=Decimal("10.500"),
    )

    r1 = _make_damage_report(pg_session, resource=asset_res, reported_by=reporter.id, asset=asset)
    r2 = _make_damage_report(
        pg_session,
        resource=tool_res,
        reported_by=reporter.id,
        quantity_affected=Decimal(2),
        severity="high",
    )
    r3 = _make_damage_report(
        pg_session,
        resource=cons_res,
        reported_by=reporter.id,
        quantity_affected=Decimal("1.250"),
        severity="low",
    )
    assert r1.id and r2.id and r3.id


def test_02_damage_report_rejects_invalid_severity_status_description_and_qty(
    pg_session: Session,
) -> None:
    """Case 2: Reject invalid severity, status, blank description, and non-positive qty."""
    reporter = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(pg_session, resource=res, reported_by=reporter.id, severity="extreme")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_valid_severity"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(pg_session, resource=res, reported_by=reporter.id, status="closed")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_valid_status"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(pg_session, resource=res, reported_by=reporter.id, description="   ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_description_non_empty"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session,
            resource=res,
            reported_by=reporter.id,
            quantity_affected=Decimal(0),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_quantity_affected_positive"
    )


def test_03_damage_report_resource_type_and_quantity_rules(pg_session: Session) -> None:
    """Case 3: Consumable forbids asset_id; serialized asset qty must be 1; non-cons integer."""
    reporter = make_user(pg_session)
    cat = make_category(pg_session)
    asset_res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(3))
    asset = make_asset(pg_session, asset_res)
    cons_res = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            DamageReport(
                resource_id=cons_res.id,
                resource_type="consumable",
                asset_id=asset.id,
                reported_by=reporter.id,
                quantity_affected=Decimal(1),
                severity="low",
                description="Consumable with asset",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_damage_reports_consumable_no_serialized_asset",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session,
            resource=asset_res,
            reported_by=reporter.id,
            asset=asset,
            quantity_affected=Decimal(2),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_serialized_asset_qty_one"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session,
            resource=asset_res,
            reported_by=reporter.id,
            quantity_affected=Decimal("1.500"),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_non_consumable_integer_qty"
    )


def test_04_damage_report_resolution_details_and_timestamp_ordering(pg_session: Session) -> None:
    """Case 4: resolved/written_off require details and resolved_at >= reported_at."""
    reporter = make_user(pg_session)
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    now = utc_now()

    for terminal_status in ("resolved", "written_off"):
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            _make_damage_report(
                pg_session,
                resource=res,
                reported_by=reporter.id,
                status=terminal_status,
                resolved_by=staff.id,
                resolved_at=now,
                resolution_notes="   ",
            )
        assert_pg_integrity_error(
            exc_info, sqlstate="23514", constraint_name="ck_damage_reports_resolved_requires_details"
        )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session,
            resource=res,
            reported_by=reporter.id,
            status="resolved",
            reported_at=now,
            resolved_by=staff.id,
            resolved_at=now - timedelta(minutes=5),
            resolution_notes="Backdated resolution",
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_damage_reports_resolved_after_reported"
    )

    valid = _make_damage_report(
        pg_session,
        resource=res,
        reported_by=reporter.id,
        status="resolved",
        reported_at=now - timedelta(hours=1),
        resolved_by=staff.id,
        resolved_at=now,
        resolution_notes="Repaired and verified.",
    )
    assert valid.status == "resolved"


def test_05_damage_report_rejects_cross_resource_asset_allocation_and_return(
    pg_session: Session,
) -> None:
    """Case 5: Composite FKs reject cross-resource asset_id, allocation_id, and return_id."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="asset")
    res_b = make_resource(pg_session, cat, resource_type="asset")
    asset_a = make_asset(pg_session, res_a)
    alloc_a = _make_allocation(
        pg_session,
        resource=res_a,
        staff_id=staff.id,
        recipient_id=student.id,
        asset=asset_a,
    )
    ret_a = _make_return(pg_session, allocation=alloc_a, received_by=staff.id)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session, resource=res_b, reported_by=student.id, asset=asset_a
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_damage_reports_asset_resource"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session, resource=res_b, reported_by=student.id, allocation_id=alloc_a.id
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_damage_reports_allocation_res_type"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_damage_report(
            pg_session, resource=res_b, reported_by=student.id, return_id=ret_a.id
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_damage_reports_return_res_type"
    )


def test_06_damage_report_delete_restricted_when_referenced_by_maintenance(
    pg_session: Session,
) -> None:
    """Case 6: Deleting a DamageReport referenced by MaintenanceRecord is blocked."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    asset = make_asset(pg_session, res)
    report = _make_damage_report(pg_session, resource=res, reported_by=staff.id, asset=asset)
    now = utc_now()
    _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        damage_report_id=report.id,
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=2),
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(DamageReport).where(DamageReport.id == report.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_maintenance_records_damage_report_res_type",
    )


def test_07_m1_characterization_damage_report_mismatched_return_allocation_allowed(
    pg_session: Session,
) -> None:
    """Case 7 (M1 DB limitation characterization): return from different allocation accepted.

    PostgreSQL composite FKs verify that ``allocation_id`` and ``return_id`` each match
    ``(resource_id, resource_type)``, NOT that ``return.allocation_id == report.allocation_id``.
    The damage report service layer must enforce this linkage.
    """
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(4))

    alloc_1 = _make_allocation(
        pg_session, resource=res, staff_id=staff.id, recipient_id=student.id
    )
    alloc_2 = _make_allocation(
        pg_session, resource=res, staff_id=staff.id, recipient_id=student.id
    )
    ret_from_alloc_2 = _make_return(pg_session, allocation=alloc_2, received_by=staff.id)

    report = _make_damage_report(
        pg_session,
        resource=res,
        reported_by=student.id,
        allocation_id=alloc_1.id,
        return_id=ret_from_alloc_2.id,
    )
    assert report.allocation_id == alloc_1.id
    assert report.return_id == ret_from_alloc_2.id


# ==============================================================================
# Group 2 — Maintenance Records (Audit Cases 8–16)
# ==============================================================================


def test_08_valid_planned_in_progress_and_completed_maintenance_records(
    pg_session: Session,
) -> None:
    """Case 8: Valid planned, in_progress, and completed maintenance records."""
    staff = make_user(pg_session)
    inspector = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True)
    now = utc_now()

    planned = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        status="planned",
        scheduled_start=now + timedelta(days=1),
        scheduled_end=now + timedelta(days=1, hours=2),
    )
    in_prog = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        status="in_progress",
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=2),
        actual_start=now,
    )
    completed = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        status="completed",
        maintenance_type="calibration",
        actual_start=now - timedelta(hours=3),
        actual_end=now - timedelta(hours=1),
        completion_notes="Calibrated within tolerance.",
        inspection_outcome="passed",
        inspected_by=inspector.id,
        inspected_at=now,
    )
    assert planned.id and in_prog.id and completed.id


def test_09_maintenance_rejects_invalid_type_status_outcome_description_and_qty(
    pg_session: Session,
) -> None:
    """Case 9: Reject invalid type, status, outcome, description, qty, and consumable asset."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    asset_res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    asset = make_asset(pg_session, asset_res)
    cons_res = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(5))
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session, resource=asset_res, created_by=staff.id, maintenance_type="emergency"
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_maintenance_records_valid_maintenance_type"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(pg_session, resource=asset_res, created_by=staff.id, status="paused")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_maintenance_records_valid_status"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=asset_res,
            created_by=staff.id,
            inspection_outcome="unknown",
            inspected_by=staff.id,
            inspected_at=now,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_valid_inspection_outcome",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(pg_session, resource=asset_res, created_by=staff.id, description="  ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_maintenance_records_description_non_empty"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session, resource=asset_res, created_by=staff.id, quantity_affected=Decimal(0)
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_quantity_affected_positive",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=asset_res,
            created_by=staff.id,
            asset=asset,
            scheduled_start=now,
            scheduled_end=now + timedelta(hours=1),
            quantity_affected=Decimal(2),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_serialized_asset_qty_one",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=asset_res,
            created_by=staff.id,
            quantity_affected=Decimal("1.500"),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_non_consumable_integer_qty",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            MaintenanceRecord(
                resource_id=cons_res.id,
                resource_type="consumable",
                asset_id=asset.id,
                created_by=staff.id,
                maintenance_type="inspection",
                status="planned",
                quantity_affected=Decimal(1),
                description="Consumable with serialized asset",
                scheduled_start=now,
                scheduled_end=now + timedelta(hours=1),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_consumable_no_serialized_asset",
    )


def test_10_maintenance_rejects_invalid_scheduled_actual_and_inspection_windows(
    pg_session: Session,
) -> None:
    """Case 10: Reject scheduled_end <= start, actual_end < start, inspected_at < actual_end."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            scheduled_start=now,
            scheduled_end=now,
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_maintenance_records_valid_scheduled_window"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            status="cancelled",
            actual_start=now,
            actual_end=now - timedelta(minutes=1),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_maintenance_records_valid_actual_window"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            status="completed",
            actual_start=now - timedelta(hours=2),
            actual_end=now,
            completion_notes="Done",
            inspection_outcome="passed",
            inspected_by=staff.id,
            inspected_at=now - timedelta(minutes=5),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_inspection_after_actual_end",
    )


def test_11_active_asset_maintenance_requires_schedule_window(pg_session: Session) -> None:
    """Case 11: planned/in_progress asset maintenance requires scheduled_start & scheduled_end.

    Note (M12): PostgreSQL 15 truncates the 65-char identifier
    ``ck_maintenance_records_active_asset_maintenance_requires_schedule`` to
    ``ck_maintenance_records_active_asset_maintenance_require_bf90``.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    asset = make_asset(pg_session, res)
    now = utc_now()

    for active_status in ("planned", "in_progress"):
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            _make_maintenance(
                pg_session,
                resource=res,
                created_by=staff.id,
                asset=asset,
                status=active_status,
                scheduled_start=now,
                scheduled_end=None,
            )
        assert_pg_integrity_error(
            exc_info,
            sqlstate="23514",
            constraint_name="ck_maintenance_records_active_asset_maintenance_require_bf90",
        )


def test_12_completed_maintenance_and_inspection_triple_consistency(pg_session: Session) -> None:
    """Case 12: completed requires all completion/inspection fields; triple must be all-or-none."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            status="completed",
            actual_start=now - timedelta(hours=1),
            actual_end=now,
            completion_notes="   ",
            inspection_outcome="passed",
            inspected_by=staff.id,
            inspected_at=now,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_completed_requires_details",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            status="cancelled",
            inspection_outcome="passed",
            inspected_by=None,
            inspected_at=None,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_maintenance_records_inspection_details_consistent",
    )


def test_13_maintenance_rejects_cross_resource_asset_and_damage_report(
    pg_session: Session,
) -> None:
    """Case 13: Composite FKs reject cross-resource asset_id and damage_report_id."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="asset")
    res_b = make_resource(pg_session, cat, resource_type="asset")
    asset_a = make_asset(pg_session, res_a)
    report_a = _make_damage_report(pg_session, resource=res_a, reported_by=staff.id, asset=asset_a)
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res_b,
            created_by=staff.id,
            asset=asset_a,
            scheduled_start=now,
            scheduled_end=now + timedelta(hours=1),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_maintenance_records_asset_resource"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_maintenance(
            pg_session,
            resource=res_b,
            created_by=staff.id,
            damage_report_id=report_a.id,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_maintenance_records_damage_report_res_type",
    )


def test_14_m2_characterization_overlapping_active_maintenance_allowed(
    pg_session: Session,
) -> None:
    """Case 14 (M2 DB limitation characterization): overlapping maintenance windows allowed.

    Unlike ``machine_bookings``, ``maintenance_records`` has no GiST ExcludeConstraint.
    The maintenance service must lock ``resource_assets`` (FOR UPDATE) to prevent overlaps.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True)
    now = utc_now()

    m1 = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        status="planned",
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=3),
    )
    m2 = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset,
        status="in_progress",
        scheduled_start=now + timedelta(hours=1),
        scheduled_end=now + timedelta(hours=4),
    )
    assert m1.id != m2.id


def test_15_m4_characterization_completed_with_failed_or_conditional_hold_allowed(
    pg_session: Session,
) -> None:
    """Case 15 (M4 DB limitation characterization): failed/conditional_hold completion allowed.

    Service logic must check ``inspection_outcome == 'passed'`` before restoring an asset
    to ``available`` and decrementing ``resources.unavailable_qty``.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    now = utc_now()

    for outcome in ("failed", "conditional_hold"):
        record = _make_maintenance(
            pg_session,
            resource=res,
            created_by=staff.id,
            status="completed",
            actual_start=now - timedelta(hours=2),
            actual_end=now - timedelta(hours=1),
            completion_notes="Maintenance finished; inspection did not pass.",
            inspection_outcome=outcome,
            inspected_by=staff.id,
            inspected_at=now,
        )
        assert record.inspection_outcome == outcome


def test_16_m7_characterization_maintenance_damage_report_asset_mismatch_allowed(
    pg_session: Session,
) -> None:
    """Case 16 (M7 DB limitation characterization): maintenance asset B can link report on asset A.

    Composite FK ``fk_maintenance_records_damage_report_res_type`` guarantees matching
    ``(resource_id, resource_type)``, NOT matching ``asset_id``.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    asset_a = make_asset(pg_session, res)
    asset_b = make_asset(pg_session, res)
    report_a = _make_damage_report(pg_session, resource=res, reported_by=staff.id, asset=asset_a)
    now = utc_now()

    maint_b = _make_maintenance(
        pg_session,
        resource=res,
        created_by=staff.id,
        asset=asset_b,
        damage_report_id=report_a.id,
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=1),
    )
    assert maint_b.asset_id == asset_b.id
    assert report_a.asset_id == asset_a.id


# ==============================================================================
# Group 3 — Projects, Membership & Planned Resources (Audit Cases 17–20)
# ==============================================================================


def test_17_project_rejects_invalid_status_date_range_missing_timestamps_and_dup_code(
    pg_session: Session,
) -> None:
    """Case 17: Project status, date range, terminal timestamps, and unique code checks."""
    lead = make_user(pg_session)
    today = utc_now().date()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, status="archived")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_projects_valid_status"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            Project(
                code=f"PRJ-{make_unique_suffix()}",
                title="Invalid date range",
                lead_id=lead.id,
                created_by=lead.id,
                start_date=today,
                target_end_date=today - timedelta(days=1),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_projects_valid_date_range"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, status="completed", completed_at=None)
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_projects_completed_requires_timestamp"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, status="cancelled", cancelled_at=None)
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_projects_cancelled_requires_timestamp"
    )

    dup_code = f"DUP-PRJ-{make_unique_suffix()}"
    make_project(pg_session, lead, code=dup_code)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, code=dup_code)
    assert_pg_integrity_error(exc_info, sqlstate="23505", constraint_name="uq_projects_code")


def test_18_project_member_rejects_invalid_role_active_state_and_left_before_joined(
    pg_session: Session,
) -> None:
    """Case 18: ProjectMember role, active/left_at consistency, and left_at >= joined_at."""
    lead = make_user(pg_session)
    member = make_user(pg_session)
    project = make_project(pg_session, lead)
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=member.id,
                role="owner",
                assigned_by=lead.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_project_members_valid_role"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=member.id,
                role="member",
                is_active=True,
                assigned_by=lead.id,
                left_at=now,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_project_members_active_state_consistency",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=member.id,
                role="member",
                is_active=False,
                assigned_by=lead.id,
                left_at=None,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_project_members_active_state_consistency",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=member.id,
                role="member",
                is_active=False,
                assigned_by=lead.id,
                joined_at=now,
                left_at=now - timedelta(minutes=10),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_project_members_left_after_joined"
    )


def test_19_project_resource_valid_and_invalid_constraints(pg_session: Session) -> None:
    """Case 19: ProjectResource valid integer/fractional qty, duplicate, and type mismatch."""
    lead = make_user(pg_session)
    project = make_project(pg_session, lead)
    cat = make_category(pg_session)
    tool_res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))
    cons_res = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))

    pr_tool = ProjectResource(
        project_id=project.id,
        resource_id=tool_res.id,
        resource_type="reusable_tool",
        planned_qty=Decimal(2),
        added_by=lead.id,
    )
    pr_cons = ProjectResource(
        project_id=project.id,
        resource_id=cons_res.id,
        resource_type="consumable",
        planned_qty=Decimal("2.750"),
        added_by=lead.id,
    )
    pg_session.add_all([pr_tool, pr_cons])
    pg_session.flush()

    # Duplicate (project_id, resource_id)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectResource(
                project_id=project.id,
                resource_id=tool_res.id,
                resource_type="reusable_tool",
                planned_qty=Decimal(1),
                added_by=lead.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23505", constraint_name="uq_project_resources_project_resource"
    )

    # Non-positive planned_qty
    other_tool = make_resource(pg_session, cat, resource_type="reusable_tool")
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectResource(
                project_id=project.id,
                resource_id=other_tool.id,
                resource_type="reusable_tool",
                planned_qty=Decimal(0),
                added_by=lead.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_project_resources_planned_qty_positive"
    )

    # Fractional non-consumable planned_qty
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectResource(
                project_id=project.id,
                resource_id=other_tool.id,
                resource_type="reusable_tool",
                planned_qty=Decimal("1.500"),
                added_by=lead.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_project_resources_non_consumable_integer_qty",
    )

    # Mismatched resource_type (enforced via composite FK — M13)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectResource(
                project_id=project.id,
                resource_id=other_tool.id,
                resource_type="consumable",
                planned_qty=Decimal(1),
                added_by=lead.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_project_resources_resource_type"
    )


def test_20_m9_characterization_active_project_with_completed_at_allowed(
    pg_session: Session,
) -> None:
    """Case 20 (M9 DB limitation characterization): active project accepts completed_at.

    CHECK constraints require ``completed_at`` when ``status = 'completed'`` and forbid both
    terminal timestamps simultaneously, but do not forbid ``completed_at`` on ``active``.
    """
    lead = make_user(pg_session)
    project = make_project(pg_session, lead, status="active", completed_at=utc_now())
    assert project.status == "active"
    assert project.completed_at is not None


# ==============================================================================
# Group 4 — Cross-Module Relationships & Delete Restrictions (Audit Cases 21–24)
# ==============================================================================


def test_21_valid_and_invalid_project_id_links_across_requests_allocations_bookings(
    pg_session: Session,
) -> None:
    """Case 21: Valid project_id links accepted; non-existent project_id rejected."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    project = make_project(pg_session, student, status="active")
    cat = make_category(pg_session)
    ta_res = make_resource(pg_session, cat, resource_type="reusable_tool", usage_mode="take_away")
    onsite_res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, onsite_res, is_bookable=True)
    now = utc_now()

    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=student.id,
        project_id=project.id,
    )
    pg_session.add(req)
    pg_session.flush()

    alloc = _make_allocation(
        pg_session,
        resource=ta_res,
        staff_id=staff.id,
        recipient_id=student.id,
        project_id=project.id,
    )
    booking = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=student.id,
        project_id=project.id,
        start_time=now,
        end_time=now + timedelta(hours=1),
    )
    pg_session.add(booking)
    pg_session.flush()
    assert req.project_id == alloc.project_id == booking.project_id == project.id

    missing_project_id = uuid.uuid4()
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceRequest(
                request_number=f"REQ-{make_unique_suffix()}",
                requester_id=student.id,
                project_id=missing_project_id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_resource_requests_project_id_projects"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            resource=ta_res,
            staff_id=staff.id,
            recipient_id=student.id,
            project_id=missing_project_id,
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_resource_allocations_project_id_projects"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            MachineBooking(
                booking_number=f"BK-{make_unique_suffix()}",
                asset_id=asset.id,
                user_id=student.id,
                project_id=missing_project_id,
                start_time=now + timedelta(hours=2),
                end_time=now + timedelta(hours=3),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_machine_bookings_project_id_projects"
    )


def test_22_delete_project_restricted_by_members_resources_and_workflows(
    pg_session: Session,
) -> None:
    """Case 22: Deleting a Project is restricted by every referencing table."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    ta_res = make_resource(pg_session, cat, resource_type="reusable_tool", usage_mode="take_away")
    onsite_res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, onsite_res, is_bookable=True)
    now = utc_now()

    def _assert_project_delete_blocked(proj: Project, expected_fk: str) -> None:
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            pg_session.execute(delete(Project).where(Project.id == proj.id))
            pg_session.flush()
        assert_pg_integrity_error(exc_info, sqlstate="23503", constraint_name=expected_fk)

    p_mem = make_project(pg_session, student)
    pg_session.add(
        ProjectMember(project_id=p_mem.id, user_id=student.id, role="lead", assigned_by=staff.id)
    )
    pg_session.flush()
    _assert_project_delete_blocked(p_mem, "fk_project_members_project_id_projects")

    p_res = make_project(pg_session, student)
    pg_session.add(
        ProjectResource(
            project_id=p_res.id,
            resource_id=ta_res.id,
            resource_type="reusable_tool",
            planned_qty=Decimal(1),
            added_by=student.id,
        )
    )
    pg_session.flush()
    _assert_project_delete_blocked(p_res, "fk_project_resources_project_id_projects")

    p_req = make_project(pg_session, student)
    pg_session.add(
        ResourceRequest(
            request_number=f"REQ-{make_unique_suffix()}",
            requester_id=student.id,
            project_id=p_req.id,
        )
    )
    pg_session.flush()
    _assert_project_delete_blocked(p_req, "fk_resource_requests_project_id_projects")

    p_alloc = make_project(pg_session, student)
    _make_allocation(
        pg_session,
        resource=ta_res,
        staff_id=staff.id,
        recipient_id=student.id,
        project_id=p_alloc.id,
    )
    _assert_project_delete_blocked(p_alloc, "fk_resource_allocations_project_id_projects")

    p_bk = make_project(pg_session, student)
    pg_session.add(
        MachineBooking(
            booking_number=f"BK-{make_unique_suffix()}",
            asset_id=asset.id,
            user_id=student.id,
            project_id=p_bk.id,
            start_time=now,
            end_time=now + timedelta(hours=1),
        )
    )
    pg_session.flush()
    _assert_project_delete_blocked(p_bk, "fk_machine_bookings_project_id_projects")


def test_23_delete_resource_and_asset_restricted_by_damage_maintenance_and_project(
    pg_session: Session,
) -> None:
    """Case 23: Deleting referenced Resource or ResourceAsset is restricted."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    now = utc_now()

    # DamageReport blocks ResourceAsset & Resource delete
    res_dmg = make_resource(pg_session, cat, resource_type="asset")
    asset_dmg = make_asset(pg_session, res_dmg)
    _make_damage_report(pg_session, resource=res_dmg, reported_by=staff.id, asset=asset_dmg)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(ResourceAsset).where(ResourceAsset.id == asset_dmg.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_damage_reports_asset_resource"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(Resource).where(Resource.id == res_dmg.id))
        pg_session.flush()
    assert_pg_integrity_error(exc_info, sqlstate="23503")

    # MaintenanceRecord blocks ResourceAsset & Resource delete
    res_mnt = make_resource(pg_session, cat, resource_type="asset")
    asset_mnt = make_asset(pg_session, res_mnt)
    _make_maintenance(
        pg_session,
        resource=res_mnt,
        created_by=staff.id,
        asset=asset_mnt,
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=1),
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(ResourceAsset).where(ResourceAsset.id == asset_mnt.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_maintenance_records_asset_resource"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(Resource).where(Resource.id == res_mnt.id))
        pg_session.flush()
    assert_pg_integrity_error(exc_info, sqlstate="23503")

    # ProjectResource blocks Resource delete
    proj = make_project(pg_session, staff)
    res_prj = make_resource(pg_session, cat, resource_type="reusable_tool")
    pg_session.add(
        ProjectResource(
            project_id=proj.id,
            resource_id=res_prj.id,
            resource_type="reusable_tool",
            planned_qty=Decimal(1),
            added_by=staff.id,
        )
    )
    pg_session.flush()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(Resource).where(Resource.id == res_prj.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_project_resources_resource_type"
    )


def test_24_m11_characterization_request_backed_allocation_project_mismatch_allowed(
    pg_session: Session,
) -> None:
    """Case 24 (M11 / F6 DB limitation characterization): mismatched project_id allowed.

    ``resource_allocations.project_id`` is not FK-locked to ``resource_requests.project_id``.
    The checkout service must copy ``request.project_id`` onto request-backed allocations.
    """
    from app.models import ResourceRequestItem

    staff = make_user(pg_session)
    student = make_user(pg_session)
    proj_a = make_project(pg_session, student, status="active")
    proj_b = make_project(pg_session, student, status="active")
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", usage_mode="take_away")

    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=student.id,
        project_id=proj_a.id,
        status="approved",
    )
    pg_session.add(req)
    pg_session.flush()

    item = ResourceRequestItem(
        request_id=req.id,
        requester_id=student.id,
        resource_id=res.id,
        resource_type="reusable_tool",
        usage_mode="take_away",
        requested_qty=Decimal(1),
        approved_qty=Decimal(1),
        status="approved",
    )
    pg_session.add(item)
    pg_session.flush()

    alloc = ResourceAllocation(
        allocation_source="request",
        request_item_id=item.id,
        project_id=proj_b.id,  # intentionally differs from req.project_id (proj_a)
        resource_id=res.id,
        resource_type="reusable_tool",
        usage_mode="take_away",
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
    )
    pg_session.add(alloc)
    pg_session.flush()
    assert req.project_id == proj_a.id
    assert alloc.project_id == proj_b.id
