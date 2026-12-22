"""Runtime PostgreSQL 15 integration & concurrency tests for Group D services.

Covers X7 (project lead sync & concurrent transfer), X16 (terminal project write
guards & completion blockers), X17 (inactive user rejection & system exception),
and X20 (direct and multi-hop category cycle prevention).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    AuditLog,
    MachineBooking,
    Notification,
    Project,
    ProjectMember,
    User,
)
from app.services import (
    AllocationService,
    CategoryService,
    ConflictError,
    InactiveUserError,
    ProjectService,
    ServiceError,
    ValidationError,
    require_active_user,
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


def test_project_create_and_lead_transfer_sync_and_history(pg_session: Session) -> None:
    """X7: create_project and transfer_lead keep lead_id synced with single active lead row."""
    admin = make_user(pg_session)
    lead1 = make_user(pg_session)
    lead2 = make_user(pg_session)

    project = ProjectService.create_project(
        pg_session,
        code=f"PRJ-{make_unique_suffix()}",
        title="Autonomous Rover",
        lead_id=lead1.id,
        created_by=admin.id,
    )
    pg_session.flush()

    active_leads = pg_session.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id,
            ProjectMember.role == "lead",
            ProjectMember.is_active.is_(True),
        )
    ).scalars().all()
    assert [m.user_id for m in active_leads] == [lead1.id]

    # Direct add_member with role='lead' rejected
    with pytest.raises(ValidationError):
        ProjectService.add_member(
            pg_session, project_id=project.id, user_id=lead2.id, assigned_by=admin.id, role="lead"
        )

    # Transfer to existing lead rejected
    with pytest.raises(ValidationError):
        ProjectService.transfer_lead(
            pg_session, project_id=project.id, new_lead_id=lead1.id, actor_id=admin.id
        )

    # Add lead2 as regular member first, then promote via transfer_lead
    ProjectService.add_member(
        pg_session, project_id=project.id, user_id=lead2.id, assigned_by=admin.id, role="member"
    )
    pg_session.flush()

    ProjectService.transfer_lead(
        pg_session,
        project_id=project.id,
        new_lead_id=lead2.id,
        actor_id=admin.id,
        reason="Graduation handoff",
    )
    pg_session.flush()
    assert project.lead_id == lead2.id

    all_members = pg_session.execute(
        select(ProjectMember).where(ProjectMember.project_id == project.id)
    ).scalars().all()
    active_after = [m for m in all_members if m.is_active]
    inactive_after = [m for m in all_members if not m.is_active]
    assert len(active_after) == 1
    assert active_after[0].user_id == lead2.id
    assert active_after[0].role == "lead"
    assert len(inactive_after) == 2
    assert all(m.left_at is not None for m in inactive_after)


def test_terminal_project_guards_and_completion_blockers(pg_session: Session) -> None:
    """X16: Completion blocked by open allocation/booking; terminal project blocks writes."""
    staff = make_user(pg_session)
    lead = make_user(pg_session)
    member = make_user(pg_session)
    cat = make_category(pg_session)
    tool = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(3))
    machine = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    asset = make_asset(pg_session, machine, is_bookable=True)
    now = utc_now()

    proj = ProjectService.create_project(
        pg_session,
        code=f"PRJ-{make_unique_suffix()}",
        title="CNC Bracket",
        lead_id=lead.id,
        created_by=staff.id,
    )
    pg_session.flush()

    alloc = AllocationService.create_direct_allocation(
        pg_session,
        resource_id=tool.id,
        allocated_by=staff.id,
        allocated_to=lead.id,
        allocated_qty=Decimal(1),
        project_id=proj.id,
        notes="Project tool checkout",
    )
    pg_session.flush()

    with pytest.raises(ConflictError):
        ProjectService.complete_project(pg_session, project_id=proj.id, actor_id=staff.id)

    alloc.status = "returned"
    alloc.returned_qty = Decimal(1)
    pg_session.flush()

    booking = MachineBooking(
        booking_number=f"BK-{make_unique_suffix()}",
        asset_id=asset.id,
        user_id=lead.id,
        project_id=proj.id,
        start_time=now,
        end_time=now + timedelta(hours=1),
        status="approved",
    )
    pg_session.add(booking)
    pg_session.flush()

    with pytest.raises(ConflictError):
        ProjectService.complete_project(pg_session, project_id=proj.id, actor_id=staff.id)

    booking.status = "completed"
    pg_session.flush()

    completed = ProjectService.complete_project(pg_session, project_id=proj.id, actor_id=staff.id)
    pg_session.flush()
    assert completed.status == "completed"
    assert completed.completed_at is not None

    with pytest.raises(ConflictError):
        ProjectService.add_member(
            pg_session, project_id=proj.id, user_id=member.id, assigned_by=staff.id
        )
    with pytest.raises(ConflictError):
        ProjectService.add_planned_resource(
            pg_session,
            project_id=proj.id,
            resource_id=tool.id,
            planned_qty=Decimal(1),
            added_by=staff.id,
        )
    with pytest.raises(ConflictError):
        AllocationService.create_direct_allocation(
            pg_session,
            resource_id=tool.id,
            allocated_by=staff.id,
            allocated_to=lead.id,
            allocated_qty=Decimal(1),
            project_id=proj.id,
            notes="Should fail on completed project",
        )


def test_inactive_human_user_rejected_and_system_exception(pg_session: Session) -> None:
    """X17: Reject inactive human users on Group D mutations; allow system actor exception."""
    staff = make_user(pg_session)
    inactive = User(
        email=f"inactive-{make_unique_suffix()}@example.com",
        full_name="Inactive User",
        password_hash="!unusable!",
        is_active=False,
    )
    pg_session.add(inactive)
    pg_session.flush()

    with pytest.raises(InactiveUserError):
        ProjectService.create_project(
            pg_session,
            code=f"PRJ-{make_unique_suffix()}",
            title="Blocked Project",
            lead_id=inactive.id,
            created_by=staff.id,
        )

    assert (
        require_active_user(
            pg_session, inactive.id, "System", allow_system_user_id=inactive.id
        ).id
        == inactive.id
    )


def test_category_cycle_prevention_direct_and_multi_hop(pg_session: Session) -> None:
    """X20: Block A->A, A->B->A, and A->B->C->A; allow valid hierarchy."""
    actor = make_user(pg_session)
    cat_a = make_category(pg_session)
    cat_b = make_category(pg_session)
    cat_c = make_category(pg_session)

    # Direct self-cycle A -> A
    with pytest.raises(ValidationError):
        CategoryService.set_parent(
            pg_session, category_id=cat_a.id, parent_id=cat_a.id, actor_id=actor.id
        )

    # Valid chain: C -> B -> A
    CategoryService.set_parent(
        pg_session, category_id=cat_b.id, parent_id=cat_a.id, actor_id=actor.id
    )
    CategoryService.set_parent(
        pg_session, category_id=cat_c.id, parent_id=cat_b.id, actor_id=actor.id
    )
    pg_session.flush()
    assert cat_b.parent_id == cat_a.id
    assert cat_c.parent_id == cat_b.id

    # 2-hop cycle: A -> B (-> A)
    with pytest.raises(ValidationError):
        CategoryService.set_parent(
            pg_session, category_id=cat_a.id, parent_id=cat_b.id, actor_id=actor.id
        )

    # 3-hop cycle: A -> C (-> B -> A)
    with pytest.raises(ValidationError):
        CategoryService.set_parent(
            pg_session, category_id=cat_a.id, parent_id=cat_c.id, actor_id=actor.id
        )


def test_concurrent_project_lead_transfers_keep_single_active_lead(pg_engine: Engine) -> None:
    """X7 concurrency: Two sessions transferring lead concurrently leave exactly one lead."""
    with Session(pg_engine) as setup:
        admin = make_user(setup)
        lead1 = make_user(setup)
        lead2 = make_user(setup)
        lead3 = make_user(setup)
        proj = ProjectService.create_project(
            setup,
            code=f"PRJ-{make_unique_suffix()}",
            title="Concurrent Lead Test",
            lead_id=lead1.id,
            created_by=admin.id,
        )
        setup.commit()
        user_ids = [admin.id, lead1.id, lead2.id, lead3.id]
        project_id = proj.id
        admin_id = admin.id
        targets = (lead2.id, lead3.id)

    def _xfer(new_lead_id) -> str:
        with Session(pg_engine) as sess:
            try:
                ProjectService.transfer_lead(
                    sess, project_id=project_id, new_lead_id=new_lead_id, actor_id=admin_id
                )
                sess.commit()
                return "ok"
            except ServiceError:
                sess.rollback()
                return "rejected"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_xfer, targets))
        assert results.count("ok") >= 1

        with Session(pg_engine) as check:
            p = check.execute(select(Project).where(Project.id == project_id)).scalar_one()
            active_leads = check.execute(
                select(ProjectMember).where(
                    ProjectMember.project_id == project_id,
                    ProjectMember.role == "lead",
                    ProjectMember.is_active.is_(True),
                )
            ).scalars().all()
            assert len(active_leads) == 1
            assert active_leads[0].user_id == p.lead_id
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
            cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cleanup.execute(delete(ProjectMember).where(ProjectMember.project_id == project_id))
            cleanup.execute(delete(Project).where(Project.id == project_id))
            cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
