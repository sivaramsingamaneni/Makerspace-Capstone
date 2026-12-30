"""End-to-end PostgreSQL tests for Phase 7.4.5 Bookings, Damage & Maintenance APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    OPERATIONS_PERMISSIONS,
    PERM_BOOKINGS_CREATE,
    PERM_DAMAGE_REPORT,
)
from app.core.rate_limit import login_rate_limiter
from app.main import create_app
from app.models import (
    AuditLog,
    BookingEvent,
    BookingExtension,
    Category,
    DamageReport,
    InventoryMovement,
    MachineBooking,
    MaintenanceRecord,
    Notification,
    Permission,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.bookings import BookingService
from app.services.errors import ConflictError
from conftest import make_asset, make_category, make_resource, make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture(scope="module")
def rt_engine() -> Generator[Engine, None, None]:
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


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Generator[None, None, None]:
    login_rate_limiter.reset()
    yield
    login_rate_limiter.reset()


def _make_client(rt_engine: Engine) -> TestClient:
    app = create_app()
    session_factory = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(_env_file=None, environment="development")

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    return TestClient(app)


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text
    return {
        "Origin": "http://localhost:5173",
        "X-CSRF-Token": str(resp.json()["csrf_token"]),
    }


def test_bookings_damage_maintenance_end_to_end_and_concurrency(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    from app.core.security import hash_password

    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []

    try:
        with Session(rt_engine) as setup:
            student = User(
                email=f"ops-student-{suffix}@example.com",
                full_name="Ops Student",
                password_hash=hash_password(password),
                is_active=True,
            )
            outsider = User(
                email=f"ops-outsider-{suffix}@example.com",
                full_name="Ops Outsider",
                password_hash=hash_password(password),
                is_active=True,
            )
            staff = User(
                email=f"ops-staff-{suffix}@example.com",
                full_name="Ops Staff",
                password_hash=hash_password(password),
                is_active=True,
            )
            student_role = Role(name=f"ops_student_{suffix}")
            staff_role = Role(name=f"ops_staff_{suffix}")
            setup.add_all([student, outsider, staff, student_role, staff_role])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in OPERATIONS_PERMISSIONS:
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            for code in (PERM_BOOKINGS_CREATE, PERM_DAMAGE_REPORT):
                setup.add(RolePermission(role_id=student_role.id, permission_id=perm_map[code].id))
            for code in OPERATIONS_PERMISSIONS:
                setup.add(RolePermission(role_id=staff_role.id, permission_id=perm_map[code].id))

            setup.add_all(
                [
                    UserRole(user_id=student.id, role_id=student_role.id),
                    UserRole(user_id=outsider.id, role_id=student_role.id),
                    UserRole(user_id=staff.id, role_id=staff_role.id),
                ]
            )

            cat = make_category(setup)
            machine = make_resource(setup, cat, resource_type="asset", usage_mode="onsite_only")
            asset = make_asset(setup, machine, is_bookable=True, status="available")
            asset.max_booking_duration_minutes = 180
            asset.notes = "internal-secret-note"
            non_bookable_asset = make_asset(setup, machine, is_bookable=False, status="available")
            maint_asset = make_asset(setup, machine, is_bookable=True, status="maintenance")
            inactive_machine = make_resource(
                setup, cat, resource_type="asset", usage_mode="onsite_only"
            )
            inactive_machine.is_active = False
            inactive_asset = make_asset(
                setup, inactive_machine, is_bookable=True, status="available"
            )
            no_perm_user = User(
                email=f"ops-noperm-{suffix}@example.com",
                full_name="No Perm User",
                password_hash=hash_password(password),
                is_active=True,
            )
            setup.add(no_perm_user)
            setup.flush()
            setup.commit()

            student_id, outsider_id, staff_id, no_perm_id = (
                student.id,
                outsider.id,
                staff.id,
                no_perm_user.id,
            )
            machine_id, asset_id = machine.id, asset.id
            user_ids = [student_id, outsider_id, staff_id, no_perm_id]
            role_ids = [student_role.id, staff_role.id]
            cat_ids = [cat.id]
            res_ids = [machine_id, inactive_machine.id]
            asset_ids = [asset_id, non_bookable_asset.id, maint_asset.id, inactive_asset.id]

        student_client = _make_client(rt_engine)
        student_headers = _login(student_client, f"ops-student-{suffix}@example.com", password)

        outsider_client = _make_client(rt_engine)
        outsider_headers = _login(outsider_client, f"ops-outsider-{suffix}@example.com", password)

        staff_client = _make_client(rt_engine)
        staff_headers = _login(staff_client, f"ops-staff-{suffix}@example.com", password)

        no_perm_client = _make_client(rt_engine)
        _login(no_perm_client, f"ops-noperm-{suffix}@example.com", password)

        # 0. Narrow bookable-assets endpoint: allowed for bookings.create (without inventory.read),
        # denied without bookings.create, excludes inactive/non-bookable/maintenance assets & notes
        assert no_perm_client.get("/api/v1/bookings/bookable-assets").status_code == 403
        r_ba = student_client.get("/api/v1/bookings/bookable-assets")
        assert r_ba.status_code == 200, r_ba.text
        assert r_ba.json()["total"] == 1
        ba_item = r_ba.json()["items"][0]
        assert ba_item["id"] == str(asset_id)
        assert ba_item["max_booking_duration_minutes"] == 180
        assert "internal-secret-note" not in r_ba.text
        assert "serial_number" not in ba_item
        assert "on_hand_qty" not in ba_item

        # 1. Student creates booking -> pending
        s1, e1 = base, base + timedelta(hours=2)
        r_bk = student_client.post(
            "/api/v1/bookings",
            json={
                "asset_id": str(asset_id),
                "start_time": s1.isoformat(),
                "end_time": e1.isoformat(),
                "purpose": "Laser cut enclosure",
            },
            headers=student_headers,
        )
        assert r_bk.status_code == 201, r_bk.text
        bk_id = r_bk.json()["id"]

        # Outsider cannot view or cancel student's booking
        assert outsider_client.get(f"/api/v1/bookings/{bk_id}").status_code == 403
        assert (
            outsider_client.post(
                f"/api/v1/bookings/{bk_id}/cancel",
                json={},
                headers=outsider_headers,
            ).status_code
            == 403
        )
        # Student cannot approve own booking
        assert (
            student_client.post(
                f"/api/v1/bookings/{bk_id}/approve",
                json={},
                headers=student_headers,
            ).status_code
            == 403
        )

        # 2. Staff approves booking -> appears in availability busy_windows
        r_app = staff_client.post(
            f"/api/v1/bookings/{bk_id}/approve",
            json={"comment": "Approved"},
            headers=staff_headers,
        )
        assert r_app.status_code == 200, r_app.text
        avail = student_client.get(
            "/api/v1/bookings/availability",
            params={
                "asset_id": str(asset_id),
                "start_time": base.isoformat(),
                "end_time": (base + timedelta(hours=6)).isoformat(),
            },
        )
        assert avail.status_code == 200
        assert len(avail.json()["busy_windows"]) == 1
        assert avail.json()["busy_windows"][0]["source"] == "booking"

        # 3. Extension request + approval
        new_end = base + timedelta(hours=3)
        r_ext = student_client.post(
            f"/api/v1/bookings/{bk_id}/extensions",
            json={"requested_end_time": new_end.isoformat()},
            headers=student_headers,
        )
        assert r_ext.status_code == 201, r_ext.text
        ext_id = r_ext.json()["id"]
        assert (
            staff_client.post(
                f"/api/v1/bookings/extensions/{ext_id}/review",
                json={"approve": True, "comment": "Extra hour ok"},
                headers=staff_headers,
            ).status_code
            == 200
        )

        # 4. Maintenance overlapping approved booking is rejected (409)
        assert (
            staff_client.post(
                "/api/v1/maintenance",
                json={
                    "resource_id": str(machine_id),
                    "asset_id": str(asset_id),
                    "maintenance_type": "preventive",
                    "description": "Conflicting calibration",
                    "scheduled_start": (base + timedelta(hours=1)).isoformat(),
                    "scheduled_end": (base + timedelta(hours=2)).isoformat(),
                },
                headers=staff_headers,
            ).status_code
            == 409
        )

        # 5. Check-in and check-out
        assert (
            staff_client.post(
                f"/api/v1/bookings/{bk_id}/check-in",
                headers=staff_headers,
            ).status_code
            == 200
        )
        # Invalid no-show on checked_in booking -> 409
        assert (
            staff_client.post(
                f"/api/v1/bookings/{bk_id}/no-show",
                json={},
                headers=staff_headers,
            ).status_code
            == 409
        )
        r_out = staff_client.post(
            f"/api/v1/bookings/{bk_id}/check-out",
            headers=staff_headers,
        )
        assert r_out.status_code == 200
        assert r_out.json()["status"] == "completed"

        # 6. Concurrent overlapping booking approvals -> EXACTLY ONE succeeds, one 409
        slot_s, slot_e = base + timedelta(hours=5), base + timedelta(hours=6)
        b1 = student_client.post(
            "/api/v1/bookings",
            json={
                "asset_id": str(asset_id),
                "start_time": slot_s.isoformat(),
                "end_time": slot_e.isoformat(),
            },
            headers=student_headers,
        ).json()["id"]
        b2 = outsider_client.post(
            "/api/v1/bookings",
            json={
                "asset_id": str(asset_id),
                "start_time": slot_s.isoformat(),
                "end_time": slot_e.isoformat(),
            },
            headers=outsider_headers,
        ).json()["id"]

        def _approve_bk(bid):
            with Session(rt_engine) as s:
                try:
                    BookingService.approve_booking(s, booking_id=bid, reviewer_id=staff_id)
                    s.commit()
                    return "approved"
                except ConflictError:
                    s.rollback()
                    return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_approve_bk, b1)
            f2 = pool.submit(_approve_bk, b2)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["approved", "conflict"]

        # 7. Damage report -> linked maintenance -> failed inspection keeps asset unavailable
        # -> unresolved damage blocks premature restoration -> resolving damage restores asset
        r_dmg = student_client.post(
            "/api/v1/damage-reports",
            json={
                "resource_id": str(machine_id),
                "asset_id": str(asset_id),
                "severity": "medium",
                "description": "Lens smudge and minor crack",
            },
            headers=student_headers,
        )
        assert r_dmg.status_code == 201, r_dmg.text
        dmg_id = r_dmg.json()["id"]

        assert (
            staff_client.patch(
                f"/api/v1/damage-reports/{dmg_id}/status",
                json={"status": "investigating"},
                headers=staff_headers,
            ).status_code
            == 200
        )

        ms, me = base + timedelta(hours=8), base + timedelta(hours=9)
        r_maint = staff_client.post(
            "/api/v1/maintenance",
            json={
                "resource_id": str(machine_id),
                "asset_id": str(asset_id),
                "damage_report_id": dmg_id,
                "maintenance_type": "corrective",
                "description": "Replace lens",
                "scheduled_start": ms.isoformat(),
                "scheduled_end": me.isoformat(),
            },
            headers=staff_headers,
        )
        assert r_maint.status_code == 201, r_maint.text
        maint_id = r_maint.json()["id"]

        assert (
            staff_client.patch(
                f"/api/v1/maintenance/{maint_id}/status",
                json={"status": "in_progress"},
                headers=staff_headers,
            ).status_code
            == 200
        )
        # Failed inspection must NOT restore asset to available
        r_comp_fail = staff_client.post(
            f"/api/v1/maintenance/{maint_id}/complete",
            json={
                "actual_start": ms.isoformat(),
                "actual_end": me.isoformat(),
                "completion_notes": "Lens still misaligned",
                "inspection_outcome": "failed",
                "inspected_at": (me + timedelta(minutes=10)).isoformat(),
            },
            headers=staff_headers,
        )
        assert r_comp_fail.status_code == 200
        with Session(rt_engine) as chk:
            assert chk.execute(
                select(ResourceAsset.status).where(ResourceAsset.id == asset_id)
            ).scalar_one() == "maintenance"

        # Resolving damage with restore_asset_if_clear=True restores asset to available
        r_res = staff_client.post(
            f"/api/v1/damage-reports/{dmg_id}/resolve",
            json={
                "status": "resolved",
                "resolution_notes": "Lens replaced and verified",
                "restore_asset_if_clear": True,
            },
            headers=staff_headers,
        )
        assert r_res.status_code == 200
        with Session(rt_engine) as chk:
            assert chk.execute(
                select(ResourceAsset.status).where(ResourceAsset.id == asset_id)
            ).scalar_one() == "available"
    finally:
        with Session(pg_engine) as cleanup:
            if res_ids:
                cleanup.execute(
                    delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(MaintenanceRecord).where(MaintenanceRecord.resource_id.in_(res_ids))
                )
                cleanup.execute(delete(DamageReport).where(DamageReport.resource_id.in_(res_ids)))
            if asset_ids:
                bk_subq = select(MachineBooking.id).where(MachineBooking.asset_id.in_(asset_ids))
                cleanup.execute(delete(BookingEvent).where(BookingEvent.booking_id.in_(bk_subq)))
                cleanup.execute(
                    delete(BookingExtension).where(BookingExtension.booking_id.in_(bk_subq))
                )
                cleanup.execute(
                    delete(MachineBooking).where(MachineBooking.asset_id.in_(asset_ids))
                )
                cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
            if res_ids:
                cleanup.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            if cat_ids:
                cleanup.execute(delete(Category).where(Category.id.in_(cat_ids)))
            if user_ids:
                cleanup.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                cleanup.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
                cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            if role_ids:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()


def _ops_snapshot(
    pg_engine: Engine,
    resource_id: uuid.UUID,
    asset_id: uuid.UUID,
) -> tuple:
    from sqlalchemy import inspect as sa_inspect

    with Session(pg_engine) as db:
        res = db.get(Resource, resource_id)
        assert res is not None
        counters = (
            res.on_hand_qty,
            res.reserved_qty,
            res.allocated_qty,
            res.unavailable_qty,
            int(res.inventory_revision),
            res.is_active,
        )
        asset_cols = [
            getattr(ResourceAsset, attr.key) for attr in sa_inspect(ResourceAsset).column_attrs
        ]
        asset_row = tuple(
            db.execute(select(*asset_cols).where(ResourceAsset.id == asset_id)).one()
        )
        mv_cols = [
            getattr(InventoryMovement, attr.key)
            for attr in sa_inspect(InventoryMovement).column_attrs
        ]
        mvs = tuple(
            db.execute(
                select(*mv_cols)
                .where(InventoryMovement.resource_id == resource_id)
                .order_by(InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
            ).all()
        )
        audits = tuple(
            db.execute(
                select(
                    AuditLog.id,
                    AuditLog.actor_id,
                    AuditLog.action,
                    AuditLog.entity_type,
                    AuditLog.entity_id,
                    AuditLog.before_data,
                    AuditLog.after_data,
                    AuditLog.reason,
                )
                .where(~AuditLog.action.startswith("auth."))
                .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        return (counters, asset_row, mvs, audits)


def _ops_setup_staff(
    pg_engine: Engine, suffix: str, password: str
) -> tuple[uuid.UUID, uuid.UUID, list[uuid.UUID], list[uuid.UUID], str]:
    from app.core.security import hash_password

    email = f"lb1-ops-{suffix}@example.com"
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []
    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in OPERATIONS_PERMISSIONS:
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p
        role = Role(name=f"lb1_ops_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        for code in OPERATIONS_PERMISSIONS:
            db.add(RolePermission(role_id=role.id, permission_id=perm_map[code].id))
        staff = User(
            email=email,
            full_name="LB1 Ops Staff",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(staff)
        db.flush()
        db.add(UserRole(user_id=staff.id, role_id=role.id))
        db.commit()
        return staff.id, role.id, role_ids, created_perm_ids, email


def _ops_cleanup(
    pg_engine: Engine,
    *,
    res_ids: list[uuid.UUID],
    asset_ids: list[uuid.UUID],
    cat_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
    role_ids: list[uuid.UUID],
    created_perm_ids: list[uuid.UUID],
) -> None:
    with Session(pg_engine) as cl:
        if res_ids:
            cl.execute(
                delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids))
            )
            cl.execute(
                delete(MaintenanceRecord).where(MaintenanceRecord.resource_id.in_(res_ids))
            )
            cl.execute(delete(DamageReport).where(DamageReport.resource_id.in_(res_ids)))
            cl.execute(
                delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
            )
        if asset_ids:
            bk_subq = select(MachineBooking.id).where(MachineBooking.asset_id.in_(asset_ids))
            cl.execute(delete(BookingEvent).where(BookingEvent.booking_id.in_(bk_subq)))
            cl.execute(delete(BookingExtension).where(BookingExtension.booking_id.in_(bk_subq)))
            cl.execute(delete(MachineBooking).where(MachineBooking.asset_id.in_(asset_ids)))
            cl.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
        if res_ids:
            cl.execute(delete(Resource).where(Resource.id.in_(res_ids)))
        if cat_ids:
            cl.execute(delete(Category).where(Category.id.in_(cat_ids)))
        if user_ids:
            cl.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
        if role_ids:
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
        if created_perm_ids:
            cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
        if user_ids:
            cl.execute(delete(User).where(User.id.in_(user_ids)))
        cl.commit()


def _seed_mv(
    db: Session,
    *,
    resource: Resource,
    asset_id: uuid.UUID | None,
    movement_type: str,
    actor_id: uuid.UUID,
    unavail_before: int,
    unavail_after: int,
    reason: str,
    oh_before: int = 2,
    oh_after: int = 2,
    alloc_before: int = 0,
    alloc_after: int = 0,
) -> InventoryMovement:
    mv = InventoryMovement(
        resource_id=resource.id,
        resource_type=resource.resource_type,
        asset_id=asset_id,
        movement_type=movement_type,
        quantity=Decimal(1),
        on_hand_before=Decimal(oh_before),
        on_hand_after=Decimal(oh_after),
        reserved_before=Decimal(0),
        reserved_after=Decimal(0),
        allocated_before=Decimal(alloc_before),
        allocated_after=Decimal(alloc_after),
        unavailable_before=Decimal(unavail_before),
        unavailable_after=Decimal(unavail_after),
        actor_id=actor_id,
        reason=reason,
    )
    db.add(mv)
    db.flush()
    return mv


_DAMAGE_RESP_KEYS = {
    "id",
    "resource_id",
    "resource_type",
    "asset_id",
    "allocation_id",
    "return_id",
    "reported_by",
    "quantity_affected",
    "severity",
    "status",
    "description",
    "reported_at",
    "resolved_by",
    "resolved_at",
    "resolution_notes",
    "updated_at",
}

_MAINT_RESP_KEYS = {
    "id",
    "resource_id",
    "resource_type",
    "asset_id",
    "damage_report_id",
    "created_by",
    "assigned_to",
    "maintenance_type",
    "status",
    "quantity_affected",
    "description",
    "scheduled_start",
    "scheduled_end",
    "actual_start",
    "actual_end",
    "completion_notes",
    "inspection_outcome",
    "inspected_by",
    "inspected_at",
    "inspection_notes",
    "created_at",
    "updated_at",
}


def test_phase_4_8_3l_b1_restoration_eligibility_and_closure(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-B.1 PostgreSQL acceptance for authorized restoration eligibility."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, _role_id, role_ids, created_perm_ids, email = _ops_setup_staff(
        pg_engine, f"elig-{suffix}", password
    )
    user_ids = [staff_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    def _seed_case(
        db: Session,
        cat: Category,
        *,
        rtype: str = "reusable_tool",
        is_active: bool = True,
        asset_status: str = "damaged",
        asset_condition: str = "damaged",
        workflow: str = "damage",
        alloc_status: str | None = None,
        sibling_damage: bool = False,
        sibling_maint: bool = False,
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        res = make_resource(db, cat, resource_type=rtype, usage_mode="take_away", on_hand_qty=Decimal(2))
        res.is_active = is_active
        db.flush()
        a = make_asset(db, res, status=asset_status, condition=asset_condition, is_bookable=False)
        res_ids.append(res.id)
        asset_ids.append(a.id)
        if alloc_status is not None:
            db.add(
                ResourceAllocation(
                    allocation_source="direct_staff",
                    resource_id=res.id,
                    resource_type=rtype,
                    usage_mode="take_away",
                    asset_id=a.id,
                    allocated_by=staff_id,
                    allocated_to=staff_id,
                    allocated_qty=Decimal(1),
                    status=alloc_status,
                    notes=f"Seeded {alloc_status}",
                )
            )
        if sibling_damage:
            db.add(
                DamageReport(
                    resource_id=res.id,
                    resource_type=rtype,
                    asset_id=a.id,
                    reported_by=staff_id,
                    severity="low",
                    status="investigating",
                    description="Sibling damage",
                    reported_at=now - timedelta(hours=2),
                )
            )
        if sibling_maint:
            db.add(
                MaintenanceRecord(
                    resource_id=res.id,
                    resource_type=rtype,
                    asset_id=a.id,
                    created_by=staff_id,
                    maintenance_type="corrective",
                    status="in_progress",
                    description="Sibling maint",
                    scheduled_start=now + timedelta(hours=1),
                    scheduled_end=now + timedelta(hours=2),
                )
            )
        if workflow == "damage":
            wf = DamageReport(
                resource_id=res.id,
                resource_type=rtype,
                asset_id=a.id,
                reported_by=staff_id,
                severity="medium",
                status="open",
                description="Target damage",
                reported_at=now - timedelta(hours=2),
            )
        else:
            wf = MaintenanceRecord(
                resource_id=res.id,
                resource_type=rtype,
                asset_id=a.id,
                created_by=staff_id,
                maintenance_type="corrective",
                status="planned",
                description="Target maint",
                scheduled_start=now - timedelta(hours=1),
                scheduled_end=now + timedelta(hours=1),
            )
        db.add(wf)
        db.flush()
        return res.id, a.id, wf.id

    try:
        client = _make_client(rt_engine)
        headers = _login(client, email, password)

        def _complete(workflow: str, wf_id: uuid.UUID, **kwargs):
            if workflow == "damage":
                body = {
                    "status": kwargs.get("status", "resolved"),
                    "resolution_notes": "Done",
                    "restore_asset_if_clear": kwargs.get("restore", True),
                }
                if "cond" in kwargs:
                    body["restored_condition"] = kwargs["cond"]
                return client.post(
                    f"/api/v1/damage-reports/{wf_id}/resolve", json=body, headers=headers
                )
            body = {
                "actual_start": (now - timedelta(minutes=30)).isoformat(),
                "actual_end": (now - timedelta(minutes=10)).isoformat(),
                "completion_notes": "Inspected",
                "inspection_outcome": kwargs.get("outcome", "passed"),
                "inspected_at": now.isoformat(),
            }
            if "cond" in kwargs:
                body["restored_condition"] = kwargs["cond"]
            return client.post(
                f"/api/v1/maintenance/{wf_id}/complete", json=body, headers=headers
            )

        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            cases: dict[str, tuple[str, uuid.UUID, uuid.UUID, uuid.UUID]] = {}
            for wf in ("damage", "maintenance"):
                cases[f"{wf}_invalid_cond"] = (wf, *_seed_case(db, cat, workflow=wf))
                cases[f"{wf}_unsafe_no_cond"] = (wf, *_seed_case(db, cat, workflow=wf))
                cases[f"{wf}_explicit_cond"] = (
                    wf,
                    *_seed_case(
                        db, cat, workflow=wf, rtype="asset" if wf == "damage" else "reusable_tool"
                    ),
                )
                cases[f"{wf}_inactive_parent"] = (
                    wf,
                    *_seed_case(db, cat, workflow=wf, is_active=False, asset_condition="good"),
                )
                cases[f"{wf}_active_alloc"] = (
                    wf,
                    *_seed_case(db, cat, workflow=wf, asset_condition="good", alloc_status="active"),
                )
                cases[f"{wf}_partial_alloc"] = (
                    wf,
                    *_seed_case(
                        db,
                        cat,
                        workflow=wf,
                        asset_condition="good",
                        alloc_status="partially_returned",
                    ),
                )
                cases[f"{wf}_closed_alloc"] = (
                    wf,
                    *_seed_case(
                        db, cat, workflow=wf, asset_condition="good", alloc_status="returned"
                    ),
                )
                cases[f"{wf}_sib_dmg"] = (
                    wf,
                    *_seed_case(db, cat, workflow=wf, asset_condition="good", sibling_damage=True),
                )
                cases[f"{wf}_sib_maint"] = (
                    wf,
                    *_seed_case(db, cat, workflow=wf, asset_condition="good", sibling_maint=True),
                )
                for bad_st in ("allocated", "reserved", "lost", "retired"):
                    cases[f"{wf}_st_{bad_st}"] = (
                        wf,
                        *_seed_case(
                            db,
                            cat,
                            workflow=wf,
                            asset_status=bad_st,
                            asset_condition="damaged",
                        ),
                    )
                cases[f"{wf}_no_restore"] = (
                    wf,
                    *_seed_case(db, cat, workflow=wf, asset_condition="good"),
                )
            cases["damage_written_off"] = (
                "damage",
                *_seed_case(db, cat, workflow="damage", asset_condition="good"),
            )
            cases["maint_cond_hold"] = (
                "maintenance",
                *_seed_case(db, cat, workflow="maintenance", asset_condition="good"),
            )
            db.commit()

        # Invalid restored_condition rejected with 422 before mutation.
        for wf in ("damage", "maintenance"):
            _, rid, aid, wid = cases[f"{wf}_invalid_cond"]
            before = _ops_snapshot(pg_engine, rid, aid)
            r = _complete(wf, wid, cond="damaged")
            assert r.status_code == 422, r.text
            assert _ops_snapshot(pg_engine, rid, aid) == before

        # Unsafe condition without explicit restored_condition closes workflow without restoring.
        for wf in ("damage", "maintenance"):
            _, rid, aid, wid = cases[f"{wf}_unsafe_no_cond"]
            r = _complete(wf, wid)
            assert r.status_code == 200, r.text
            assert set(r.json()) == (_DAMAGE_RESP_KEYS if wf == "damage" else _MAINT_RESP_KEYS)
            with Session(pg_engine) as chk:
                a = chk.get(ResourceAsset, aid)
                assert (a.status, a.condition) == ("damaged", "damaged")

        # Explicit valid condition, inactive parent, and closed allocation restore cleanly.
        for suffix_key, cond in (
            ("explicit_cond", "fair"),
            ("inactive_parent", "good"),
            ("closed_alloc", "good"),
        ):
            for wf in ("damage", "maintenance"):
                _, rid, aid, wid = cases[f"{wf}_{suffix_key}"]
                r = _complete(wf, wid, cond=cond)
                assert r.status_code == 200, r.text
                with Session(pg_engine) as chk:
                    a = chk.get(ResourceAsset, aid)
                    assert (a.status, a.condition) == ("available", cond)

        # Open/partial allocations, siblings, ineligible source states, terminal states block restore.
        for key_suffix, exp_status in (
            ("active_alloc", "damaged"),
            ("partial_alloc", "damaged"),
            ("sib_dmg", "damaged"),
            ("sib_maint", "damaged"),
            ("st_allocated", "allocated"),
            ("st_reserved", "reserved"),
            ("st_lost", "lost"),
            ("st_retired", "retired"),
        ):
            for wf in ("damage", "maintenance"):
                _, rid, aid, wid = cases[f"{wf}_{key_suffix}"]
                r = _complete(wf, wid, cond="new")
                assert r.status_code == 200, r.text
                with Session(pg_engine) as chk:
                    a = chk.get(ResourceAsset, aid)
                    assert a.status == exp_status
                    if exp_status in ("lost", "retired", "allocated", "reserved"):
                        assert a.condition == "damaged"

        # Closure without restore: restore_asset_if_clear=False, written_off, failed, conditional_hold.
        for label, opts in (
            ("damage_no_restore", {"restore": False, "cond": "good"}),
            ("damage_written_off", {"status": "written_off", "restore": True, "cond": "good"}),
            ("maintenance_no_restore", {"outcome": "failed", "cond": "good"}),
            ("maint_cond_hold", {"outcome": "conditional_hold", "cond": "good"}),
        ):
            wf, rid, aid, wid = cases[label]
            r = _complete(wf, wid, **opts)
            assert r.status_code == 200, r.text
            with Session(pg_engine) as chk:
                a = chk.get(ResourceAsset, aid)
                assert a.status == "damaged"
                assert a.condition == "good"
    finally:
        _ops_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b1_real_ledger_attribution_a_to_l(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-B.1 real PostgreSQL NUMERIC(14,3) ledger attribution matrix (A-L & Task 8)."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, _role_id, role_ids, created_perm_ids, email = _ops_setup_staff(
        pg_engine, f"ledg-{suffix}", password
    )
    user_ids = [staff_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        client = _make_client(rt_engine)
        headers = _login(client, email, password)

        def _make_target(
            rtype: str,
            *,
            on_hand: int = 3,
            unavail: int = 1,
            asset_status: str = "damaged",
            asset_cond: str = "damaged",
            extra_assets: int = 0,
            workflow: str = "damage",
        ) -> tuple[uuid.UUID, uuid.UUID, list[uuid.UUID], uuid.UUID]:
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db,
                    cat,
                    resource_type=rtype,
                    usage_mode="take_away",
                    on_hand_qty=Decimal(on_hand),
                    unavailable_qty=Decimal(unavail),
                )
                res.inventory_revision = 5
                db.flush()
                target = make_asset(
                    db, res, status=asset_status, condition=asset_cond, is_bookable=False
                )
                extras = [
                    make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
                    for _ in range(extra_assets)
                ]
                if workflow == "damage":
                    wf = DamageReport(
                        resource_id=res.id,
                        resource_type=rtype,
                        asset_id=target.id,
                        reported_by=staff_id,
                        severity="medium",
                        status="open",
                        description="Ledger test damage",
                        reported_at=now - timedelta(hours=2),
                    )
                else:
                    wf = MaintenanceRecord(
                        resource_id=res.id,
                        resource_type=rtype,
                        asset_id=target.id,
                        created_by=staff_id,
                        maintenance_type="corrective",
                        status="planned",
                        description="Ledger test maint",
                        scheduled_start=now - timedelta(hours=1),
                        scheduled_end=now + timedelta(hours=1),
                    )
                db.add(wf)
                db.commit()
                res_ids.append(res.id)
                asset_ids.append(target.id)
                asset_ids.extend(e.id for e in extras)
                return res.id, target.id, [e.id for e in extras], wf.id

        def _exec(workflow: str, wf_id: uuid.UUID):
            if workflow == "damage":
                return client.post(
                    f"/api/v1/damage-reports/{wf_id}/resolve",
                    json={
                        "status": "resolved",
                        "resolution_notes": "Ledger check",
                        "restore_asset_if_clear": True,
                        "restored_condition": "good",
                    },
                    headers=headers,
                )
            return client.post(
                f"/api/v1/maintenance/{wf_id}/complete",
                json={
                    "actual_start": (now - timedelta(minutes=30)).isoformat(),
                    "actual_end": (now - timedelta(minutes=10)).isoformat(),
                    "completion_notes": "Ledger check",
                    "inspection_outcome": "passed",
                    "inspected_at": now.isoformat(),
                    "restored_condition": "good",
                },
                headers=headers,
            )

        def _check_audit_restored(entity_id: uuid.UUID, expected: bool) -> None:
            with Session(pg_engine) as chk:
                row = chk.execute(
                    select(AuditLog.after_data)
                    .where(
                        AuditLog.entity_id == entity_id,
                        AuditLog.action.in_(("damage_report.resolved", "maintenance.completed")),
                    )
                    .order_by(AuditLog.created_at.desc())
                ).scalar_one()
                assert row["asset_restored"] is expected

        # A. No outstanding hold -> status-only restore, no movement, no revision bump.
        for wf, rtype in (("damage", "asset"), ("maintenance", "reusable_tool")):
            rid, aid, _, wid = _make_target(rtype, unavail=1, workflow=wf)
            before = _ops_snapshot(pg_engine, rid, aid)
            resp = _exec(wf, wid)
            assert resp.status_code == 200, resp.text
            after = _ops_snapshot(pg_engine, rid, aid)
            assert after[0] == before[0]  # counters & rev unchanged
            assert len(after[2]) == len(before[2])
            assert after[1][6] == "available"
            _check_audit_restored(wid, True)

        # B. Single backed hold -> 1 maintenance_complete release, rev+1, repeat completion 409.
        for wf, rtype in (("damage", "reusable_tool"), ("maintenance", "asset")):
            rid, aid, _, wid = _make_target(rtype, unavail=1, workflow=wf)
            with Session(pg_engine) as db:
                _seed_mv(
                    db,
                    resource=db.get(Resource, rid),
                    asset_id=aid,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Damaged return",
                    oh_before=1,
                    oh_after=2,
                    alloc_before=1,
                    alloc_after=0,
                )
                db.commit()
            before = _ops_snapshot(pg_engine, rid, aid)
            resp = _exec(wf, wid)
            assert resp.status_code == 200, resp.text
            after = _ops_snapshot(pg_engine, rid, aid)
            assert after[0] == (Decimal(3), Decimal(0), Decimal(0), Decimal(0), 6, True)
            assert len(after[2]) == len(before[2]) + 1
            rel = after[2][-1]
            assert rel[3] == aid
            assert rel[4] == "maintenance_complete"
            assert rel[13] - rel[12] == Decimal(-1)
            assert rel[16] == ("damage_report" if wf == "damage" else "maintenance_record")
            assert rel[17] == wid
            assert after[1][6] == "available"
            _check_audit_restored(wid, True)
            # Duplicate release prevention: repeat call returns 409.
            assert _exec(wf, wid).status_code == 409
            assert _ops_snapshot(pg_engine, rid, aid) == after

        # C. Previously released hold (+1, -1) -> status-only, no second release.
        rid, aid, _, wid = _make_target("asset", unavail=1, workflow="damage")
        with Session(pg_engine) as db:
            r_obj = db.get(Resource, rid)
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=aid,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Cycle 1 hold",
            )
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=aid,
                movement_type="maintenance_complete",
                actor_id=staff_id,
                unavail_before=1,
                unavail_after=0,
                reason="Cycle 1 release",
            )
            db.commit()
        before_c = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("damage", wid).status_code == 200
        after_c = _ops_snapshot(pg_engine, rid, aid)
        assert after_c[0] == before_c[0]
        assert len(after_c[2]) == len(before_c[2])
        assert after_c[1][6] == "available"

        # D. Repeated cycles (+1,-1,+1 releases 1; +1,-1,+1,-1 releases 0).
        for odd_cycle, expect_delta in ((True, -1), (False, 0)):
            rid, aid, _, wid = _make_target("reusable_tool", unavail=1, workflow="maintenance")
            with Session(pg_engine) as db:
                r_obj = db.get(Resource, rid)
                steps = [(0, 1), (1, 0), (0, 1)] if odd_cycle else [(0, 1), (1, 0), (0, 1), (1, 0)]
                for ub, ua in steps:
                    _seed_mv(
                        db,
                        resource=r_obj,
                        asset_id=aid,
                        movement_type="damage_mark_unavailable" if ua > ub else "maintenance_complete",
                        actor_id=staff_id,
                        unavail_before=ub,
                        unavail_after=ua,
                        reason="Cycle step",
                    )
                db.commit()
            before_d = _ops_snapshot(pg_engine, rid, aid)
            assert _exec("maintenance", wid).status_code == 200
            after_d = _ops_snapshot(pg_engine, rid, aid)
            assert after_d[0][3] == Decimal(1 + expect_delta)
            assert after_d[0][4] == 5 + (1 if expect_delta else 0)
            assert len(after_d[2]) == len(before_d[2]) + (1 if expect_delta else 0)

        # E. Overlapping damage + maintenance (both closure orders release exactly once on final).
        for first_wf in ("damage", "maintenance"):
            rid, aid, _, first_id = _make_target("asset", unavail=1, workflow=first_wf)
            with Session(pg_engine) as db:
                r_obj = db.get(Resource, rid)
                _seed_mv(
                    db,
                    resource=r_obj,
                    asset_id=aid,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Overlap hold",
                )
                if first_wf == "damage":
                    second_wf = "maintenance"
                    sec = MaintenanceRecord(
                        resource_id=rid,
                        resource_type="asset",
                        asset_id=aid,
                        created_by=staff_id,
                        maintenance_type="corrective",
                        status="planned",
                        description="Second overlap",
                        scheduled_start=now - timedelta(hours=1),
                        scheduled_end=now + timedelta(hours=1),
                    )
                else:
                    second_wf = "damage"
                    sec = DamageReport(
                        resource_id=rid,
                        resource_type="asset",
                        asset_id=aid,
                        reported_by=staff_id,
                        severity="low",
                        status="open",
                        description="Second overlap",
                        reported_at=now - timedelta(hours=2),
                    )
                db.add(sec)
                db.commit()
                second_id = sec.id
            b_e = _ops_snapshot(pg_engine, rid, aid)
            assert _exec(first_wf, first_id).status_code == 200
            mid_e = _ops_snapshot(pg_engine, rid, aid)
            assert mid_e[0] == b_e[0]
            assert mid_e[1][6] == "damaged"
            _check_audit_restored(first_id, False)
            assert _exec(second_wf, second_id).status_code == 200
            end_e = _ops_snapshot(pg_engine, rid, aid)
            assert end_e[0][3] == Decimal(0)
            assert end_e[0][4] == 6
            assert len(end_e[2]) == len(b_e[2]) + 1
            assert end_e[1][6] == "available"
            _check_audit_restored(second_id, True)

        # F. Another asset's hold untouched.
        rid, aid, [other_aid], wid = _make_target(
            "asset", unavail=1, extra_assets=1, workflow="damage"
        )
        with Session(pg_engine) as db:
            _seed_mv(
                db,
                resource=db.get(Resource, rid),
                asset_id=other_aid,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Other asset hold",
            )
            db.commit()
        before_f = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("damage", wid).status_code == 200
        after_f = _ops_snapshot(pg_engine, rid, aid)
        assert after_f[0] == before_f[0]
        assert len(after_f[2]) == len(before_f[2])
        assert after_f[1][6] == "available"

        # G1. Pooled hold (NULL) with target=0 -> pooled untouched.
        rid, aid, _, wid = _make_target("reusable_tool", unavail=1, workflow="damage")
        with Session(pg_engine) as db:
            _seed_mv(
                db,
                resource=db.get(Resource, rid),
                asset_id=None,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Pooled hold",
            )
            db.commit()
        before_g1 = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("damage", wid).status_code == 200
        after_g1 = _ops_snapshot(pg_engine, rid, aid)
        assert after_g1[0] == before_g1[0]
        assert len(after_g1[2]) == len(before_g1[2])

        # G2. One asset hold + one pooled hold, parent unavail=2 -> release only asset's 1.
        rid, aid, _, wid = _make_target("reusable_tool", unavail=2, workflow="maintenance")
        with Session(pg_engine) as db:
            r_obj = db.get(Resource, rid)
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=None,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Pooled hold",
            )
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=aid,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=1,
                unavail_after=2,
                reason="Asset hold",
            )
            db.commit()
        assert _exec("maintenance", wid).status_code == 200
        after_g2 = _ops_snapshot(pg_engine, rid, aid)
        assert after_g2[0][3] == Decimal(1)
        assert after_g2[0][4] == 6
        assert after_g2[1][6] == "available"

        # H. Insufficient parent backing (held=1, unavail=0) + Task 8 diagnostic visibility.
        rid, aid, _, wid = _make_target("asset", unavail=0, workflow="damage")
        with Session(pg_engine) as db:
            _seed_mv(
                db,
                resource=db.get(Resource, rid),
                asset_id=aid,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Unbacked hold",
            )
            db.commit()
        before_h = _ops_snapshot(pg_engine, rid, aid)
        resp_h = _exec("damage", wid)
        assert resp_h.status_code == 200
        assert set(resp_h.json()) == _DAMAGE_RESP_KEYS
        assert "asset_restored" not in resp_h.json()
        after_h = _ops_snapshot(pg_engine, rid, aid)
        assert after_h[0] == before_h[0]
        assert after_h[1] == before_h[1]
        assert len(after_h[2]) == len(before_h[2])
        _check_audit_restored(wid, False)

        # I1. Negative net hold (-1) -> fail closed + Task 8 check.
        rid, aid, _, wid = _make_target("asset", unavail=1, workflow="maintenance")
        with Session(pg_engine) as db:
            r_obj = db.get(Resource, rid)
            for mv_t, ub, ua in (
                ("damage_mark_unavailable", 0, 1),
                ("maintenance_complete", 1, 0),
                ("maintenance_complete", 1, 0),
            ):
                _seed_mv(
                    db,
                    resource=r_obj,
                    asset_id=aid,
                    movement_type=mv_t,
                    actor_id=staff_id,
                    unavail_before=ub,
                    unavail_after=ua,
                    reason="Negative net",
                )
            db.commit()
        b_i1 = _ops_snapshot(pg_engine, rid, aid)
        r_i1 = _exec("maintenance", wid)
        assert r_i1.status_code == 200
        assert set(r_i1.json()) == _MAINT_RESP_KEYS
        a_i1 = _ops_snapshot(pg_engine, rid, aid)
        assert a_i1[0] == b_i1[0]
        assert a_i1[1] == b_i1[1]
        _check_audit_restored(wid, False)

        # I2. Excess net hold (>1) -> fail closed.
        rid, aid, _, wid = _make_target("reusable_tool", unavail=2, workflow="damage")
        with Session(pg_engine) as db:
            r_obj = db.get(Resource, rid)
            for _ in range(2):
                _seed_mv(
                    db,
                    resource=r_obj,
                    asset_id=aid,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Duplicate hold",
                )
            db.commit()
        b_i2 = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("damage", wid).status_code == 200
        a_i2 = _ops_snapshot(pg_engine, rid, aid)
        assert a_i2[0] == b_i2[0]
        assert a_i2[1] == b_i2[1]
        _check_audit_restored(wid, False)

        # I3. Total positive holds > parent unavail (with and without negative asset C).
        for with_neg_c in (False, True):
            rid, aid, extras, wid = _make_target(
                "asset", unavail=1, extra_assets=2 if with_neg_c else 1, workflow="damage"
            )
            with Session(pg_engine) as db:
                r_obj = db.get(Resource, rid)
                for target_id in (aid, extras[0]):
                    _seed_mv(
                        db,
                        resource=r_obj,
                        asset_id=target_id,
                        movement_type="damage_mark_unavailable",
                        actor_id=staff_id,
                        unavail_before=0,
                        unavail_after=1,
                        reason="Positive hold",
                    )
                if with_neg_c:
                    for mv_t, ub, ua in (
                        ("damage_mark_unavailable", 0, 1),
                        ("maintenance_complete", 1, 0),
                        ("maintenance_complete", 1, 0),
                    ):
                        _seed_mv(
                            db,
                            resource=r_obj,
                            asset_id=extras[1],
                            movement_type=mv_t,
                            actor_id=staff_id,
                            unavail_before=ub,
                            unavail_after=ua,
                            reason="Neg asset C",
                        )
                db.commit()
            b_i3 = _ops_snapshot(pg_engine, rid, aid)
            assert _exec("damage", wid).status_code == 200
            a_i3 = _ops_snapshot(pg_engine, rid, aid)
            assert a_i3[0] == b_i3[0]
            assert a_i3[1] == b_i3[1]
            _check_audit_restored(wid, False)

        # J. Lost / retired asset with historical +1 hold stays terminal and unreleased.
        for term in ("lost", "retired"):
            rid, aid, _, wid = _make_target(
                "asset", unavail=1, asset_status=term, asset_cond="unusable", workflow="damage"
            )
            with Session(pg_engine) as db:
                _seed_mv(
                    db,
                    resource=db.get(Resource, rid),
                    asset_id=aid,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Historical terminal hold",
                )
                db.commit()
            b_j = _ops_snapshot(pg_engine, rid, aid)
            assert _exec("damage", wid).status_code == 200
            a_j = _ops_snapshot(pg_engine, rid, aid)
            assert a_j[0] == b_j[0]
            assert a_j[1] == b_j[1]
            assert a_j[1][6] == term
            assert a_j[1][7] == "unusable"

        # K. Legacy NULL asset_id hold (no guessed release) & NULL release (fails closed).
        rid, aid, _, wid = _make_target("reusable_tool", unavail=1, workflow="damage")
        with Session(pg_engine) as db:
            _seed_mv(
                db,
                resource=db.get(Resource, rid),
                asset_id=None,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Legacy null hold",
            )
            db.commit()
        b_k1 = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("damage", wid).status_code == 200
        a_k1 = _ops_snapshot(pg_engine, rid, aid)
        assert a_k1[0] == b_k1[0]
        assert a_k1[1][6] == "available"

        rid, aid, _, wid = _make_target("reusable_tool", unavail=0, workflow="maintenance")
        with Session(pg_engine) as db:
            r_obj = db.get(Resource, rid)
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=aid,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Asset hold",
            )
            _seed_mv(
                db,
                resource=r_obj,
                asset_id=None,
                movement_type="maintenance_complete",
                actor_id=staff_id,
                unavail_before=1,
                unavail_after=0,
                reason="Legacy null release",
            )
            db.commit()
        b_k2 = _ops_snapshot(pg_engine, rid, aid)
        assert _exec("maintenance", wid).status_code == 200
        a_k2 = _ops_snapshot(pg_engine, rid, aid)
        assert a_k2[0] == b_k2[0]
        assert a_k2[1] == b_k2[1]

        # L. Pre-policy movement types (maintenance_start / admin_correction) summed cleanly.
        rid, aid, _, wid = _make_target("asset", unavail=1, workflow="damage")
        with Session(pg_engine) as db:
            _seed_mv(
                db,
                resource=db.get(Resource, rid),
                asset_id=aid,
                movement_type="maintenance_start",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Pre-policy start",
            )
            db.commit()
        assert _exec("damage", wid).status_code == 200
        a_l = _ops_snapshot(pg_engine, rid, aid)
        assert a_l[0][3] == Decimal(0)
        assert a_l[0][4] == 6
        assert a_l[1][6] == "available"
    finally:
        _ops_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


@pytest.mark.parametrize("workflow", ("damage", "maintenance"))
@pytest.mark.parametrize(
    ("history", "unavailable", "restored"),
    (
        pytest.param("drift", 1, False, id="insufficient-pooled-backing"),
        pytest.param("backed", 2, True, id="backed-asset-and-pool"),
        pytest.param("released_pool", 1, True, id="released-pooled-hold"),
        pytest.param("negative_pool", 1, False, id="negative-pool-cannot-offset-holds"),
    ),
)
def test_phase_4_8_3l_b1_pooled_attribution_probe(
    rt_engine: Engine,
    pg_engine: Engine,
    workflow: str,
    history: str,
    unavailable: int,
    restored: bool,
) -> None:
    """Mandatory L-B.1 pooled-backing probe, with both restoration workflows."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, _role_id, role_ids, created_perm_ids, email = _ops_setup_staff(
        pg_engine, f"probe-{suffix}", password
    )
    user_ids = [staff_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(
                db,
                cat,
                resource_type="reusable_tool",
                usage_mode="take_away",
                on_hand_qty=Decimal(2),
                unavailable_qty=Decimal(unavailable),
            )
            res.inventory_revision = 2 if history in ("drift", "backed") else 3
            db.flush()
            target = make_asset(
                db, res, status="damaged", condition="damaged", is_bookable=False
            )
            res_ids.append(res.id)
            asset_ids.append(target.id)

            if history != "negative_pool":
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=None,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Pooled damaged return",
                    oh_before=1,
                    oh_after=2,
                    alloc_before=1,
                    alloc_after=0,
                )
            if history == "released_pool":
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=None,
                    movement_type="maintenance_complete",
                    actor_id=staff_id,
                    unavail_before=1,
                    unavail_after=0,
                    reason="Historical unlinked release of the pooled hold",
                )

            # The mandatory drift case preserves two competing 0->1 snapshots.
            # The rows satisfy ledger constraints and model synthetic historical drift
            # rather than assuming any equivalent operational data exists.
            target_before = 1 if history == "backed" else 0
            _seed_mv(
                db,
                resource=res,
                asset_id=target.id,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=target_before,
                unavail_after=target_before + 1,
                reason="Serialized damaged return",
                oh_before=1,
                oh_after=2,
                alloc_before=1,
                alloc_after=0,
            )
            if history == "negative_pool":
                other = make_asset(
                    db, res, status="damaged", condition="damaged", is_bookable=False
                )
                asset_ids.append(other.id)
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=other.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=1,
                    unavail_after=2,
                    reason="Separate serialized hold",
                    oh_before=1,
                    oh_after=2,
                    alloc_before=1,
                    alloc_after=0,
                )
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=None,
                    movement_type="maintenance_complete",
                    actor_id=staff_id,
                    unavail_before=2,
                    unavail_after=1,
                    reason="Historical unattributed debit cannot clear either asset hold",
                )

            if workflow == "damage":
                record = DamageReport(
                    resource_id=res.id,
                    resource_type=res.resource_type,
                    asset_id=target.id,
                    reported_by=staff_id,
                    severity="medium",
                    status="open",
                    description="Pooled attribution probe",
                    reported_at=now - timedelta(hours=2),
                )
            else:
                record = MaintenanceRecord(
                    resource_id=res.id,
                    resource_type=res.resource_type,
                    asset_id=target.id,
                    created_by=staff_id,
                    maintenance_type="corrective",
                    status="planned",
                    description="Pooled attribution probe",
                    scheduled_start=now - timedelta(hours=1),
                    scheduled_end=now + timedelta(hours=1),
                )
            db.add(record)
            db.flush()
            rid, aid, record_id = res.id, target.id, record.id
            db.commit()

        client = _make_client(rt_engine)
        headers = _login(client, email, password)
        if workflow == "damage":
            path = f"/api/v1/damage-reports/{record_id}/resolve"
            payload = {
                "status": "resolved",
                "resolution_notes": "Probe resolution",
                "restore_asset_if_clear": True,
                "restored_condition": "good",
            }
            response_keys = _DAMAGE_RESP_KEYS
            action, entity_type, terminal, before_status = (
                "damage_report.resolved",
                "damage_report",
                "resolved",
                "open",
            )
        else:
            path = f"/api/v1/maintenance/{record_id}/complete"
            payload = {
                "actual_start": (now - timedelta(minutes=30)).isoformat(),
                "actual_end": (now - timedelta(minutes=10)).isoformat(),
                "completion_notes": "Probe completion",
                "inspection_outcome": "passed",
                "inspected_at": now.isoformat(),
                "restored_condition": "good",
            }
            response_keys = _MAINT_RESP_KEYS
            action, entity_type, terminal, before_status = (
                "maintenance.completed",
                "maintenance_record",
                "completed",
                "planned",
            )

        before = _ops_snapshot(pg_engine, rid, aid)
        resp = client.post(path, json=payload, headers=headers)
        assert resp.status_code == 200, resp.text
        assert set(resp.json()) == response_keys
        assert resp.json()["status"] == terminal
        with Session(pg_engine) as chk:
            assert chk.get(type(record), record_id).status == terminal

        after = _ops_snapshot(pg_engine, rid, aid)
        audit_before_ids = {row.id for row in before[3]}
        [audit] = [row for row in after[3] if row.id not in audit_before_ids]
        assert (audit.actor_id, audit.action, audit.entity_type, audit.entity_id) == (
            staff_id,
            action,
            entity_type,
            record_id,
        )
        assert audit.before_data == {"status": before_status}
        assert audit.after_data == (
            {"status": terminal, "asset_restored": restored}
            if workflow == "damage"
            else {
                "status": terminal,
                "inspection_outcome": "passed",
                "asset_restored": restored,
            }
        )

        if restored:
            expected = list(before[0])
            expected[3] -= Decimal(1)
            expected[4] += 1
            assert after[0] == tuple(expected)
            assert after[1][6:8] == ("available", "good")
            prior_moves = {row.id: row for row in before[2]}
            assert {
                row.id: row for row in after[2] if row.id in prior_moves
            } == prior_moves
            [movement] = [row for row in after[2] if row.id not in prior_moves]
            assert (movement.movement_type, movement.asset_id, movement.quantity) == (
                "maintenance_complete",
                aid,
                Decimal(1),
            )
            assert (movement.unavailable_before, movement.unavailable_after) == (
                Decimal(unavailable),
                Decimal(unavailable - 1),
            )
            assert (movement.reference_type, movement.reference_id) == (
                entity_type,
                record_id,
            )
        else:
            assert after[:3] == before[:3], (
                "Unbacked pooled or asset holds must leave counters, revision, "
                f"asset fields and ledger unchanged. Counters: {before[0]} -> {after[0]}"
            )

        assert client.post(path, json=payload, headers=headers).status_code == 409
        assert _ops_snapshot(pg_engine, rid, aid) == after
    finally:
        _ops_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def _open_rt_tx(rt_engine: Engine):
    """Open an isolated READ COMMITTED runtime transaction with bounded local timeouts."""
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        with rt_engine.connect() as conn:
            session = Session(bind=conn, autoflush=False, expire_on_commit=False)
            assert session.scalar(text("SHOW transaction_isolation")) == "read committed"
            session.execute(text("SET LOCAL lock_timeout = '10s'"))
            session.execute(text("SET LOCAL statement_timeout = '10s'"))
            pid = int(session.scalar(text("SELECT pg_backend_pid()")))
            try:
                yield conn, session, pid
            finally:
                if session.in_transaction():
                    session.rollback()
                session.close()

    return _ctx()


