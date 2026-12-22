"""Cross-module runtime PostgreSQL 15 integrity tests on makerspace_v2_test.

Complements the four domain-focused integration suites without duplicating
their coverage. Prioritizes Phase 7.3.8 High findings (X1–X8) plus key
Medium/Low cross-module observations (X9, X17, X20) and an end-to-end
multi-table workflow smoke test.

Characterization tests explicitly document what PostgreSQL currently permits
(or rejects due to SQLAlchemy serialization defaults) versus what requires
transactional service-layer enforcement or restricted runtime DB roles.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    AuditLog,
    Category,
    DamageReport,
    InventoryMovement,
    MachineBooking,
    MaintenanceRecord,
    Notification,
    Permission,
    Project,
    ProjectMember,
    ProjectResource,
    RequestReview,
    ResourceAllocation,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
    Role,
    RolePermission,
    User,
    UserRole,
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
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# ==============================================================================
# High Findings X1–X8 (Non-Duplicate Cross-Module Characterizations)
# ==============================================================================


def test_x1_characterization_allocation_does_not_auto_update_resource_counters(
    pg_session: Session,
) -> None:
    """X1: Inserting an allocation does not automatically sync resources.*_qty."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(
        pg_session,
        cat,
        resource_type="reusable_tool",
        usage_mode="take_away",
        on_hand_qty=Decimal(5),
        allocated_qty=Decimal(0),
    )

    alloc = ResourceAllocation(
        allocation_source="direct_staff",
        resource_id=res.id,
        resource_type="reusable_tool",
        usage_mode="take_away",
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(2),
        notes="X1 counter sync characterization",
    )
    pg_session.add(alloc)
    pg_session.flush()
    pg_session.expire(res)

    assert res.on_hand_qty == Decimal("5.000")
    assert res.allocated_qty == Decimal("0.000")


def test_x2_characterization_cumulative_returns_exceeding_allocation_allowed(
    pg_session: Session,
) -> None:
    """X2: DB does not enforce SUM(resource_returns.returned_qty) <= allocation.allocated_qty.

    (Nullable asset_id MATCH SIMPLE bypass is already covered in
    ``test_postgres_inventory_allocation_integrity.py::test_f2_...``.)
    """
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(
        pg_session,
        cat,
        resource_type="reusable_tool",
        usage_mode="take_away",
        on_hand_qty=Decimal(5),
    )
    alloc = ResourceAllocation(
        allocation_source="direct_staff",
        resource_id=res.id,
        resource_type="reusable_tool",
        usage_mode="take_away",
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(2),
        notes="X2 cumulative return test",
    )
    pg_session.add(alloc)
    pg_session.flush()

    r1 = ResourceReturn(
        allocation_id=alloc.id,
        resource_id=res.id,
        resource_type="reusable_tool",
        received_by=staff.id,
        returned_qty=Decimal(2),
        return_condition="good",
    )
    r2 = ResourceReturn(
        allocation_id=alloc.id,
        resource_id=res.id,
        resource_type="reusable_tool",
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="good",
    )
    pg_session.add_all([r1, r2])
    pg_session.flush()
    assert r1.returned_qty + r2.returned_qty == Decimal(3)
    assert alloc.allocated_qty == Decimal(2)


def test_x3_characterization_booking_non_bookable_and_maintenance_asset_allowed(
    pg_session: Session,
) -> None:
    """X3: machine_bookings.asset_id does not check is_bookable or asset status."""
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    non_bookable = make_asset(pg_session, res, is_bookable=False, status="available")
    under_maint = make_asset(pg_session, res, is_bookable=True, status="maintenance")
    now = utc_now()

    b1 = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=non_bookable.id,
        user_id=student.id,
        start_time=now,
        end_time=now + timedelta(hours=1),
        status="approved",
    )
    b2 = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=under_maint.id,
        user_id=student.id,
        start_time=now,
        end_time=now + timedelta(hours=1),
        status="approved",
    )
    pg_session.add_all([b1, b2])
    pg_session.flush()
    assert b1.status == "approved"
    assert b2.status == "approved"


