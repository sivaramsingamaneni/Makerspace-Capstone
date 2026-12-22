"""Runtime PostgreSQL 15 integration & concurrency tests for Group C services.

Covers X5 (inspection-gated restoration), X6 (damage report reference integrity),
X13 (damage-linked maintenance asset/resource consistency), and M6 (partial
damage resolution & both operation orders against maintenance completion).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    AuditLog,
    Category,
    DamageReport,
    InventoryMovement,
    MaintenanceRecord,
    Notification,
    Resource,
    ResourceAsset,
    User,
)
from app.services import (
    AllocationService,
    ConflictError,
    DamageReportService,
    MaintenanceService,
    ReturnService,
    ValidationError,
)
from conftest import (
    make_asset,
    make_category,
    make_resource,
    make_user,
    utc_now,
)
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session


def test_inspection_outcomes_gate_asset_restoration(pg_session: Session) -> None:
    """X5: failed & conditional_hold keep asset unavailable; passed restores availability."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(
        pg_session,
        cat,
        resource_type="asset",
        usage_mode="onsite_only",
        on_hand_qty=Decimal(2),
        unavailable_qty=Decimal(1),
    )
    asset = make_asset(pg_session, res, is_bookable=True, status="maintenance")
    now = utc_now().replace(microsecond=0)

    for bad_outcome in ("failed", "conditional_hold"):
        m = MaintenanceService.schedule_maintenance(
            pg_session,
            resource_id=res.id,
            asset_id=asset.id,
            created_by=staff.id,
            maintenance_type="corrective",
            description=f"Test {bad_outcome}",
            scheduled_start=now,
            scheduled_end=now + timedelta(hours=1),
        )
        MaintenanceService.complete_maintenance(
            pg_session,
            maintenance_id=m.id,
            actual_start=now,
            actual_end=now + timedelta(minutes=30),
            completion_notes=f"Completed with {bad_outcome}",
            inspection_outcome=bad_outcome,
            inspected_by=staff.id,
            inspected_at=now + timedelta(minutes=45),
        )
        pg_session.flush()
        assert asset.status == "maintenance"
        assert res.unavailable_qty == Decimal(1)

        with pytest.raises(ConflictError):
            MaintenanceService.complete_maintenance(
                pg_session,
                maintenance_id=m.id,
                actual_start=now,
                actual_end=now + timedelta(minutes=30),
                completion_notes="Duplicate completion",
                inspection_outcome="passed",
                inspected_by=staff.id,
                inspected_at=now + timedelta(minutes=50),
            )

    passed_m = MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset.id,
        created_by=staff.id,
        maintenance_type="corrective",
        description="Final repair",
        scheduled_start=now + timedelta(hours=2),
        scheduled_end=now + timedelta(hours=3),
    )
    MaintenanceService.complete_maintenance(
        pg_session,
        maintenance_id=passed_m.id,
        actual_start=now + timedelta(hours=2),
        actual_end=now + timedelta(hours=2, minutes=30),
        completion_notes="Passed inspection",
        inspection_outcome="passed",
        inspected_by=staff.id,
        inspected_at=now + timedelta(hours=2, minutes=45),
    )
    pg_session.flush()
    assert asset.status == "available"
    assert res.unavailable_qty == Decimal(0)


