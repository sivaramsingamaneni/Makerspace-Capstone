"""Real PostgreSQL least-privilege & append-only tests authenticated as makerspace_v2_test_runtime.

Connects via ``get_settings().test_runtime_database_url`` as a genuine separate
non-owner PostgreSQL login (NOT ``SET ROLE`` from owner). Synthetic rows created
by runtime workflow tests are cleaned up via the owner ``pg_engine`` in ``finally``.
"""

from collections.abc import Generator
from datetime import timedelta
from decimal import Decimal

import pytest
from app.core.config import get_settings
from app.core.database import validate_v2_test_database_target
from app.models import (
    AuditLog,
    BookingEvent,
    Category,
    DamageReport,
    IdempotencyRecord,
    InventoryMovement,
    MachineBooking,
    MaintenanceRecord,
    Notification,
    Project,
    ProjectMember,
    RequestReview,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
    User,
)
from app.services import (
    AllocationService,
    BookingService,
    DamageReportService,
    MaintenanceService,
    NotificationService,
    ProjectService,
    RequestService,
    ReturnService,
)
from conftest import (
    make_asset,
    make_category,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def runtime_engine() -> Generator[Engine, None, None]:
    """Create a validated engine authenticated as makerspace_v2_test_runtime."""
    url = validate_v2_test_database_target(get_settings().test_runtime_database_url)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            db_name, db_user = conn.execute(
                text("SELECT current_database(), current_user")
            ).one()
        assert db_name == "makerspace_v2_test"
        assert db_user == "makerspace_v2_test_runtime"
        yield engine
    finally:
        engine.dispose()


def _assert_insufficient_privilege(
    engine: Engine, sql: str, params: dict[str, object] | None = None
) -> None:
    with pytest.raises(ProgrammingError) as exc_info, engine.connect() as conn:
        conn.execute(text(sql), params or {})
        conn.commit()
    orig = exc_info.value.orig
    assert orig is not None
    assert orig.sqlstate == "42501", f"Expected SQLSTATE 42501, got {orig.sqlstate}: {orig}"


def test_runtime_role_attributes_membership_and_ownership(runtime_engine: Engine) -> None:
    """Verify runtime role has no elevated attributes, no owner membership, and owns nothing."""
    with runtime_engine.connect() as conn:
        attrs = conn.execute(
            text(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
        ).one()
        assert tuple(attrs) == (False, False, False, False, False)

        # Must not be a member of owner/migration roles
        memberships = conn.execute(
            text(
                "SELECT r.rolname FROM pg_auth_members m "
                "JOIN pg_roles r ON r.oid = m.roleid "
                "JOIN pg_roles u ON u.oid = m.member "
                "WHERE u.rolname = current_user"
            )
        ).scalars().all()
        assert "makerspace_v2_user" not in memberships
        assert "makerspace_v2_test_user" not in memberships

        owned_tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tableowner = current_user"
            )
        ).scalars().all()
        assert owned_tables == []


def test_append_only_and_ddl_restrictions_enforced_by_postgres(runtime_engine: Engine) -> None:
    """Verify SQLSTATE 42501 on UPDATE/DELETE/TRUNCATE for append-only tables, CREATE, & alembic."""
    for stmt in (
        "UPDATE public.audit_logs SET reason = 'tampered' WHERE false",
        "DELETE FROM public.audit_logs WHERE false",
        "TRUNCATE TABLE public.audit_logs",
        "UPDATE public.inventory_movements SET reason = 'tampered' WHERE false",
        "DELETE FROM public.inventory_movements WHERE false",
        "TRUNCATE TABLE public.inventory_movements",
        "UPDATE public.idempotency_records SET response_status = 201 WHERE false",
        "DELETE FROM public.idempotency_records WHERE false",
        "TRUNCATE TABLE public.idempotency_records",
        "UPDATE public.request_reviews SET comment = 'tampered' WHERE false",
        "DELETE FROM public.request_reviews WHERE false",
        "UPDATE public.booking_events SET event_type = 'no_show' WHERE false",
        "DELETE FROM public.booking_events WHERE false",
        "DELETE FROM public.users WHERE false",
        "DELETE FROM public.resources WHERE false",
        "SELECT * FROM public.alembic_version",
        "CREATE TABLE public.should_not_exist (id int)",
    ):
        _assert_insufficient_privilege(runtime_engine, stmt)


def test_migration_owner_role_retains_privileges(pg_engine: Engine) -> None:
    """Confirm owner role makerspace_v2_test_user still retains alembic_version access."""
    with pg_engine.connect() as conn:
        db_user = conn.execute(text("SELECT current_user")).scalar_one()
        assert db_user == "makerspace_v2_test_user"
        rev = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one()
        assert rev == "d5e2a8c1f409"