def _wait_for_row_lock_wait(
    pg_engine: Engine,
    holder_pid: int,
    waiter_pid: int,
    future,
    *,
    timeout: float = 5.0,
) -> list[tuple]:
    """Wait until PostgreSQL confirms ``waiter_pid`` is blocked by ``holder_pid``."""
    from threading import Event
    from time import monotonic

    assert holder_pid != waiter_pid
    deadline = monotonic() + timeout
    with pg_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as watch:
        while monotonic() < deadline:
            blocked = watch.scalar(
                text(
                    "SELECT :holder = ANY(pg_blocking_pids(:waiter)) "
                    "AND EXISTS ("
                    "  SELECT 1 FROM pg_locks WHERE pid = :waiter AND NOT granted"
                    ")"
                ),
                {"holder": holder_pid, "waiter": waiter_pid},
            )
            if blocked:
                rows = watch.execute(
                    text(
                        "SELECT l.pid, l.locktype, COALESCE(c.relname, ''), l.mode, l.granted "
                        "FROM pg_locks l "
                        "LEFT JOIN pg_class c ON c.oid = l.relation "
                        "WHERE l.pid IN (:holder, :waiter) "
                        "AND l.locktype IN ('relation', 'tuple', 'transactionid') "
                        "ORDER BY l.pid, l.granted DESC, l.locktype, l.mode"
                    ),
                    {"holder": holder_pid, "waiter": waiter_pid},
                ).all()
                return [tuple(r) for r in rows]
            if future.done():
                pytest.fail(
                    f"Waiter finished before lock-wait observed (holder={holder_pid}, "
                    f"waiter={waiter_pid}): {future.result()}"
                )
            Event().wait(0.02)
    pytest.fail(
        f"Timed out waiting for waiter_pid={waiter_pid} to block on holder_pid={holder_pid}"
    )