def test_damage_report_reference_integrity_and_maintenance_link(pg_session: Session) -> None:
    """X6 & X13: Reject mismatched allocation/return/asset/resource links; accept matching."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    res_b = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(1))
    asset_a1 = make_asset(pg_session, res_a)
    asset_a2 = make_asset(pg_session, res_a)
    now = utc_now().replace(microsecond=0)

    alloc_1 = AllocationService.create_direct_allocation(
        pg_session,
        resource_id=res_a.id,
        asset_id=asset_a1.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
        notes="Checkout A1",
    )
    alloc_2 = AllocationService.create_direct_allocation(
        pg_session,
        resource_id=res_a.id,
        asset_id=asset_a2.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
        notes="Checkout A2",
    )
    ret_2 = ReturnService.record_return(
        pg_session,
        allocation_id=alloc_2.id,
        asset_id=asset_a2.id,
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="damaged",
    )
    pg_session.flush()

    # Valid matching references
    ok_report = DamageReportService.create_damage_report(
        pg_session,
        resource_id=res_a.id,
        asset_id=asset_a2.id,
        allocation_id=alloc_2.id,
        return_id=ret_2.id,
        reported_by=staff.id,
        severity="high",
        description="Cracked housing",
    )
    pg_session.flush()
    assert ok_report.id is not None

    # Mismatched return vs allocation (X6)
    with pytest.raises(ValidationError):
        DamageReportService.create_damage_report(
            pg_session,
            resource_id=res_a.id,
            asset_id=asset_a1.id,
            allocation_id=alloc_1.id,
            return_id=ret_2.id,
            reported_by=staff.id,
            severity="medium",
            description="Mismatched return",
        )

    # Mismatched asset vs allocation (X6)
    with pytest.raises(ValidationError):
        DamageReportService.create_damage_report(
            pg_session,
            resource_id=res_a.id,
            asset_id=asset_a2.id,
            allocation_id=alloc_1.id,
            reported_by=staff.id,
            severity="medium",
            description="Mismatched asset",
        )

    # Mismatched resource vs asset (X6)
    with pytest.raises(ValidationError):
        DamageReportService.create_damage_report(
            pg_session,
            resource_id=res_b.id,
            asset_id=asset_a1.id,
            reported_by=staff.id,
            severity="low",
            description="Wrong resource",
        )

    # X13: Maintenance on asset_a1 linked to damage report on asset_a2 -> rejected
    with pytest.raises(ValidationError):
        MaintenanceService.schedule_maintenance(
            pg_session,
            resource_id=res_a.id,
            asset_id=asset_a1.id,
            damage_report_id=ok_report.id,
            created_by=staff.id,
            maintenance_type="corrective",
            description="Wrong asset linked to damage report",
            scheduled_start=now,
            scheduled_end=now + timedelta(hours=1),
        )

    # Matching damage-linked maintenance succeeds
    linked_m = MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res_a.id,
        asset_id=asset_a2.id,
        damage_report_id=ok_report.id,
        created_by=staff.id,
        maintenance_type="corrective",
        description="Matching repair",
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=1),
    )
    pg_session.flush()
    assert linked_m.damage_report_id == ok_report.id


def test_partial_damage_resolution_both_operation_orders(pg_session: Session) -> None:
    """M6: Asset stays unavailable until BOTH all damage reports and active maintenance clear."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(
        pg_session,
        cat,
        resource_type="asset",
        usage_mode="onsite_only",
        on_hand_qty=Decimal(1),
        unavailable_qty=Decimal(1),
    )
    asset = make_asset(pg_session, res, is_bookable=True, status="damaged")
    now = utc_now().replace(microsecond=0)

    d1 = DamageReportService.create_damage_report(
        pg_session,
        resource_id=res.id,
        asset_id=asset.id,
        reported_by=staff.id,
        severity="high",
        description="Issue 1",
    )
    d2 = DamageReportService.create_damage_report(
        pg_session,
        resource_id=res.id,
        asset_id=asset.id,
        reported_by=staff.id,
        severity="medium",
        description="Issue 2",
    )
    m = MaintenanceService.schedule_maintenance(
        pg_session,
        resource_id=res.id,
        asset_id=asset.id,
        damage_report_id=d1.id,
        created_by=staff.id,
        maintenance_type="corrective",
        description="Repair Issue 1",
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=1),
    )
    pg_session.flush()

    # Order 1: Resolve d1 while d2 and m are open -> stays damaged
    DamageReportService.resolve_damage_report(
        pg_session,
        damage_report_id=d1.id,
        resolved_by=staff.id,
        status="resolved",
        resolution_notes="Fixed issue 1",
        restore_asset_if_clear=True,
    )
    pg_session.flush()
    assert asset.status == "damaged"
    assert res.unavailable_qty == Decimal(1)

    # Order 2: Complete maintenance (passed) while d2 is still open -> STILL stays damaged
    MaintenanceService.complete_maintenance(
        pg_session,
        maintenance_id=m.id,
        actual_start=now,
        actual_end=now + timedelta(minutes=30),
        completion_notes="Passed repair check",
        inspection_outcome="passed",
        inspected_by=staff.id,
        inspected_at=now + timedelta(minutes=45),
    )
    pg_session.flush()
    assert asset.status == "damaged"
    assert res.unavailable_qty == Decimal(1)

    # Resolve final damage report d2 -> NOW restores to available
    DamageReportService.resolve_damage_report(
        pg_session,
        damage_report_id=d2.id,
        resolved_by=staff.id,
        status="resolved",
        resolution_notes="Fixed issue 2",
        restore_asset_if_clear=True,
    )
    pg_session.flush()
    assert asset.status == "available"
    assert res.unavailable_qty == Decimal(0)