def test_representative_workflows_succeed_under_runtime_role(
    runtime_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Run full cross-module workflows authenticated strictly as makerspace_v2_test_runtime."""
    now = utc_now().replace(microsecond=0)
    user_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []
    proj_ids: list = []
    req_ids: list = []

    try:
        with Session(runtime_engine) as rt:
            staff = make_user(rt)
            student = make_user(rt)
            cat = make_category(rt)
            tool = make_resource(rt, cat, resource_type="reusable_tool", on_hand_qty=Decimal(2))
            machine = make_resource(rt, cat, resource_type="asset", usage_mode="onsite_only")
            asset = make_asset(rt, machine, is_bookable=True, status="available")

            # Project workflow
            proj = ProjectService.create_project(
                rt,
                code=f"PRJ-{make_unique_suffix()}",
                title="Runtime Role Test Project",
                lead_id=student.id,
                created_by=staff.id,
            )

            # Request & approval workflow (writes request_reviews, inventory_movements, audit, notif)
            req = ResourceRequest(
                request_number=f"REQ-{make_unique_suffix()}",
                requester_id=student.id,
                project_id=proj.id,
                status="submitted",
            )
            rt.add(req)
            rt.flush()
            item = ResourceRequestItem(
                request_id=req.id,
                requester_id=student.id,
                resource_id=tool.id,
                resource_type="reusable_tool",
                usage_mode="take_away",
                requested_qty=Decimal(1),
                status="pending",
            )
            rt.add(item)
            rt.flush()
            RequestService.approve_request_item(
                rt, request_item_id=item.id, reviewer_id=staff.id, approve_qty=Decimal(1)
            )

            # Allocation & return workflow
            alloc = AllocationService.checkout_request_item(
                rt,
                request_item_id=item.id,
                allocated_by=staff.id,
                allocated_qty=Decimal(1),
            )
            ReturnService.record_return(
                rt,
                allocation_id=alloc.id,
                received_by=staff.id,
                returned_qty=Decimal(1),
                return_condition="good",
            )

            # Booking workflow (writes booking_events)
            bk = BookingService.create_booking(
                rt,
                booking_number=f"BK-{make_unique_suffix()}",
                asset_id=asset.id,
                user_id=student.id,
                project_id=proj.id,
                start_time=now,
                end_time=now + timedelta(hours=1),
            )
            rt.flush()
            BookingService.approve_booking(rt, booking_id=bk.id, reviewer_id=staff.id)

            # Damage & maintenance workflow
            dmg = DamageReportService.create_damage_report(
                rt,
                resource_id=machine.id,
                asset_id=asset.id,
                reported_by=staff.id,
                severity="low",
                description="Runtime role damage test",
            )
            maint = MaintenanceService.schedule_maintenance(
                rt,
                resource_id=machine.id,
                asset_id=asset.id,
                damage_report_id=dmg.id,
                created_by=staff.id,
                maintenance_type="corrective",
                description="Runtime role maintenance test",
                scheduled_start=now + timedelta(hours=2),
                scheduled_end=now + timedelta(hours=3),
            )
            MaintenanceService.complete_maintenance(
                rt,
                maintenance_id=maint.id,
                actual_start=now + timedelta(hours=2),
                actual_end=now + timedelta(hours=2, minutes=30),
                completion_notes="Fixed",
                inspection_outcome="passed",
                inspected_by=staff.id,
                inspected_at=now + timedelta(hours=2, minutes=45),
            )
            DamageReportService.resolve_damage_report(
                rt,
                damage_report_id=dmg.id,
                resolved_by=staff.id,
                status="resolved",
                resolution_notes="Resolved cleanly",
                restore_asset_if_clear=True,
            )

            # Mark notification read (tests legitimate UPDATE on notifications)
            notif = rt.execute(
                select(Notification).where(Notification.recipient_id == student.id)
            ).scalars().first()
            assert notif is not None
            NotificationService.mark_as_read(
                rt, notification_id=notif.id, recipient_id=student.id
            )

            # Insert a valid synthetic row into append-only idempotency_records as runtime role
            idem_rec = IdempotencyRecord(
                actor_id=staff.id,
                operation="stock_receipt",
                target_type="resource",
                target_id=tool.id,
                idempotency_key=f"priv-check-{make_unique_suffix()}",
                request_hash="a" * 64,
                response_status=201,
                response_body={"ok": True},
                expires_at=None,
            )
            rt.add(idem_rec)
            rt.flush()

            user_ids = [staff.id, student.id]
            cat_ids = [cat.id]
            res_ids = [tool.id, machine.id]
            asset_ids = [asset.id]
            proj_ids = [proj.id]
            req_ids = [req.id]
            idem_id = idem_rec.id
            rt.commit()

        # Verify SELECT works on all three append-only tables as runtime role
        with Session(runtime_engine) as verify_rt:
            audit_row = (
                verify_rt.execute(
                    select(AuditLog).where(AuditLog.actor_id.in_(user_ids))
                )
                .scalars()
                .first()
            )
            assert audit_row is not None
            audit_id = audit_row.id

            movement_row = (
                verify_rt.execute(
                    select(InventoryMovement).where(
                        InventoryMovement.resource_id.in_(res_ids)
                    )
                )
                .scalars()
                .first()
            )
            assert movement_row is not None
            movement_id = movement_row.id

            selected_idem = verify_rt.execute(
                select(IdempotencyRecord).where(IdempotencyRecord.id == idem_id)
            ).scalar_one()
            assert selected_idem.response_status == 201

            # Verify privilege preconditions before any real-row TRUNCATE probe
            for tbl in (
                "public.audit_logs",
                "public.inventory_movements",
                "public.idempotency_records",
            ):
                privs = verify_rt.execute(
                    text(
                        "SELECT "
                        "has_table_privilege(current_user, :t, 'SELECT'), "
                        "has_table_privilege(current_user, :t, 'INSERT'), "
                        "has_table_privilege(current_user, :t, 'UPDATE'), "
                        "has_table_privilege(current_user, :t, 'DELETE'), "
                        "has_table_privilege(current_user, :t, 'TRUNCATE')"
                    ),
                    {"t": tbl},
                ).one()
                assert tuple(privs) == (True, True, False, False, False), (tbl, privs)

        def _append_only_snapshot() -> tuple:
            with Session(pg_engine) as snap:
                audits = tuple(
                    snap.execute(
                        select(
                            AuditLog.id,
                            AuditLog.action,
                            AuditLog.reason,
                            AuditLog.after_data,
                        )
                        .where(AuditLog.actor_id.in_(user_ids))
                        .order_by(AuditLog.id.asc())
                    ).all()
                )
                moves = tuple(
                    snap.execute(
                        select(
                            InventoryMovement.id,
                            InventoryMovement.reason,
                            InventoryMovement.quantity,
                            InventoryMovement.on_hand_before,
                            InventoryMovement.on_hand_after,
                        )
                        .where(InventoryMovement.resource_id.in_(res_ids))
                        .order_by(InventoryMovement.id.asc())
                    ).all()
                )
                idems = tuple(
                    snap.execute(
                        select(
                            IdempotencyRecord.id,
                            IdempotencyRecord.operation,
                            IdempotencyRecord.idempotency_key,
                            IdempotencyRecord.request_hash,
                            IdempotencyRecord.response_status,
                            IdempotencyRecord.response_body,
                            IdempotencyRecord.expires_at,
                        )
                        .where(IdempotencyRecord.id == idem_id)
                        .order_by(IdempotencyRecord.id.asc())
                    ).all()
                )
                return (audits, moves, idems)

        before_append_only = _append_only_snapshot()

        # Real-row UPDATE/DELETE and TRUNCATE denials (SQLSTATE 42501) on all 3 tables
        for stmt, params in (
            (
                "UPDATE public.audit_logs SET reason = 'tampered' WHERE id = :id",
                {"id": audit_id},
            ),
            ("DELETE FROM public.audit_logs WHERE id = :id", {"id": audit_id}),
            ("TRUNCATE TABLE public.audit_logs", None),
            (
                "UPDATE public.inventory_movements SET reason = 'tampered' WHERE id = :id",
                {"id": movement_id},
            ),
            (
                "DELETE FROM public.inventory_movements WHERE id = :id",
                {"id": movement_id},
            ),
            ("TRUNCATE TABLE public.inventory_movements", None),
            (
                "UPDATE public.idempotency_records SET response_status = 200 WHERE id = :id",
                {"id": idem_id},
            ),
            ("DELETE FROM public.idempotency_records WHERE id = :id", {"id": idem_id}),
            ("TRUNCATE TABLE public.idempotency_records", None),
        ):
            _assert_insufficient_privilege(runtime_engine, stmt, params)

        assert _append_only_snapshot() == before_append_only
    finally:
        # Cleanup strictly via owner role (pg_engine)
        with Session(pg_engine) as cleanup:
            if user_ids:
                cleanup.execute(
                    delete(IdempotencyRecord).where(
                        IdempotencyRecord.actor_id.in_(user_ids)
                    )
                )
            if res_ids:
                cleanup.execute(
                    delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(MaintenanceRecord).where(MaintenanceRecord.resource_id.in_(res_ids))
                )
                cleanup.execute(delete(DamageReport).where(DamageReport.resource_id.in_(res_ids)))
                cleanup.execute(
                    delete(ResourceReturn).where(ResourceReturn.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
                )
            if asset_ids:
                bk_subq = select(MachineBooking.id).where(MachineBooking.asset_id.in_(asset_ids))
                cleanup.execute(delete(BookingEvent).where(BookingEvent.booking_id.in_(bk_subq)))
                cleanup.execute(
                    delete(MachineBooking).where(MachineBooking.asset_id.in_(asset_ids))
                )
            if req_ids:
                cleanup.execute(delete(RequestReview).where(RequestReview.request_id.in_(req_ids)))
                cleanup.execute(
                    delete(ResourceRequestItem).where(ResourceRequestItem.request_id.in_(req_ids))
                )
                cleanup.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            if proj_ids:
                cleanup.execute(delete(ProjectMember).where(ProjectMember.project_id.in_(proj_ids)))
                cleanup.execute(delete(Project).where(Project.id.in_(proj_ids)))
            if user_ids:
                cleanup.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            if asset_ids:
                cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
            if res_ids:
                cleanup.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            if cat_ids:
                cleanup.execute(delete(Category).where(Category.id.in_(cat_ids)))
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