def _lb2_cleanup(
    pg_engine: Engine,
    *,
    res_ids: list[uuid.UUID],
    asset_ids: list[uuid.UUID],
    req_ids: list[uuid.UUID],
    cat_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
    role_ids: list[uuid.UUID],
    created_perm_ids: list[uuid.UUID],
) -> None:
    from app.models import (
        IdempotencyRecord,
        RequestReview,
        ResourceRequest,
        ResourceRequestItem,
        ResourceReturn,
    )

    with Session(pg_engine) as cl:
        cl.execute(delete(IdempotencyRecord))
        if res_ids:
            cl.execute(delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids)))
            cl.execute(delete(ResourceReturn).where(ResourceReturn.resource_id.in_(res_ids)))
            cl.execute(delete(MaintenanceRecord).where(MaintenanceRecord.resource_id.in_(res_ids)))
            cl.execute(delete(DamageReport).where(DamageReport.resource_id.in_(res_ids)))
            cl.execute(
                delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
            )
        if req_ids:
            cl.execute(delete(RequestReview).where(RequestReview.request_id.in_(req_ids)))
            cl.execute(
                delete(ResourceRequestItem).where(ResourceRequestItem.request_id.in_(req_ids))
            )
            cl.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
        if asset_ids:
            bk_subq = select(MachineBooking.id).where(MachineBooking.asset_id.in_(asset_ids))
            cl.execute(delete(BookingEvent).where(BookingEvent.booking_id.in_(bk_subq)))
            cl.execute(delete(BookingExtension).where(BookingExtension.booking_id.in_(bk_subq)))
            cl.execute(delete(MachineBooking).where(MachineBooking.asset_id.in_(asset_ids)))
            cl.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
        if res_ids:
            cl.execute(delete(Resource).where(Resource.id.in_(res_ids)))
        if cat_ids:
            cl.execute(delete(Category).where(Category.id.in_(cat_ids)))
        if user_ids:
            cl.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
        if role_ids:
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
        if created_perm_ids:
            cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
        if user_ids:
            cl.execute(delete(User).where(User.id.in_(user_ids)))
        cl.commit()