def test_concurrent_damage_resolution_and_maintenance_completion(pg_engine: Engine) -> None:
    """Two sessions finish damage resolution & maintenance simultaneously; asset clears once."""
    now = utc_now().replace(microsecond=0)
    with Session(pg_engine) as setup:
        staff = make_user(setup)
        cat = make_category(setup)
        res = make_resource(
            setup,
            cat,
            resource_type="asset",
            usage_mode="onsite_only",
            on_hand_qty=Decimal(1),
            unavailable_qty=Decimal(1),
        )
        asset = make_asset(setup, res, is_bookable=True, status="maintenance")
        d = DamageReportService.create_damage_report(
            setup,
            resource_id=res.id,
            asset_id=asset.id,
            reported_by=staff.id,
            severity="medium",
            description="Concurrent test damage",
        )
        m = MaintenanceService.schedule_maintenance(
            setup,
            resource_id=res.id,
            asset_id=asset.id,
            damage_report_id=d.id,
            created_by=staff.id,
            maintenance_type="corrective",
            description="Concurrent test repair",
            scheduled_start=now,
            scheduled_end=now + timedelta(hours=1),
        )
        setup.commit()
        ids = (staff.id, cat.id, res.id, asset.id, d.id, m.id)

    staff_id, cat_id, res_id, asset_id, dmg_id, maint_id = ids

    def _run(kind: str) -> str:
        with Session(pg_engine) as sess:
            if kind == "damage":
                DamageReportService.resolve_damage_report(
                    sess,
                    damage_report_id=dmg_id,
                    resolved_by=staff_id,
                    status="resolved",
                    resolution_notes="Resolved",
                    restore_asset_if_clear=True,
                )
            else:
                MaintenanceService.complete_maintenance(
                    sess,
                    maintenance_id=maint_id,
                    actual_start=now,
                    actual_end=now + timedelta(minutes=30),
                    completion_notes="Completed",
                    inspection_outcome="passed",
                    inspected_by=staff_id,
                    inspected_at=now + timedelta(minutes=45),
                )
            sess.commit()
            return "ok"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_run, ["damage", "maintenance"]))
        assert results == ["ok", "ok"]

        with Session(pg_engine) as check:
            a = check.execute(select(ResourceAsset).where(ResourceAsset.id == asset_id)).scalar_one()
            r = check.execute(select(Resource).where(Resource.id == res_id)).scalar_one()
            mvs = check.execute(
                select(InventoryMovement).where(InventoryMovement.resource_id == res_id)
            ).scalars().all()
            assert a.status == "available"
            assert r.unavailable_qty == Decimal(0)
            assert len(mvs) == 1
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(InventoryMovement).where(InventoryMovement.resource_id == res_id))
            cleanup.execute(delete(MaintenanceRecord).where(MaintenanceRecord.id == maint_id))
            cleanup.execute(delete(DamageReport).where(DamageReport.id == dmg_id))
            cleanup.execute(delete(Notification).where(Notification.recipient_id == staff_id))
            cleanup.execute(delete(AuditLog).where(AuditLog.actor_id == staff_id))
            cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id == asset_id))
            cleanup.execute(delete(Resource).where(Resource.id == res_id))
            cleanup.execute(delete(Category).where(Category.id == cat_id))
            cleanup.execute(delete(User).where(User.id == staff_id))
            cleanup.commit()