def test_x4_characterization_approved_booking_overlapping_maintenance_allowed(
    pg_session: Session,
) -> None:
    """X4: Approved booking and planned maintenance can overlap on the same asset."""
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True)
    now = utc_now()

    booking = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=student.id,
        start_time=now,
        end_time=now + timedelta(hours=2),
        status="approved",
    )
    maint = MaintenanceRecord(
        resource_id=res.id,
        resource_type="asset",
        asset_id=asset.id,
        created_by=staff.id,
        maintenance_type="preventive",
        status="planned",
        description="Overlapping maintenance window",
        scheduled_start=now + timedelta(minutes=30),
        scheduled_end=now + timedelta(hours=3),
    )
    pg_session.add_all([booking, maint])
    pg_session.flush()
    assert booking.asset_id == maint.asset_id == asset.id


def test_x5_characterization_asset_marked_available_after_failed_inspection_allowed(
    pg_session: Session,
) -> None:
    """X5: DB allows setting asset status to 'available' despite failed inspection."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True, status="maintenance")
    now = utc_now()

    maint = MaintenanceRecord(
        resource_id=res.id,
        resource_type="asset",
        asset_id=asset.id,
        created_by=staff.id,
        maintenance_type="corrective",
        status="completed",
        description="Repair attempted",
        actual_start=now - timedelta(hours=2),
        actual_end=now - timedelta(hours=1),
        completion_notes="Still failing calibration.",
        inspection_outcome="failed",
        inspected_by=staff.id,
        inspected_at=now,
    )
    pg_session.add(maint)
    pg_session.flush()

    pg_session.execute(
        update(asset.__class__).where(asset.__class__.id == asset.id).values(status="available")
    )
    pg_session.flush()
    pg_session.expire(asset)
    assert asset.status == "available"
    assert maint.inspection_outcome == "failed"


def test_x6_characterization_damage_report_asset_mismatch_with_allocation_allowed(
    pg_session: Session,
) -> None:
    """X6: DamageReport on asset B can link an allocation for asset A (same resource).

    (Mismatched return.allocation_id vs report.allocation_id is already covered in
    ``test_postgres_maintenance_damage_project_integrity.py::test_07_m1_...``.)
    """
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    asset_a = make_asset(pg_session, res)
    asset_b = make_asset(pg_session, res)

    alloc_a = ResourceAllocation(
        allocation_source="direct_staff",
        resource_id=res.id,
        resource_type="asset",
        usage_mode="take_away",
        asset_id=asset_a.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
        notes="Allocation for asset A",
    )
    pg_session.add(alloc_a)
    pg_session.flush()

    report_b = DamageReport(
        resource_id=res.id,
        resource_type="asset",
        asset_id=asset_b.id,
        allocation_id=alloc_a.id,
        reported_by=student.id,
        quantity_affected=Decimal(1),
        severity="medium",
        description="Asset B referencing allocation A",
    )
    pg_session.add(report_b)
    pg_session.flush()
    assert report_b.asset_id == asset_b.id
    assert alloc_a.asset_id == asset_a.id


def test_x7_characterization_project_lead_drift_from_active_member_lead_allowed(
    pg_session: Session,
) -> None:
    """X7: projects.lead_id is not DB-constrained to match active project_members lead."""
    lead_header = make_user(pg_session)
    lead_member = make_user(pg_session)
    project = make_project(pg_session, lead_header, status="active")

    member_lead = ProjectMember(
        project_id=project.id,
        user_id=lead_member.id,
        role="lead",
        is_active=True,
        assigned_by=lead_header.id,
    )
    pg_session.add(member_lead)
    pg_session.flush()
    assert project.lead_id == lead_header.id
    assert member_lead.user_id == lead_member.id


def test_x8_characterization_inventory_movement_update_and_delete_currently_allowed(
    pg_session: Session,
) -> None:
    """X8: inventory_movements accepts UPDATE and DELETE under the current test DB role.

    (``audit_logs`` append-only observation is already covered in
    ``test_postgres_notifications_audit_integrity.py::test_14_n1_...``.)
    """
    actor = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(3))

    mv = InventoryMovement(
        resource_id=res.id,
        resource_type="reusable_tool",
        movement_type="stock_receipt",
        quantity=Decimal(1),
        on_hand_before=Decimal(2),
        on_hand_after=Decimal(3),
        reserved_before=Decimal(0),
        reserved_after=Decimal(0),
        allocated_before=Decimal(0),
        allocated_after=Decimal(0),
        unavailable_before=Decimal(0),
        unavailable_after=Decimal(0),
        actor_id=actor.id,
        reason="Original receipt reason",
    )
    pg_session.add(mv)
    pg_session.flush()

    pg_session.execute(
        update(InventoryMovement)
        .where(InventoryMovement.id == mv.id)
        .values(reason="Mutated reason")
    )
    pg_session.flush()
    pg_session.expire(mv)
    assert mv.reason == "Mutated reason"

    pg_session.execute(delete(InventoryMovement).where(InventoryMovement.id == mv.id))
    pg_session.flush()
    assert (
        pg_session.execute(
            select(InventoryMovement).where(InventoryMovement.id == mv.id)
        ).scalar_one_or_none()
        is None
    )


# ==============================================================================
# Key Medium / Low Cross-Module Observations & End-to-End Graph Smoke
# ==============================================================================


def test_x9_audit_log_explicit_python_none_persists_as_sql_null(
    pg_session: Session,
) -> None:
    """X9 (fixed in Phase 7.3.11): JSONB(none_as_null=True) persists Python None as SQL NULL."""
    from sqlalchemy import text

    actor = make_user(pg_session)
    entry = AuditLog(
        actor_id=actor.id,
        action="x9.jsonb_none_test",
        entity_type="user",
        before_data=None,
        after_data=None,
    )
    pg_session.add(entry)
    pg_session.flush()

    is_null = pg_session.execute(
        text("SELECT before_data IS NULL AND after_data IS NULL FROM audit_logs WHERE id = :id"),
        {"id": entry.id},
    ).scalar_one()
    assert is_null is True


def test_x17_characterization_inactive_user_allowed_in_requests_bookings_projects(
    pg_session: Session,
) -> None:
    """X17: DB allows inactive users (is_active=False) on new requests, bookings, and projects."""
    inactive_user = User(
        email=f"inactive-{make_unique_suffix()}@example.com",
        full_name="Inactive User",
        password_hash="non-loginable-test-hash",
        is_active=False,
    )
    pg_session.add(inactive_user)
    pg_session.flush()

    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, res, is_bookable=True)
    now = utc_now()

    proj = make_project(pg_session, inactive_user, status="active")
    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=inactive_user.id,
        project_id=proj.id,
    )
    booking = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=inactive_user.id,
        project_id=proj.id,
        start_time=now,
        end_time=now + timedelta(hours=1),
    )
    pg_session.add_all([req, booking])
    pg_session.flush()
    assert inactive_user.is_active is False


def test_x20_characterization_multi_hop_category_cycle_allowed(pg_session: Session) -> None:
    """X20: ck_categories_no_self_parent blocks A -> A, not multi-hop A -> B -> A."""
    suffix = make_unique_suffix()
    cat_a = Category(name=f"Cat A {suffix}", slug=f"cat-a-{suffix}")
    pg_session.add(cat_a)
    pg_session.flush()

    cat_b = Category(name=f"Cat B {suffix}", slug=f"cat-b-{suffix}", parent_id=cat_a.id)
    pg_session.add(cat_b)
    pg_session.flush()

    cat_a.parent_id = cat_b.id
    pg_session.flush()
    assert cat_a.parent_id == cat_b.id
    assert cat_b.parent_id == cat_a.id


def test_cross_module_workflow_graph_and_delete_protection(pg_session: Session) -> None:
    """End-to-end graph linking all 8 modules with RESTRICT delete protection."""
    staff = make_user(pg_session)
    student = make_user(pg_session)

    role = Role(name=f"role_{make_unique_suffix()}")
    perm = Permission(code=f"perm.{make_unique_suffix()}")
    pg_session.add_all([role, perm])
    pg_session.flush()
    pg_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    pg_session.add(UserRole(user_id=staff.id, role_id=role.id, assigned_by=staff.id))

    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)
    proj = make_project(pg_session, student, status="active")
    pg_session.add(
        ProjectMember(project_id=proj.id, user_id=student.id, role="lead", assigned_by=staff.id)
    )
    pg_session.add(
        ProjectResource(
            project_id=proj.id,
            resource_id=res.id,
            resource_type="asset",
            planned_qty=Decimal(1),
            added_by=student.id,
        )
    )

    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=student.id,
        project_id=proj.id,
        status="approved",
    )
    pg_session.add(req)
    pg_session.flush()
    item = ResourceRequestItem(
        request_id=req.id,
        requester_id=student.id,
        resource_id=res.id,
        resource_type="asset",
        usage_mode="take_away",
        requested_qty=Decimal(1),
        approved_qty=Decimal(1),
        status="approved",
    )
    pg_session.add(item)
    pg_session.flush()
    pg_session.add(
        RequestReview(
            request_id=req.id,
            requester_id=student.id,
            request_item_id=item.id,
            reviewer_id=staff.id,
            decision="approved",
            approved_qty=Decimal(1),
        )
    )
    alloc = ResourceAllocation(
        allocation_source="request",
        request_item_id=item.id,
        project_id=proj.id,
        resource_id=res.id,
        resource_type="asset",
        usage_mode="take_away",
        asset_id=asset.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
    )
    pg_session.add(alloc)
    pg_session.flush()
    pg_session.add(
        ResourceReturn(
            allocation_id=alloc.id,
            resource_id=res.id,
            resource_type="asset",
            asset_id=asset.id,
            received_by=staff.id,
            returned_qty=Decimal(1),
            return_condition="good",
        )
    )
    pg_session.add(
        InventoryMovement(
            resource_id=res.id,
            resource_type="asset",
            asset_id=asset.id,
            movement_type="checkout_allocation",
            quantity=Decimal(1),
            on_hand_before=Decimal(2),
            on_hand_after=Decimal(1),
            reserved_before=Decimal(1),
            reserved_after=Decimal(0),
            allocated_before=Decimal(0),
            allocated_after=Decimal(1),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(0),
            actor_id=staff.id,
            reason="E2E graph checkout",
            reference_type="resource_allocation",
            reference_id=alloc.id,
        )
    )
    pg_session.add(
        Notification(
            recipient_id=student.id,
            notification_type="allocation_created",
            title="Item Checked Out",
            message="Your requested asset has been checked out.",
            reference_type="resource_allocation",
            reference_id=alloc.id,
            dedupe_key=f"e2e-{make_unique_suffix()}",
        )
    )
    pg_session.add(
        AuditLog(
            actor_id=staff.id,
            action="allocation.created",
            entity_type="resource_allocation",
            entity_id=alloc.id,
            after_data={"status": "active"},
            metadata_={"source": "e2e_test"},
        )
    )
    pg_session.flush()

    # Verify ON DELETE RESTRICT on core parent records across the graph
    for model_cls, obj_id in (
        (User, student.id),
        (Project, proj.id),
        (ResourceRequest, req.id),
        (ResourceAllocation, alloc.id),
    ):
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            pg_session.execute(delete(model_cls).where(model_cls.id == obj_id))
            pg_session.flush()
        assert_pg_integrity_error(exc_info, sqlstate="23503")