def _lb2_setup_users(
    pg_engine: Engine, suffix: str
) -> tuple[uuid.UUID, uuid.UUID, list[uuid.UUID], list[uuid.UUID]]:
    from app.core.permissions import WORKFLOW_PERMISSIONS
    from app.core.security import hash_password

    pw = hash_password("Makerspace-Strong-Password-2026!")
    all_codes = tuple(sorted(set(OPERATIONS_PERMISSIONS) | set(WORKFLOW_PERMISSIONS)))
    created_perm_ids: list[uuid.UUID] = []
    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in all_codes:
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p
        role = Role(name=f"lb2_staff_{suffix}")
        db.add(role)
        db.flush()
        for code in all_codes:
            db.add(RolePermission(role_id=role.id, permission_id=perm_map[code].id))
        staff = User(
            email=f"lb2-staff-{suffix}@example.com",
            full_name="LB2 Staff",
            password_hash=pw,
            is_active=True,
        )
        student = User(
            email=f"lb2-student-{suffix}@example.com",
            full_name="LB2 Student",
            password_hash=pw,
            is_active=True,
        )
        db.add_all([staff, student])
        db.flush()
        db.add(UserRole(user_id=staff.id, role_id=role.id))
        db.commit()
        return staff.id, student.id, [role.id], created_perm_ids


