"""PostgreSQL runtime integration tests for Step 40.16 Phase 4.3.1 policies."""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    PERM_INVENTORY_BROWSE,
    PERM_INVENTORY_MANAGE,
    PERM_INVENTORY_READ,
)
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    BookingEvent,
    Category,
    IdempotencyRecord,
    InventoryMovement,
    MachineBooking,
    Permission,
    Resource,
    ResourceAsset,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.models.bookings import BookingExtension
from app.services.bookings import BookingService
from app.services.errors import ConflictError
from conftest import make_unique_suffix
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
    sf = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(_env_file=None, environment="development")

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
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


def test_phase_4_3_1_policy_enforcement(rt_engine: Engine, pg_engine: Engine) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_BROWSE, PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        rm_role = Role(name=f"p431_rm_{suffix}")
        m_only_role = Role(name=f"p431_m_{suffix}")
        r_only_role = Role(name=f"p431_r_{suffix}")
        db.add_all([rm_role, m_only_role, r_only_role])
        db.flush()
        role_ids.extend([rm_role.id, m_only_role.id, r_only_role.id])

        db.add_all(
            [
                RolePermission(role_id=rm_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=rm_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
                RolePermission(
                    role_id=m_only_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
                RolePermission(
                    role_id=r_only_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id
                ),
            ]
        )

        pw_hash = hash_password(password)
        u_rm = User(
            full_name="Admin RM",
            email=f"p431-rm-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        u_m = User(
            full_name="Manage Only",
            email=f"p431-m-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        u_r = User(
            full_name="Read Only",
            email=f"p431-r-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([u_rm, u_m, u_r])
        db.flush()
        user_ids.extend([u_rm.id, u_m.id, u_r.id])
        u_rm_id, u_r_id = u_rm.id, u_r.id

        db.add_all(
            [
                UserRole(user_id=u_rm.id, role_id=rm_role.id),
                UserRole(user_id=u_m.id, role_id=m_only_role.id),
                UserRole(user_id=u_r.id, role_id=r_only_role.id),
            ]
        )

        cat = Category(name=f"Policy Cat {suffix}", slug=f"p431-{suffix}", is_active=True)
        db.add(cat)
        db.flush()

        r_oos = Resource(
            category_id=cat.id,
            sku=f"OOS-{suffix}",
            name="Zero Stock",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            on_hand_qty=Decimal(0),
            low_stock_threshold=Decimal(2),
        )
        r_low = Resource(
            category_id=cat.id,
            sku=f"LOW-{suffix}",
            name="Low Stock",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            on_hand_qty=Decimal(2),
            low_stock_threshold=Decimal(2),
        )
        r_in = Resource(
            category_id=cat.id,
            sku=f"IN-{suffix}",
            name="In Stock",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            on_hand_qty=Decimal(10),
            low_stock_threshold=Decimal(2),
        )
        machine_res = Resource(
            category_id=cat.id,
            sku=f"MCH-{suffix}",
            name="CNC",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(1),
            low_stock_threshold=Decimal(1),
            is_active=True,
        )
        db.add_all([r_oos, r_low, r_in, machine_res])
        db.flush()

        asset = ResourceAsset(
            resource_id=machine_res.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"CNC-P431-{suffix}",
            status="available",
            condition="good",
            is_bookable=True,
            notes="Admin secret note",
        )
        db.add(asset)
        db.flush()

        now = datetime.now(UTC)
        bk = MachineBooking(
            booking_number=f"BK-{suffix}",
            asset_id=asset.id,
            user_id=u_r_id,
            start_time=now + timedelta(hours=1),
            end_time=now + timedelta(hours=2),
            status="approved",
        )
        db.add(bk)
        db.flush()
        ext = BookingExtension(
            booking_id=bk.id,
            requested_by=u_r_id,
            current_end_time=bk.end_time,
            requested_end_time=bk.end_time + timedelta(hours=1),
            status="pending",
        )
        db.add(ext)
        db.commit()

        cat_id = cat.id
        r_oos_id, r_low_id, r_in_id = r_oos.id, r_low.id, r_in.id
        machine_res_id, asset_id, ext_id = machine_res.id, asset.id, ext.id

    try:
        c_rm = _make_client(rt_engine)
        h_rm = _login(c_rm, f"p431-rm-{suffix}@example.edu", password)

        c_m = _make_client(rt_engine)
        h_m = _login(c_m, f"p431-m-{suffix}@example.edu", password)

        c_r = _make_client(rt_engine)
        h_r = _login(c_r, f"p431-r-{suffix}@example.edu", password)

        # 1. R+M permission enforcement on /assets/{id}/admin and mutations
        assert c_m.get(f"/api/v1/inventory/assets/{asset_id}/admin").status_code == 403
        assert c_r.get(f"/api/v1/inventory/assets/{asset_id}/admin").status_code == 403
        assert c_rm.get(f"/api/v1/inventory/assets/{asset_id}/admin").status_code == 200
        assert (
            c_m.post(
                f"/api/v1/inventory/resources/{r_in_id}/deactivate", headers=h_m
            ).status_code
            == 403
        )
        assert (
            c_r.post(
                f"/api/v1/inventory/resources/{r_in_id}/deactivate", headers=h_r
            ).status_code
            == 403
        )

        # 2. stock_status filter exact boundaries
        assert [
            i["id"]
            for i in c_r.get(
                "/api/v1/inventory/resources", params={"stock_status": "out_of_stock"}
            ).json()["items"]
        ] == [str(r_oos_id)]
        assert {
            i["id"]
            for i in c_r.get(
                "/api/v1/inventory/resources", params={"stock_status": "low_stock"}
            ).json()["items"]
        } == {str(r_low_id), str(machine_res_id)}
        in_ids = {
            i["id"]
            for i in c_r.get(
                "/api/v1/inventory/resources", params={"stock_status": "in_stock"}
            ).json()["items"]
        }
        assert str(r_in_id) in in_ids
        assert str(r_low_id) not in in_ids
        assert str(r_oos_id) not in in_ids
        assert (
            c_r.get("/api/v1/inventory/resources", params={"stock_status": "bogus"}).status_code
            == 422
        )

        # 3. Category deactivation blocked while active resources exist -> 409
        assert (
            c_rm.post(f"/api/v1/inventory/categories/{cat_id}/deactivate", headers=h_rm).status_code
            == 409
        )

        # 4. Deactivate resource & enforce inactive-resource stock restrictions
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/deactivate", headers=h_rm
            ).status_code
            == 200
        )
        # Routine receipt & ordinary consumable_adjustment blocked -> 409
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/receipts",
                json={"quantity": "5", "reason": "Blocked receipt"},
                headers=h_rm,
            ).status_code
            == 409
        )
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/adjustments",
                json={
                    "movement_type": "consumable_adjustment",
                    "quantity_delta": "-1",
                    "reason": "Blocked ordinary adjustment",
                },
                headers=h_rm,
            ).status_code
            == 409
        )
        # Allowed reconciliation: physical count, admin_correction, loss_write_off
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/physical-counts",
                json={
                    "counted_quantity": "10",
                    "expected_revision": "0",
                    "reason": "Verified inactive stock",
                },
                headers=h_rm,
            ).status_code
            == 200
        )
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/adjustments",
                json={
                    "movement_type": "admin_correction",
                    "quantity_delta": "-1",
                    "reason": "Authorized write-down",
                },
                headers=h_rm,
            ).status_code
            == 201
        )
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/adjustments",
                json={
                    "movement_type": "loss_write_off",
                    "quantity_delta": "-1",
                    "reason": "Expired stock disposal",
                },
                headers=h_rm,
            ).status_code
            == 201
        )

        # 5. Reactivate resource (blank reason -> 422; valid -> 200; repeat idempotent)
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/reactivate",
                json={"reason": "   "},
                headers=h_rm,
            ).status_code
            == 422
        )
        r_re = c_rm.post(
            f"/api/v1/inventory/resources/{r_in_id}/reactivate",
            json={"reason": "Restocked and reopened"},
            headers=h_rm,
        )
        assert r_re.status_code == 200
        assert r_re.json()["is_active"] is True
        assert Decimal(r_re.json()["on_hand_qty"]) == Decimal(8)
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{r_in_id}/reactivate",
                json={"reason": "Already active"},
                headers=h_rm,
            ).status_code
            == 200
        )

        # 6. Booking extension approval blocked when resource inactive; rejection still allowed
        assert (
            c_rm.post(
                f"/api/v1/inventory/resources/{machine_res_id}/deactivate", headers=h_rm
            ).status_code
            == 200
        )
        with Session(rt_engine) as db:
            with pytest.raises(ConflictError, match="inactive"):
                BookingService.review_extension(
                    db,
                    extension_id=ext_id,
                    reviewer_id=u_rm_id,
                    approve=True,
                )
            db.rollback()

            rejected = BookingService.review_extension(
                db,
                extension_id=ext_id,
                reviewer_id=u_rm_id,
                approve=False,
                comment="Resource deactivated",
            )
            db.commit()
            assert rejected.status == "rejected"

        # Verify audit trail includes resource.reactivated
        with Session(pg_engine) as chk:
            acts = set(
                chk.execute(
                    select(AuditLog.action).where(
                        AuditLog.entity_type == "resource",
                        AuditLog.entity_id == r_in_id,
                    )
                )
                .scalars()
                .all()
            )
            assert {"resource.deactivated", "resource.reactivated"}.issubset(acts)
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(BookingEvent))
            cl.execute(delete(BookingExtension))
            cl.execute(delete(MachineBooking))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()
