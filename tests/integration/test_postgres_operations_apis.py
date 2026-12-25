"""End-to-end PostgreSQL tests for Phase 7.4.5 Bookings, Damage & Maintenance APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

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