def _lb2_full_snapshot(
    pg_engine: Engine,
    resource_id: uuid.UUID,
    asset_id: uuid.UUID,
    request_item_id: uuid.UUID | None = None,
) -> dict:
    from app.models import IdempotencyRecord, ResourceRequestItem
    from sqlalchemy import inspect as sa_inspect

    with Session(pg_engine) as db:
        res = db.get(Resource, resource_id)
        assert res is not None
        asset_cols = [
            getattr(ResourceAsset, a.key) for a in sa_inspect(ResourceAsset).column_attrs
        ]
        mv_cols = [
            getattr(InventoryMovement, a.key) for a in sa_inspect(InventoryMovement).column_attrs
        ]
        return {
            "counters": (
                res.on_hand_qty,
                res.reserved_qty,
                res.allocated_qty,
                res.unavailable_qty,
                int(res.inventory_revision),
                res.is_active,
            ),
            "asset": tuple(
                db.execute(select(*asset_cols).where(ResourceAsset.id == asset_id)).one()
            ),
            "movements": tuple(
                db.execute(
                    select(*mv_cols)
                    .where(InventoryMovement.resource_id == resource_id)
                    .order_by(InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
                ).all()
            ),
            "allocations": tuple(
                db.execute(
                    select(
                        ResourceAllocation.id,
                        ResourceAllocation.asset_id,
                        ResourceAllocation.status,
                        ResourceAllocation.allocated_qty,
                    )
                    .where(ResourceAllocation.resource_id == resource_id)
                    .order_by(ResourceAllocation.id.asc())
                ).all()
            ),
            "request_item": (
                db.execute(
                    select(
                        ResourceRequestItem.id,
                        ResourceRequestItem.status,
                        ResourceRequestItem.approved_qty,
                        ResourceRequestItem.allocated_qty,
                    ).where(ResourceRequestItem.id == request_item_id)
                ).one()
                if request_item_id is not None
                else None
            ),
            "damage_reports": tuple(
                db.execute(
                    select(DamageReport.id, DamageReport.status)
                    .where(DamageReport.resource_id == resource_id)
                    .order_by(DamageReport.id.asc())
                ).all()
            ),
            "maintenance_records": tuple(
                db.execute(
                    select(MaintenanceRecord.id, MaintenanceRecord.status)
                    .where(MaintenanceRecord.resource_id == resource_id)
                    .order_by(MaintenanceRecord.id.asc())
                ).all()
            ),
            "audits": tuple(
                db.execute(
                    select(AuditLog.id, AuditLog.action, AuditLog.entity_id, AuditLog.after_data)
                    .where(~AuditLog.action.startswith("auth."))
                    .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
                ).all()
            ),
            "durable": tuple(
                db.execute(
                    select(IdempotencyRecord.id, IdempotencyRecord.idempotency_key).order_by(
                        IdempotencyRecord.id.asc()
                    )
                ).all()
            ),
        }


def test_phase_4_8_3l_b2_restoration_vs_allocation(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 4: deterministic lock-wait races for restoration vs direct/request checkout."""
    from app.services.allocations import AllocationService
    from app.services.damage import DamageReportService
    from app.services.maintenance import MaintenanceService
    from app.services.requests import RequestService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"rva-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []
    req_ids: list[uuid.UUID] = []

    def _seed_res_and_asset(
        rtype: str,
        *,
        on_hand: int,
        unavail: int,
        status: str,
        cond: str,
        with_hold: bool,
        with_req: bool,
        workflow: str,
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID | None]:
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(
                db,
                cat,
                resource_type=rtype,
                usage_mode="both",
                on_hand_qty=Decimal(on_hand),
                unavailable_qty=Decimal(unavail),
            )
            res.inventory_revision = 3
            db.flush()
            asset = make_asset(db, res, status=status, condition=cond, is_bookable=False)
            res_ids.append(res.id)
            asset_ids.append(asset.id)
            if with_hold:
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=asset.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Backed hold",
                )
            if workflow == "damage":
                wf = DamageReport(
                    resource_id=res.id,
                    resource_type=rtype,
                    asset_id=asset.id,
                    reported_by=staff_id,
                    severity="medium",
                    status="open",
                    description="Race damage",
                    reported_at=now - timedelta(hours=2),
                )
            else:
                wf = MaintenanceRecord(
                    resource_id=res.id,
                    resource_type=rtype,
                    asset_id=asset.id,
                    created_by=staff_id,
                    maintenance_type="corrective",
                    status="planned",
                    description="Race maint",
                    scheduled_start=now - timedelta(hours=1),
                    scheduled_end=now + timedelta(hours=1),
                )
            db.add(wf)
            db.commit()
            req_item_id = None
            if with_req:
                req = RequestService.create_request(
                    db,
                    requester_id=student_id,
                    items=[(res.id, Decimal(1))],
                    purpose="Race checkout",
                )
                req_item_id = req.items[0].id
                RequestService.approve_request_item(
                    db,
                    request_item_id=req_item_id,
                    reviewer_id=staff_id,
                    approve_qty=Decimal(1),
                )
                db.commit()
                req_ids.append(req.id)
            return res.id, asset.id, wf.id, req_item_id

    try:
        # Order A1: damage restoration commits FIRST -> waiting direct allocation succeeds.
        rid, aid, wid, _ = _seed_res_and_asset(
            "reusable_tool",
            on_hand=2,
            unavail=1,
            status="damaged",
            cond="damaged",
            with_hold=True,
            with_req=False,
            workflow="damage",
        )
        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            DamageReportService.resolve_damage_report(
                h_sess,
                damage_report_id=wid,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Restore first",
                restore_asset_if_clear=True,
                restored_condition="good",
            )
            fut = pool.submit(
                AllocationService.create_direct_allocation,
                w_sess,
                resource_id=rid,
                allocated_by=staff_id,
                allocated_to=student_id,
                allocated_qty=Decimal(1),
                asset_id=aid,
                notes="After restore",
            )
            locks = _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            assert any(r[0] == h_pid and r[4] for r in locks)
            h_sess.commit()
            alloc = fut.result(timeout=10)
            w_sess.commit()
            assert alloc.asset_id == aid
        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert snap["counters"] == (Decimal(1), Decimal(0), Decimal(1), Decimal(0), 5, True)
        assert snap["asset"][6] == "allocated"
        assert len(snap["allocations"]) == 1

        # Order A2: maintenance restoration commits FIRST -> waiting request checkout succeeds.
        rid, aid, wid, item_id = _seed_res_and_asset(
            "asset",
            on_hand=2,
            unavail=1,
            status="maintenance",
            cond="unusable",
            with_hold=True,
            with_req=True,
            workflow="maintenance",
        )
        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            MaintenanceService.complete_maintenance(
                h_sess,
                maintenance_id=wid,
                actual_start=now - timedelta(minutes=30),
                actual_end=now - timedelta(minutes=10),
                completion_notes="Restore first",
                inspection_outcome="passed",
                inspected_by=staff_id,
                inspected_at=now,
                restored_condition="fair",
            )
            fut = pool.submit(
                AllocationService.checkout_request_item,
                w_sess,
                request_item_id=item_id,
                allocated_by=staff_id,
                allocated_qty=Decimal(1),
                asset_id=aid,
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            alloc = fut.result(timeout=10)
            w_sess.commit()
            assert alloc.asset_id == aid
        snap = _lb2_full_snapshot(pg_engine, rid, aid, item_id)
        assert snap["counters"] == (Decimal(1), Decimal(0), Decimal(1), Decimal(0), 6, True)
        assert snap["request_item"][1] == "allocated"
        assert snap["asset"][6:8] == ("allocated", "fair")

        # Order A3: damage closes WITHOUT restore -> waiting direct allocation rejects unsafe asset.
        rid, aid, wid, _ = _seed_res_and_asset(
            "reusable_tool",
            on_hand=2,
            unavail=1,
            status="damaged",
            cond="damaged",
            with_hold=True,
            with_req=False,
            workflow="damage",
        )
        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            DamageReportService.resolve_damage_report(
                h_sess,
                damage_report_id=wid,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Close without restore",
                restore_asset_if_clear=False,
            )
            fut = pool.submit(
                AllocationService.create_direct_allocation,
                w_sess,
                resource_id=rid,
                allocated_by=staff_id,
                allocated_to=student_id,
                allocated_qty=Decimal(1),
                asset_id=aid,
                notes="Unsafe attempt",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            with pytest.raises(ConflictError, match="not eligible for allocation"):
                fut.result(timeout=10)
            w_sess.rollback()
        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert snap["counters"] == (Decimal(2), Decimal(0), Decimal(0), Decimal(1), 3, True)
        assert snap["asset"][6:8] == ("damaged", "damaged")
        assert len(snap["allocations"]) == 0

        # Order B1: direct allocation commits FIRST -> waiting damage resolution closes unrestored.
        rid, aid, wid, _ = _seed_res_and_asset(
            "reusable_tool",
            on_hand=2,
            unavail=0,
            status="available",
            cond="good",
            with_hold=False,
            with_req=False,
            workflow="damage",
        )
        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            AllocationService.create_direct_allocation(
                h_sess,
                resource_id=rid,
                allocated_by=staff_id,
                allocated_to=student_id,
                allocated_qty=Decimal(1),
                asset_id=aid,
                notes="Claim first",
            )
            fut = pool.submit(
                DamageReportService.resolve_damage_report,
                w_sess,
                damage_report_id=wid,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="After alloc",
                restore_asset_if_clear=True,
                restored_condition="good",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            rep = fut.result(timeout=10)
            w_sess.commit()
            assert rep.status == "resolved"
        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert snap["asset"][6] == "allocated"
        assert snap["counters"] == (Decimal(1), Decimal(0), Decimal(1), Decimal(0), 4, True)
        assert snap["audits"][-1][3]["asset_restored"] is False

        # Order B2: request checkout commits FIRST -> waiting maintenance closes unrestored.
        rid, aid, wid, item_id = _seed_res_and_asset(
            "asset",
            on_hand=2,
            unavail=0,
            status="reserved",
            cond="good",
            with_hold=False,
            with_req=True,
            workflow="maintenance",
        )
        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            AllocationService.checkout_request_item(
                h_sess,
                request_item_id=item_id,
                allocated_by=staff_id,
                allocated_qty=Decimal(1),
                asset_id=aid,
            )
            fut = pool.submit(
                MaintenanceService.complete_maintenance,
                w_sess,
                maintenance_id=wid,
                actual_start=now - timedelta(minutes=30),
                actual_end=now - timedelta(minutes=10),
                completion_notes="After checkout",
                inspection_outcome="passed",
                inspected_by=staff_id,
                inspected_at=now,
                restored_condition="good",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            rec = fut.result(timeout=10)
            w_sess.commit()
            assert rec.status == "completed"
        snap = _lb2_full_snapshot(pg_engine, rid, aid, item_id)
        assert snap["asset"][6] == "allocated"
        assert snap["counters"] == (Decimal(1), Decimal(0), Decimal(1), Decimal(0), 5, True)
        assert snap["audits"][-1][3]["asset_restored"] is False
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=req_ids,
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b2_restoration_vs_retirement(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 5: restoration vs retirement across inactive parents and blockers."""
    from app.services.assets import AssetService
    from app.services.damage import DamageReportService
    from app.services.maintenance import MaintenanceService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"rvr-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        # Case 1: damage restoration on INACTIVE parent commits FIRST -> waiting retirement succeeds.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(
                db, cat, resource_type="reusable_tool", on_hand_qty=Decimal(1), unavailable_qty=Decimal(1)
            )
            res.is_active = False
            res.inventory_revision = 2
            db.flush()
            asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
            _seed_mv(
                db,
                resource=res,
                asset_id=asset.id,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Backed hold",
            )
            dmg = DamageReport(
                resource_id=res.id,
                resource_type="reusable_tool",
                asset_id=asset.id,
                reported_by=staff_id,
                severity="medium",
                status="open",
                description="Retire after restore",
                reported_at=now - timedelta(hours=2),
            )
            db.add(dmg)
            db.commit()
            rid, aid, dmg_id = res.id, asset.id, dmg.id
            res_ids.append(rid)
            asset_ids.append(aid)

        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            DamageReportService.resolve_damage_report(
                h_sess,
                damage_report_id=dmg_id,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Cleared",
                restore_asset_if_clear=True,
                restored_condition="good",
            )
            fut = pool.submit(
                AssetService.retire_asset,
                w_sess,
                asset_id=aid,
                actor_id=staff_id,
                reason="Retire inactive",
                idempotency_key=f"rvr-1-{suffix}",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            ret_asset, ret_res, ret_mv = fut.result(timeout=10)
            w_sess.commit()
            assert ret_asset.status == "retired"
            assert ret_res.is_active is False
            assert ret_mv.movement_type == "retirement_disposal"
        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert snap["counters"] == (Decimal(0), Decimal(0), Decimal(0), Decimal(0), 4, False)
        assert snap["asset"][6] == "retired"
        assert snap["asset"][8] is False
        assert snap["asset"][9] is None

        # Case 2: maintenance closes WITHOUT restore -> waiting retirement still rejected (damaged).
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(
                db, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(1), unavailable_qty=Decimal(1)
            )
            res.is_active = False
            res.inventory_revision = 2
            db.flush()
            asset = make_asset(db, res, status="maintenance", condition="unusable", is_bookable=False)
            _seed_mv(
                db,
                resource=res,
                asset_id=asset.id,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Maint hold",
            )
            maint = MaintenanceRecord(
                resource_id=res.id,
                resource_type="asset",
                asset_id=asset.id,
                created_by=staff_id,
                maintenance_type="corrective",
                status="planned",
                description="Fail inspection",
                scheduled_start=now - timedelta(hours=1),
                scheduled_end=now + timedelta(hours=1),
            )
            db.add(maint)
            db.commit()
            rid2, aid2, maint_id = res.id, asset.id, maint.id
            res_ids.append(rid2)
            asset_ids.append(aid2)

        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            MaintenanceService.complete_maintenance(
                h_sess,
                maintenance_id=maint_id,
                actual_start=now - timedelta(minutes=30),
                actual_end=now - timedelta(minutes=10),
                completion_notes="Still broken",
                inspection_outcome="failed",
                inspected_by=staff_id,
                inspected_at=now,
            )
            fut = pool.submit(
                AssetService.retire_asset,
                w_sess,
                asset_id=aid2,
                actor_id=staff_id,
                reason="Blocked retire",
                idempotency_key=f"rvr-2-{suffix}",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            with pytest.raises(ConflictError, match="Only 'available' assets may be retired"):
                fut.result(timeout=10)
            w_sess.rollback()
        snap2 = _lb2_full_snapshot(pg_engine, rid2, aid2)
        assert snap2["counters"] == (Decimal(1), Decimal(0), Decimal(0), Decimal(1), 2, False)
        assert snap2["asset"][6] == "maintenance"

        # Case 3: retirement commits FIRST on available asset? Wait: test retirement blocked by
        # active damage_report while another open workflow closes it on an available asset with
        # un-cleared sibling -> verifies retirement waits on lock and rechecks blocker.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(
                db, cat, resource_type="reusable_tool", on_hand_qty=Decimal(1), unavailable_qty=Decimal(0)
            )
            res.inventory_revision = 2
            db.flush()
            asset = make_asset(db, res, status="available", condition="good", is_bookable=False)
            dmg = DamageReport(
                resource_id=res.id,
                resource_type="reusable_tool",
                asset_id=asset.id,
                reported_by=staff_id,
                severity="low",
                status="open",
                description="Blocker cleared",
                reported_at=now - timedelta(hours=2),
            )
            db.add(dmg)
            db.commit()
            rid3, aid3, dmg3_id = res.id, asset.id, dmg.id
            res_ids.append(rid3)
            asset_ids.append(aid3)

        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            DamageReportService.resolve_damage_report(
                h_sess,
                damage_report_id=dmg3_id,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Minor scratch cleared",
                restore_asset_if_clear=False,
            )
            fut = pool.submit(
                AssetService.retire_asset,
                w_sess,
                asset_id=aid3,
                actor_id=staff_id,
                reason="Now clear to retire",
                idempotency_key=f"rvr-3-{suffix}",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            ret_a3, _, _ = fut.result(timeout=10)
            w_sess.commit()
            assert ret_a3.status == "retired"
        snap3 = _lb2_full_snapshot(pg_engine, rid3, aid3)
        assert snap3["counters"] == (Decimal(0), Decimal(0), Decimal(0), Decimal(0), 3, True)
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b2_overlapping_concurrent_restoration(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 6: same-record repeat closure and sibling overlap (both orders, with pooled hold)."""
    from app.services.damage import DamageReportService
    from app.services.maintenance import MaintenanceService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"ovr-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        # 1. Same-record repeat closure (damage & maintenance).
        for wf in ("damage", "maintenance"):
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db, cat, resource_type="reusable_tool", on_hand_qty=Decimal(2), unavailable_qty=Decimal(1)
                )
                res.inventory_revision = 4
                db.flush()
                asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=asset.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Hold",
                )
                if wf == "damage":
                    rec = DamageReport(
                        resource_id=res.id,
                        resource_type="reusable_tool",
                        asset_id=asset.id,
                        reported_by=staff_id,
                        severity="medium",
                        status="open",
                        description="Same-record race",
                        reported_at=now - timedelta(hours=2),
                    )
                else:
                    rec = MaintenanceRecord(
                        resource_id=res.id,
                        resource_type="reusable_tool",
                        asset_id=asset.id,
                        created_by=staff_id,
                        maintenance_type="corrective",
                        status="planned",
                        description="Same-record race",
                        scheduled_start=now - timedelta(hours=1),
                        scheduled_end=now + timedelta(hours=1),
                    )
                db.add(rec)
                db.commit()
                rid, aid, wid = res.id, asset.id, rec.id
                res_ids.append(rid)
                asset_ids.append(aid)

            def _run(sess: Session, w: str = wf, r_id: uuid.UUID = wid):
                if w == "damage":
                    return DamageReportService.resolve_damage_report(
                        sess,
                        damage_report_id=r_id,
                        resolved_by=staff_id,
                        status="resolved",
                        resolution_notes="Same race",
                        restore_asset_if_clear=True,
                        restored_condition="good",
                    )
                return MaintenanceService.complete_maintenance(
                    sess,
                    maintenance_id=r_id,
                    actual_start=now - timedelta(minutes=30),
                    actual_end=now - timedelta(minutes=10),
                    completion_notes="Same race",
                    inspection_outcome="passed",
                    inspected_by=staff_id,
                    inspected_at=now,
                    restored_condition="good",
                )

            with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
                _w_conn,
                w_sess,
                w_pid,
            ), ThreadPoolExecutor(max_workers=1) as pool:
                _run(h_sess)
                fut = pool.submit(_run, w_sess)
                _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
                h_sess.commit()
                with pytest.raises(ConflictError):
                    fut.result(timeout=10)
                w_sess.rollback()
            snap = _lb2_full_snapshot(pg_engine, rid, aid)
            assert snap["counters"] == (Decimal(2), Decimal(0), Decimal(0), Decimal(0), 5, True)
            assert snap["asset"][6:8] == ("available", "good")
            assert len(snap["movements"]) == 2
            assert snap["audits"][-1][3]["asset_restored"] is True

        # 2. Sibling overlap (damage vs maintenance BOTH orders w/ pooled backing; damage vs damage).
        for first_wf, second_wf, with_pool in (
            ("damage", "maintenance", True),
            ("maintenance", "damage", True),
            ("damage", "damage", False),
        ):
            unavail = 2 if with_pool else 1
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db,
                    cat,
                    resource_type="reusable_tool",
                    on_hand_qty=Decimal(2),
                    unavailable_qty=Decimal(unavail),
                )
                res.inventory_revision = 4
                db.flush()
                asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
                if with_pool:
                    _seed_mv(
                        db,
                        resource=res,
                        asset_id=None,
                        movement_type="damage_mark_unavailable",
                        actor_id=staff_id,
                        unavail_before=0,
                        unavail_after=1,
                        reason="Pooled backing",
                    )
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=asset.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=1 if with_pool else 0,
                    unavail_after=unavail,
                    reason="Asset hold",
                )

                def _make_wf(kind: str, r_id: uuid.UUID = res.id, a_id: uuid.UUID = asset.id):
                    if kind == "damage":
                        row = DamageReport(
                            resource_id=r_id,
                            resource_type="reusable_tool",
                            asset_id=a_id,
                            reported_by=staff_id,
                            severity="medium",
                            status="open",
                            description="Sibling overlap",
                            reported_at=now - timedelta(hours=2),
                        )
                    else:
                        row = MaintenanceRecord(
                            resource_id=r_id,
                            resource_type="reusable_tool",
                            asset_id=a_id,
                            created_by=staff_id,
                            maintenance_type="corrective",
                            status="planned",
                            description="Sibling overlap",
                            scheduled_start=now - timedelta(hours=1),
                            scheduled_end=now + timedelta(hours=1),
                        )
                    db.add(row)
                    db.flush()
                    return row.id

                w1 = _make_wf(first_wf)
                w2 = _make_wf(second_wf)
                db.commit()
                rid, aid = res.id, asset.id
                res_ids.append(rid)
                asset_ids.append(aid)

            def _run_kind(sess: Session, kind: str, r_id: uuid.UUID):
                if kind == "damage":
                    return DamageReportService.resolve_damage_report(
                        sess,
                        damage_report_id=r_id,
                        resolved_by=staff_id,
                        status="resolved",
                        resolution_notes="Sibling race",
                        restore_asset_if_clear=True,
                        restored_condition="good",
                    )
                return MaintenanceService.complete_maintenance(
                    sess,
                    maintenance_id=r_id,
                    actual_start=now - timedelta(minutes=30),
                    actual_end=now - timedelta(minutes=10),
                    completion_notes="Sibling race",
                    inspection_outcome="passed",
                    inspected_by=staff_id,
                    inspected_at=now,
                    restored_condition="good",
                )

            with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
                _w_conn,
                w_sess,
                w_pid,
            ), ThreadPoolExecutor(max_workers=1) as pool:
                _run_kind(h_sess, first_wf, w1)
                fut = pool.submit(_run_kind, w_sess, second_wf, w2)
                _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
                h_sess.commit()
                fut.result(timeout=10)
                w_sess.commit()

            snap = _lb2_full_snapshot(pg_engine, rid, aid)
            assert snap["counters"][3] == Decimal(1 if with_pool else 0)
            assert snap["counters"][4] == 5
            assert snap["asset"][6:8] == ("available", "good")
            assert len(snap["movements"]) == (3 if with_pool else 2)
            audits_by_id = {a[2]: a[3]["asset_restored"] for a in snap["audits"]}
            assert audits_by_id[w1] is False
            assert audits_by_id[w2] is True
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b2_metadata_patch_vs_lifecycle(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 7: metadata PATCH waits on locked asset row and sees refreshed lifecycle state."""
    from app.services.assets import AssetService
    from app.services.damage import DamageReportService
    from app.services.returns import ReturnService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"mpv-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        # 1. Unsafe damaged return commits FIRST -> waiting combined & condition-only PATCH rejected.
        for patch_kwargs in (
            {"condition": "good", "is_bookable": True},
            {"condition": "fair"},
        ):
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db, cat, resource_type="reusable_tool", usage_mode="both", on_hand_qty=Decimal(0), allocated_qty=Decimal(1)
                )
                db.flush()
                asset = make_asset(db, res, status="allocated", condition="good", is_bookable=False)
                alloc = ResourceAllocation(
                    allocation_source="direct_staff",
                    resource_id=res.id,
                    resource_type="reusable_tool",
                    usage_mode="both",
                    asset_id=asset.id,
                    allocated_by=staff_id,
                    allocated_to=student_id,
                    allocated_qty=Decimal(1),
                    status="active",
                    notes="Active return race",
                )
                db.add(alloc)
                db.commit()
                rid, aid, alloc_id = res.id, asset.id, alloc.id
                res_ids.append(rid)
                asset_ids.append(aid)

            with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
                _w_conn,
                w_sess,
                w_pid,
            ), ThreadPoolExecutor(max_workers=1) as pool:
                # Preload stale good asset in waiter before holder returns damaged.
                stale = w_sess.get(ResourceAsset, aid)
                assert stale.condition == "good"
                ReturnService.record_return(
                    h_sess,
                    allocation_id=alloc_id,
                    received_by=staff_id,
                    returned_qty=Decimal(1),
                    return_condition="damaged",
                    asset_id=aid,
                )
                fut = pool.submit(
                    AssetService.update_asset_metadata,
                    w_sess,
                    asset_id=aid,
                    actor_id=staff_id,
                    **patch_kwargs,
                )
                _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
                h_sess.commit()
                with pytest.raises(ConflictError) as err:
                    fut.result(timeout=10)
                assert err.value.code == "LIFECYCLE_CONFLICT"
                w_sess.rollback()
            snap = _lb2_full_snapshot(pg_engine, rid, aid)
            assert snap["asset"][6:8] == ("damaged", "damaged")
            assert snap["asset"][8] is False

        # 2. Legitimate metadata change waits behind authorized restoration and succeeds cleanly.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(1))
            db.flush()
            asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
            asset.location = "Old Bay"
            asset.notes = "Clear me"
            dmg = DamageReport(
                resource_id=res.id,
                resource_type="asset",
                asset_id=asset.id,
                reported_by=staff_id,
                severity="low",
                status="open",
                description="Restore then patch",
                reported_at=now - timedelta(hours=2),
            )
            db.add(dmg)
            db.commit()
            rid, aid, dmg_id = res.id, asset.id, dmg.id
            res_ids.append(rid)
            asset_ids.append(aid)

        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            DamageReportService.resolve_damage_report(
                h_sess,
                damage_report_id=dmg_id,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Cleared",
                restore_asset_if_clear=True,
                restored_condition="good",
            )
            fut = pool.submit(
                AssetService.update_asset_metadata,
                w_sess,
                asset_id=aid,
                actor_id=staff_id,
                location="Bay 7",
                notes=None,
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            updated = fut.result(timeout=10)
            w_sess.commit()
            assert (updated.status, updated.condition, updated.location, updated.notes) == (
                "available",
                "good",
                "Bay 7",
                None,
            )

        # 3. Terminal retirement precedes waiting metadata PATCH -> 409 LIFECYCLE_CONFLICT.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="reusable_tool", on_hand_qty=Decimal(1))
            db.flush()
            asset = make_asset(db, res, status="available", condition="good", is_bookable=False)
            db.commit()
            rid, aid = res.id, asset.id
            res_ids.append(rid)
            asset_ids.append(aid)

        with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
            _w_conn,
            w_sess,
            w_pid,
        ), ThreadPoolExecutor(max_workers=1) as pool:
            AssetService.retire_asset(
                h_sess,
                asset_id=aid,
                actor_id=staff_id,
                reason="Retire first",
                idempotency_key=f"mpv-ret-{suffix}",
            )
            fut = pool.submit(
                AssetService.update_asset_metadata,
                w_sess,
                asset_id=aid,
                actor_id=staff_id,
                condition="fair",
                location="Scrap",
            )
            _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
            h_sess.commit()
            with pytest.raises(ConflictError) as err:
                fut.result(timeout=10)
            assert err.value.code == "LIFECYCLE_CONFLICT"
            w_sess.rollback()
        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert snap["asset"][6:8] == ("retired", "good")
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b2_dependency_insertion_races(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 8: damage intake and maintenance scheduling vs restoration (both orders)."""
    from app.services.damage import DamageReportService
    from app.services.maintenance import MaintenanceService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"dep-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        for intake_kind in ("damage_intake", "maint_schedule"):
            # Order 1: intake holds Asset FOR UPDATE while inserting via FK FOR KEY SHARE;
            # restoration holds Resource FOR NO KEY UPDATE and waits on Asset FOR UPDATE.
            # When intake commits, restoration sees the new sibling and MUST NOT restore.
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(2), unavailable_qty=Decimal(1)
                )
                db.flush()
                asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=asset.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Hold",
                )
                dmg = DamageReport(
                    resource_id=res.id,
                    resource_type="asset",
                    asset_id=asset.id,
                    reported_by=staff_id,
                    severity="medium",
                    status="open",
                    description="Initial damage",
                    reported_at=now - timedelta(hours=2),
                )
                db.add(dmg)
                db.commit()
                rid, aid, dmg_id = res.id, asset.id, dmg.id
                res_ids.append(rid)
                asset_ids.append(aid)

            with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
                _w_conn,
                w_sess,
                w_pid,
            ), ThreadPoolExecutor(max_workers=1) as pool:
                if intake_kind == "damage_intake":
                    DamageReportService.create_damage_report(
                        h_sess,
                        resource_id=rid,
                        asset_id=aid,
                        reported_by=student_id,
                        severity="high",
                        description="Concurrent new damage",
                    )
                else:
                    MaintenanceService.schedule_maintenance(
                        h_sess,
                        resource_id=rid,
                        asset_id=aid,
                        created_by=staff_id,
                        maintenance_type="corrective",
                        description="Concurrent new maint",
                        scheduled_start=now + timedelta(hours=2),
                        scheduled_end=now + timedelta(hours=4),
                    )
                fut = pool.submit(
                    DamageReportService.resolve_damage_report,
                    w_sess,
                    damage_report_id=dmg_id,
                    resolved_by=staff_id,
                    status="resolved",
                    resolution_notes="Try restore",
                    restore_asset_if_clear=True,
                    restored_condition="good",
                )
                # Proves FOR NO KEY UPDATE + FK FOR KEY SHARE do NOT deadlock and restoration waits on Asset.
                _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
                h_sess.commit()
                fut.result(timeout=10)
                w_sess.commit()

            snap = _lb2_full_snapshot(pg_engine, rid, aid)
            assert snap["asset"][6:8] == ("damaged", "damaged")
            assert snap["counters"][3] == Decimal(1)
            assert snap["audits"][-1][3]["asset_restored"] is False

            # Order 2: restoration commits FIRST -> intake waits on Asset FOR UPDATE, then inserts cleanly.
            with Session(pg_engine) as db:
                cat = make_category(db)
                cat_ids.append(cat.id)
                res = make_resource(
                    db, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(2), unavailable_qty=Decimal(1)
                )
                db.flush()
                asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
                _seed_mv(
                    db,
                    resource=res,
                    asset_id=asset.id,
                    movement_type="damage_mark_unavailable",
                    actor_id=staff_id,
                    unavail_before=0,
                    unavail_after=1,
                    reason="Hold",
                )
                dmg = DamageReport(
                    resource_id=res.id,
                    resource_type="asset",
                    asset_id=asset.id,
                    reported_by=staff_id,
                    severity="medium",
                    status="open",
                    description="Initial damage",
                    reported_at=now - timedelta(hours=2),
                )
                db.add(dmg)
                db.commit()
                rid2, aid2, dmg2_id = res.id, asset.id, dmg.id
                res_ids.append(rid2)
                asset_ids.append(aid2)

            with _open_rt_tx(rt_engine) as (_h_conn, h_sess, h_pid), _open_rt_tx(rt_engine) as (
                _w_conn,
                w_sess,
                w_pid,
            ), ThreadPoolExecutor(max_workers=1) as pool:
                DamageReportService.resolve_damage_report(
                    h_sess,
                    damage_report_id=dmg2_id,
                    resolved_by=staff_id,
                    status="resolved",
                    resolution_notes="Restore first",
                    restore_asset_if_clear=True,
                    restored_condition="good",
                )
                if intake_kind == "damage_intake":
                    fut = pool.submit(
                        DamageReportService.create_damage_report,
                        w_sess,
                        resource_id=rid2,
                        asset_id=aid2,
                        reported_by=student_id,
                        severity="high",
                        description="After restore",
                    )
                else:
                    fut = pool.submit(
                        MaintenanceService.schedule_maintenance,
                        w_sess,
                        resource_id=rid2,
                        asset_id=aid2,
                        created_by=staff_id,
                        maintenance_type="preventive",
                        description="After restore",
                        scheduled_start=now + timedelta(hours=2),
                        scheduled_end=now + timedelta(hours=4),
                    )
                _wait_for_row_lock_wait(pg_engine, h_pid, w_pid, fut)
                h_sess.commit()
                fut.result(timeout=10)
                w_sess.commit()

            snap2 = _lb2_full_snapshot(pg_engine, rid2, aid2)
            assert snap2["asset"][6:8] == ("available", "good")
            assert snap2["counters"][3] == Decimal(0)
            if intake_kind == "damage_intake":
                assert len(snap2["damage_reports"]) == 2
            else:
                assert len(snap2["maintenance_records"]) == 1
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


def test_phase_4_8_3l_b2_stale_orm_identity_maps(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Task 9: targeted populate_existing refreshes stale preloaded ORM rows across 4 paths."""
    from app.services.allocations import AllocationService
    from app.services.assets import AssetService
    from app.services.damage import DamageReportService
    from app.services.returns import ReturnService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"orm-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        # 1. Allocation claim sees refreshed damaged condition.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="reusable_tool", usage_mode="both", on_hand_qty=Decimal(2))
            db.flush()
            asset = make_asset(db, res, status="available", condition="good", is_bookable=False)
            db.commit()
            rid, aid = res.id, asset.id
            res_ids.append(rid)
            asset_ids.append(aid)

        with _open_rt_tx(rt_engine) as (_, sess_a, _), _open_rt_tx(rt_engine) as (_conn_b, sess_b, _):
            assert sess_a.get(ResourceAsset, aid).condition == "good"
            b_asset = sess_b.get(ResourceAsset, aid)
            b_asset.status = "damaged"
            b_asset.condition = "damaged"
            sess_b.commit()
            with pytest.raises(ConflictError, match="not eligible for allocation"):
                AllocationService.create_direct_allocation(
                    sess_a,
                    resource_id=rid,
                    allocated_by=staff_id,
                    allocated_to=student_id,
                    allocated_qty=Decimal(1),
                    asset_id=aid,
                    notes="Stale claim",
                )

        # 2. Metadata PATCH sees refreshed damaged condition after concurrent damaged return.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="reusable_tool", usage_mode="both", on_hand_qty=Decimal(1), allocated_qty=Decimal(1))
            db.flush()
            asset = make_asset(db, res, status="allocated", condition="good", is_bookable=False)
            alloc = ResourceAllocation(
                allocation_source="direct_staff",
                resource_id=res.id,
                resource_type="reusable_tool",
                usage_mode="both",
                asset_id=asset.id,
                allocated_by=staff_id,
                allocated_to=student_id,
                allocated_qty=Decimal(1),
                status="active",
                notes="ORM patch",
            )
            db.add(alloc)
            db.commit()
            rid2, aid2, alloc_id = res.id, asset.id, alloc.id
            res_ids.append(rid2)
            asset_ids.append(aid2)

        with _open_rt_tx(rt_engine) as (_, sess_a, _), _open_rt_tx(rt_engine) as (_conn_b, sess_b, _):
            assert sess_a.get(ResourceAsset, aid2).condition == "good"
            ReturnService.record_return(
                sess_b,
                allocation_id=alloc_id,
                received_by=staff_id,
                returned_qty=Decimal(1),
                return_condition="damaged",
                asset_id=aid2,
            )
            sess_b.commit()
            with pytest.raises(ConflictError) as err:
                AssetService.update_asset_metadata(
                    sess_a, asset_id=aid2, actor_id=staff_id, condition="fair"
                )
            assert err.value.code == "LIFECYCLE_CONFLICT"

        # 3. Retirement sees refreshed allocated status.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="reusable_tool", usage_mode="both", on_hand_qty=Decimal(1))
            db.flush()
            asset = make_asset(db, res, status="available", condition="good", is_bookable=False)
            db.commit()
            rid3, aid3 = res.id, asset.id
            res_ids.append(rid3)
            asset_ids.append(aid3)

        with _open_rt_tx(rt_engine) as (_, sess_a, _), _open_rt_tx(rt_engine) as (_conn_b, sess_b, _):
            assert sess_a.get(ResourceAsset, aid3).status == "available"
            AllocationService.create_direct_allocation(
                sess_b,
                resource_id=rid3,
                allocated_by=staff_id,
                allocated_to=student_id,
                allocated_qty=Decimal(1),
                asset_id=aid3,
                notes="Claim before retire",
            )
            sess_b.commit()
            with pytest.raises(ConflictError) as err:
                AssetService.retire_asset(
                    sess_a,
                    asset_id=aid3,
                    actor_id=staff_id,
                    reason="Stale retire",
                    idempotency_key=f"orm-ret-{suffix}",
                )
            assert err.value.code == "LIFECYCLE_CONFLICT"

        # 4. Authorized restoration sees refreshed resource unavailable_qty=0 and terminal report.
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            res = make_resource(db, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(1), unavailable_qty=Decimal(1))
            db.flush()
            asset = make_asset(db, res, status="damaged", condition="damaged", is_bookable=False)
            _seed_mv(
                db,
                resource=res,
                asset_id=asset.id,
                movement_type="damage_mark_unavailable",
                actor_id=staff_id,
                unavail_before=0,
                unavail_after=1,
                reason="Backed",
            )
            dmg = DamageReport(
                resource_id=res.id,
                resource_type="asset",
                asset_id=asset.id,
                reported_by=staff_id,
                severity="low",
                status="open",
                description="Stale restore",
                reported_at=now - timedelta(hours=2),
            )
            db.add(dmg)
            db.commit()
            rid4, aid4, dmg4_id = res.id, asset.id, dmg.id
            res_ids.append(rid4)
            asset_ids.append(aid4)

        with _open_rt_tx(rt_engine) as (_conn_a, sess_a, _), Session(pg_engine) as owner_b:
            assert sess_a.get(Resource, rid4).unavailable_qty == Decimal(1)
            assert sess_a.get(ResourceAsset, aid4).status == "damaged"
            assert sess_a.get(DamageReport, dmg4_id).status == "open"
            owner_b.get(Resource, rid4).unavailable_qty = Decimal(0)
            owner_b.commit()
            DamageReportService.resolve_damage_report(
                sess_a,
                damage_report_id=dmg4_id,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Refreshed unavail",
                restore_asset_if_clear=True,
                restored_condition="good",
            )
            sess_a.commit()
        snap4 = _lb2_full_snapshot(pg_engine, rid4, aid4)
        assert snap4["asset"][6] == "damaged"
        assert snap4["counters"][3] == Decimal(0)
        assert snap4["audits"][-1][3]["asset_restored"] is False
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )


@pytest.mark.parametrize(
    "dependency_first", (True, False), ids=("asset-first", "parent-first")
)
@pytest.mark.parametrize(
    ("pair", "link_allocation"),
    (
        pytest.param("allocation_vs_damage_intake", False, id="allocation-vs-damage"),
        pytest.param(
            "retirement_vs_maintenance_schedule", False, id="retirement-vs-maintenance"
        ),
        pytest.param("return_vs_damage_intake", False, id="return-vs-damage"),
        pytest.param("return_vs_damage_intake", True, id="return-vs-linked-damage"),
    ),
)
def test_phase_4_8_3l_b2_deadlock_hazard_probe(
    rt_engine: Engine,
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    pair: str,
    link_allocation: bool,
    dependency_first: bool,
) -> None:
    """Keep both service paths live while observing the PostgreSQL one-way lock wait."""
    from threading import Event

    from app.models import ResourceReturn
    from app.services import damage, maintenance
    from app.services.allocations import AllocationService
    from app.services.assets import AssetService
    from app.services.damage import DamageReportService
    from app.services.errors import ERR_LIFECYCLE_CONFLICT
    from app.services.maintenance import MaintenanceService
    from app.services.returns import ReturnService

    suffix = make_unique_suffix()
    now = datetime.now(UTC).replace(microsecond=0)
    staff_id, student_id, role_ids, created_perm_ids = _lb2_setup_users(
        pg_engine, f"dl-{pair[:4]}-{suffix}"
    )
    user_ids = [staff_id, student_id]
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []
    asset_ids: list[uuid.UUID] = []

    try:
        with Session(pg_engine) as db:
            cat = make_category(db)
            cat_ids.append(cat.id)
            is_ret = pair == "return_vs_damage_intake"
            res = make_resource(
                db,
                cat,
                resource_type="reusable_tool",
                usage_mode="both",
                on_hand_qty=Decimal(0 if is_ret else 1),
                allocated_qty=Decimal(1 if is_ret else 0),
            )
            db.flush()
            asset = make_asset(
                db,
                res,
                status="allocated" if is_ret else "available",
                condition="good",
                is_bookable=False,
            )
            alloc_id = None
            if is_ret:
                alloc = ResourceAllocation(
                    allocation_source="direct_staff",
                    resource_id=res.id,
                    resource_type="reusable_tool",
                    usage_mode="both",
                    asset_id=asset.id,
                    allocated_by=staff_id,
                    allocated_to=student_id,
                    allocated_qty=Decimal(1),
                    status="active",
                    notes="Deadlock probe",
                )
                db.add(alloc)
                db.flush()
                alloc_id = alloc.id
            db.commit()
            rid, aid = res.id, asset.id
            res_ids.append(rid)
            asset_ids.append(aid)

        is_retirement = pair == "retirement_vs_maintenance_schedule"
        is_allocation = pair == "allocation_vs_damage_intake"
        holder_acquired = Event()
        release_holder = Event()
        waiter_started = Event()
        pids: dict[str, int] = {}
        maint_start = now + timedelta(hours=2)
        maint_end = now + timedelta(hours=4)
        key = f"dl-ret-{suffix}"
        before = _lb2_full_snapshot(pg_engine, rid, aid)

        def pause_holder() -> None:
            holder_acquired.set()
            assert release_holder.wait(timeout=12), "Coordinator did not release holder"

        if dependency_first:
            dependency_module = maintenance if is_retirement else damage
            lock_assets = dependency_module.lock_assets

            def lock_and_pause(*args, **kwargs):
                locked = lock_assets(*args, **kwargs)
                pause_holder()
                return locked

            monkeypatch.setattr(dependency_module, "lock_assets", lock_and_pause)

        def run_resource():
            with _open_rt_tx(rt_engine) as (_conn, sess, pid):
                pids["resource"] = pid
                if dependency_first:
                    waiter_started.set()
                try:
                    if is_allocation:
                        result = AllocationService.create_direct_allocation(
                            sess,
                            resource_id=rid,
                            allocated_by=staff_id,
                            allocated_to=student_id,
                            allocated_qty=Decimal(1),
                            asset_id=aid,
                            notes="T1 alloc",
                        )
                    elif is_retirement:
                        _, _, result = AssetService.retire_asset(
                            sess,
                            asset_id=aid,
                            actor_id=staff_id,
                            reason="T1 retire",
                            idempotency_key=key,
                        )
                    else:
                        assert alloc_id is not None
                        result = ReturnService.record_return(
                            sess,
                            allocation_id=alloc_id,
                            received_by=staff_id,
                            returned_qty=Decimal(1),
                            return_condition="good",
                            asset_id=aid,
                        )
                except ConflictError as exc:
                    assert is_retirement and dependency_first
                    assert exc.code == ERR_LIFECYCLE_CONFLICT
                    assert "maintenance is planned or in progress" in str(exc)
                    sess.rollback()
                    return None
                if not dependency_first:
                    pause_holder()
                sess.commit()
                return result.id

        def run_dependency():
            with _open_rt_tx(rt_engine) as (_conn, sess, pid):
                pids["dependency"] = pid
                if not dependency_first:
                    waiter_started.set()
                if is_retirement:
                    result = MaintenanceService.schedule_maintenance(
                        sess,
                        resource_id=rid,
                        asset_id=aid,
                        created_by=staff_id,
                        maintenance_type="preventive",
                        description="T2 maint",
                        scheduled_start=maint_start,
                        scheduled_end=maint_end,
                    )
                else:
                    result = DamageReportService.create_damage_report(
                        sess,
                        resource_id=rid,
                        asset_id=aid,
                        reported_by=student_id,
                        severity="low",
                        description="T2 damage",
                        allocation_id=alloc_id if link_allocation else None,
                    )
                sess.commit()
                return result.id

        holder = "dependency" if dependency_first else "resource"
        waiter = "resource" if dependency_first else "dependency"
        workers = {"resource": run_resource, "dependency": run_dependency}
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {holder: pool.submit(workers[holder])}
            try:
                assert holder_acquired.wait(timeout=6), (
                    "Holder did not acquire its locks"
                )
                futures[waiter] = pool.submit(workers[waiter])
                assert waiter_started.wait(timeout=5), (
                    "Waiter did not open a runtime transaction"
                )
                # In asset-first order, the dependency inserts after releasing
                # this barrier while the waiter still holds the parent locks.
                locks = _wait_for_row_lock_wait(
                    pg_engine, pids[holder], pids[waiter], futures[waiter]
                )
                assert any(row[0] == pids[waiter] and not row[4] for row in locks)
                assert _lb2_full_snapshot(pg_engine, rid, aid) == before
            finally:
                release_holder.set()
            # Any SQLSTATE 40P01 or lock/statement timeout fails the case here.
            resource_result = futures["resource"].result(timeout=15)
            dependency_id = futures["dependency"].result(timeout=15)

        snap = _lb2_full_snapshot(pg_engine, rid, aid)
        assert (
            snap["durable"] == before["durable"]
        )  # Service calls, no HTTP durable writer.
        assert snap["request_item"] == before["request_item"]
        with Session(pg_engine) as chk:
            returns_for_resource = chk.scalars(
                select(ResourceReturn).where(ResourceReturn.resource_id == rid)
            ).all()
            if is_retirement:
                assert snap["damage_reports"] == ()
                assert snap["maintenance_records"] == ((dependency_id, "planned"),)
                job = chk.get(MaintenanceRecord, dependency_id)
                assert (job.resource_id, job.asset_id, job.created_by) == (
                    rid,
                    aid,
                    staff_id,
                )
                assert (
                    job.maintenance_type,
                    job.quantity_affected,
                    job.description,
                ) == ("preventive", Decimal(1), "T2 maint")
                assert (job.scheduled_start, job.scheduled_end) == (
                    maint_start,
                    maint_end,
                )
                dependency_audit = ("maintenance.scheduled", dependency_id)
                dependency_data = {
                    "resource_id": str(rid),
                    "asset_id": str(aid),
                    "damage_report_id": None,
                    "status": "planned",
                    "scheduled_start": maint_start.isoformat(),
                    "scheduled_end": maint_end.isoformat(),
                }
            else:
                assert snap["maintenance_records"] == ()
                assert snap["damage_reports"] == ((dependency_id, "open"),)
                report = chk.get(DamageReport, dependency_id)
                assert (report.resource_id, report.asset_id, report.reported_by) == (
                    rid,
                    aid,
                    student_id,
                )
                assert (report.allocation_id, report.return_id) == (
                    alloc_id if link_allocation else None,
                    None,
                )
                assert (
                    report.severity,
                    report.quantity_affected,
                    report.description,
                ) == ("low", Decimal(1), "T2 damage")
                dependency_audit = ("damage_report.created", dependency_id)
                dependency_data = {
                    "resource_id": str(rid),
                    "asset_id": str(aid),
                    "severity": "low",
                    "status": "open",
                }

            if is_ret:
                [returned] = returns_for_resource
                assert (returned.id, returned.allocation_id, returned.asset_id) == (
                    resource_result,
                    alloc_id,
                    aid,
                )
                assert (
                    returned.returned_qty,
                    returned.return_condition,
                    returned.received_by,
                ) == (Decimal(1), "good", staff_id)
                allocation = chk.get(ResourceAllocation, alloc_id)
                assert (allocation.returned_qty, allocation.lost_qty) == (
                    Decimal(1),
                    Decimal(0),
                )
            else:
                assert returns_for_resource == []
            notif_rows = [
                (
                    row.recipient_id,
                    row.notification_type,
                    row.reference_type,
                    row.reference_id,
                )
                for row in chk.scalars(
                    select(Notification).where(Notification.recipient_id.in_(user_ids))
                ).all()
            ]

        prior_audits = {row.id: row for row in before["audits"]}
        assert {
            row.id: row for row in snap["audits"] if row.id in prior_audits
        } == prior_audits
        new_audits = [row for row in snap["audits"] if row.id not in prior_audits]
        audit_pairs = [(row.action, row.entity_id) for row in new_audits]
        [dependency_entry] = [
            row for row in new_audits if (row.action, row.entity_id) == dependency_audit
        ]
        assert dependency_entry.after_data == dependency_data
        if is_retirement and dependency_first:
            assert resource_result is None
            assert audit_pairs == [dependency_audit]
            assert notif_rows == []
            for name in ("counters", "asset", "movements", "allocations"):
                assert snap[name] == before[name]
            return

        if is_allocation:
            assert notif_rows == [
                (
                    student_id,
                    "allocation_created",
                    "resource_allocation",
                    resource_result,
                )
            ]
        elif is_ret:
            assert notif_rows == [
                (student_id, "return_recorded", "resource_allocation", alloc_id)
            ]
        else:
            assert notif_rows == []

        assert resource_result is not None
        [movement] = snap["movements"]
        assert before["movements"] == ()
        if is_allocation:
            expected = (0, 0, 1, 0, 1, True)
            status = "allocated"
            move_type, ref_type, ref_id = (
                "checkout_allocation",
                "resource_allocation",
                resource_result,
            )
            resource_audit = ("allocation.direct_staff", resource_result)
            assert snap["allocations"] == (
                (resource_result, aid, "active", Decimal(1)),
            )
        elif is_retirement:
            # Scheduling after retirement currently accepts this dependency without
            # changing the retired status or generating another movement.
            expected = (0, 0, 0, 0, 1, True)
            status = "retired"
            move_type, ref_type, ref_id = "retirement_disposal", None, None
            assert movement.id == resource_result
            assert (
                movement.idempotency_key == f"retirement_disposal:{staff_id.hex}:{key}"
            )
            resource_audit = ("asset.retired", aid)
            assert snap["allocations"] == ()
        else:
            expected = (1, 0, 0, 0, 1, True)
            status = "available"
            move_type, ref_type, ref_id = (
                "physical_return",
                "resource_return",
                resource_result,
            )
            resource_audit = ("allocation.return_good", resource_result)
            assert snap["allocations"] == ((alloc_id, aid, "returned", Decimal(1)),)

        assert snap["counters"] == expected
        assert snap["asset"][:6] == before["asset"][:6]
        assert snap["asset"][6:9] == (status, "good", False)
        assert snap["asset"][9:-1] == before["asset"][9:-1]
        assert sorted(audit_pairs) == sorted([dependency_audit, resource_audit])
        [resource_entry] = [
            row for row in new_audits if (row.action, row.entity_id) == resource_audit
        ]
        if is_allocation:
            assert resource_entry.after_data == {
                "resource_id": str(rid),
                "allocated_to": str(student_id),
                "allocated_qty": "1",
            }
        elif is_retirement:
            assert resource_entry.after_data == {
                "status": "retired",
                "is_bookable": False,
                "reason": "T1 retire",
                "movement_id": str(movement.id),
                "on_hand_qty": str(movement.on_hand_after),
            }
        else:
            assert resource_entry.after_data == {
                "allocation_status": "returned",
                "returned_qty": str(allocation.returned_qty),
                "lost_qty": str(allocation.lost_qty),
            }
        assert (movement.resource_id, movement.asset_id, movement.actor_id) == (
            rid,
            aid,
            staff_id,
        )
        assert (movement.movement_type, movement.quantity) == (move_type, Decimal(1))
        assert (movement.reference_type, movement.reference_id) == (ref_type, ref_id)
        assert (
            movement.on_hand_before,
            movement.reserved_before,
            movement.allocated_before,
            movement.unavailable_before,
        ) == before["counters"][:4]
        assert (
            movement.on_hand_after,
            movement.reserved_after,
            movement.allocated_after,
            movement.unavailable_after,
        ) == expected[:4]
    finally:
        _lb2_cleanup(
            pg_engine,
            res_ids=res_ids,
            asset_ids=asset_ids,
            req_ids=[],
            cat_ids=cat_ids,
            user_ids=user_ids,
            role_ids=role_ids,
            created_perm_ids=created_perm_ids,
        )
