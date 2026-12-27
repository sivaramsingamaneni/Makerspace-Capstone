"""PostgreSQL runtime integration tests for Phase 4 Task 5 asset lifecycle APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    DamageReport,
    IdempotencyRecord,
    InventoryMovement,
    MachineBooking,
    MaintenanceRecord,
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
from conftest import make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, func, select, text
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


def _count_movements(pg_engine: Engine, resource_id: uuid.UUID) -> int:
    with Session(pg_engine) as db:
        return int(
            db.execute(
                select(func.count(InventoryMovement.id)).where(
                    InventoryMovement.resource_id == resource_id
                )
            ).scalar_one()
        )


def test_asset_registration_metadata_update_and_retirement(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        mgr_role = Role(name=f"ast_mgr_{suffix}")
        rdr_role = Role(name=f"ast_rdr_{suffix}")
        db.add_all([mgr_role, rdr_role])
        db.flush()
        role_ids.extend([mgr_role.id, rdr_role.id])

        db.add_all(
            [
                RolePermission(role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
                RolePermission(role_id=rdr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
            ]
        )

        pw_hash = hash_password(password)
        mgr = User(
            full_name="Asset Manager",
            email=f"ast-mgr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rdr = User(
            full_name="Asset Reader",
            email=f"ast-rdr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr, rdr])
        db.flush()
        mgr_id = mgr.id
        user_ids.extend([mgr.id, rdr.id])

        db.add_all(
            [
                UserRole(user_id=mgr.id, role_id=mgr_role.id),
                UserRole(user_id=rdr.id, role_id=rdr_role.id),
            ]
        )

        cat = Category(name=f"Fabricators {suffix}", slug=f"fab-{suffix}")
        db.add(cat)
        db.flush()

        machine_res = Resource(
            category_id=cat.id,
            sku=f"LSR-{suffix}",
            name="Laser Cutter",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        tool_res = Resource(
            category_id=cat.id,
            sku=f"DRL-{suffix}",
            name="Cordless Drill",
            resource_type="reusable_tool",
            usage_mode="take_away",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        cons_res = Resource(
            category_id=cat.id,
            sku=f"PLA-{suffix}",
            name="PLA Filament",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            low_stock_threshold=Decimal("2.0"),
        )
        db.add_all([machine_res, tool_res, cons_res])
        db.commit()
        machine_res_id = machine_res.id
        tool_res_id = tool_res.id
        cons_res_id = cons_res.id

    try:
        # 1. RBAC & CSRF checks
        anon = _make_client(rt_engine)
        assert (
            anon.post(
                f"/api/v1/inventory/resources/{machine_res_id}/assets",
                json={"asset_tag": f"ANON-{suffix}"},
            ).status_code
            == 401
        )

        rdr_c = _make_client(rt_engine)
        rdr_h = _login(rdr_c, f"ast-rdr-{suffix}@example.edu", password)
        assert (
            rdr_c.post(
                f"/api/v1/inventory/resources/{machine_res_id}/assets",
                json={"asset_tag": f"RDR-{suffix}"},
                headers=rdr_h,
            ).status_code
            == 403
        )

        c = _make_client(rt_engine)
        h = _login(c, f"ast-mgr-{suffix}@example.edu", password)

        assert (
            c.post(
                f"/api/v1/inventory/resources/{machine_res_id}/assets",
                json={"asset_tag": f"NOCSRF-{suffix}"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # 2. Validation rejections (rollback leaves counters & movements at 0)
        for bad_res_id, bad_body in (
            (cons_res_id, {"asset_tag": f"CONS-{suffix}"}),
            (tool_res_id, {"asset_tag": f"TKW-{suffix}", "is_bookable": True}),
            (
                machine_res_id,
                {"asset_tag": f"DUR-{suffix}", "is_bookable": False, "max_booking_duration_minutes": 60},
            ),
            (machine_res_id, {"asset_tag": f"DMG-{suffix}", "condition": "damaged"}),
            (machine_res_id, {"asset_tag": f"ST-{suffix}", "status": "allocated"}),
        ):
            r_bad = c.post(
                f"/api/v1/inventory/resources/{bad_res_id}/assets",
                json=bad_body,
                headers=h,
            )
            assert r_bad.status_code == 422, f"{bad_body} -> {r_bad.status_code}: {r_bad.text}"

        assert _count_movements(pg_engine, machine_res_id) == 0

        # 3. Register bookable asset #1 (qty=1, stock_receipt, notes hidden in response)
        r_reg1 = c.post(
            f"/api/v1/inventory/resources/{machine_res_id}/assets",
            json={
                "asset_tag": f"LSR-01-{suffix}",
                "serial_number": f"SN-001-{suffix}",
                "condition": "new",
                "is_bookable": True,
                "max_booking_duration_minutes": 90,
                "location": "Bay 1",
                "notes": "Private vendor warranty secret",
                "reason": "Commissioned laser cutter",
                "idempotency_key": f"reg1-{suffix}",
            },
            headers=h,
        )
        assert r_reg1.status_code == 201, r_reg1.text
        d1 = r_reg1.json()
        asset1_id = uuid.UUID(d1["asset"]["id"])
        assert d1["asset"]["status"] == "available"
        assert "notes" not in d1["asset"]
        assert Decimal(d1["resource"]["on_hand_qty"]) == Decimal(1)
        assert d1["movement"]["movement_type"] == "stock_receipt"
        assert Decimal(d1["movement"]["quantity"]) == Decimal(1)
        assert d1["movement"]["asset_id"] == str(asset1_id)

        # Duplicate asset_tag & duplicate serial_number -> 409
        assert (
            c.post(
                f"/api/v1/inventory/resources/{machine_res_id}/assets",
                json={"asset_tag": f"LSR-01-{suffix}"},
                headers=h,
            ).status_code
            == 409
        )
        assert (
            c.post(
                f"/api/v1/inventory/resources/{machine_res_id}/assets",
                json={"asset_tag": f"LSR-02-{suffix}", "serial_number": f"SN-001-{suffix}"},
                headers=h,
            ).status_code
            == 409
        )
        assert _count_movements(pg_engine, machine_res_id) == 1

        # 4. Metadata PATCH allowlist & checks
        for forbidden_patch in (
            {"status": "maintenance"},
            {"resource_id": str(tool_res_id)},
            {"on_hand_qty": "99"},
        ):
            assert (
                c.patch(
                    f"/api/v1/inventory/assets/{asset1_id}",
                    json=forbidden_patch,
                    headers=h,
                ).status_code
                == 422
            )

        # Turning off is_bookable without clearing max_booking_duration_minutes -> 422
        assert (
            c.patch(
                f"/api/v1/inventory/assets/{asset1_id}",
                json={"is_bookable": False},
                headers=h,
            ).status_code
            == 422
        )

        # Valid metadata update + explicit null clearing
        r_upd = c.patch(
            f"/api/v1/inventory/assets/{asset1_id}",
            json={
                "condition": "good",
                "location": None,
                "max_booking_duration_minutes": 120,
                "notes": "Updated internal note",
            },
            headers=h,
        )
        assert r_upd.status_code == 200, r_upd.text
        assert r_upd.json()["condition"] == "good"
        assert r_upd.json()["location"] is None
        assert r_upd.json()["max_booking_duration_minutes"] == 120

        # 5. Retirement blocked cases
        # 5a. Blank reason -> 422
        assert (
            c.post(
                f"/api/v1/inventory/assets/{asset1_id}/retire",
                json={"reason": "   "},
                headers=h,
            ).status_code
            == 422
        )

        # 5b. Pending booking blocks retirement -> 409
        now = datetime.now(UTC)
        with Session(pg_engine) as db:
            bk = MachineBooking(
                booking_number=f"BK-{suffix}",
                asset_id=asset1_id,
                user_id=mgr_id,
                start_time=now + timedelta(hours=2),
                end_time=now + timedelta(hours=3),
                status="pending",
            )
            db.add(bk)
            db.commit()
            bk_id = bk.id
        assert (
            c.post(
                f"/api/v1/inventory/assets/{asset1_id}/retire",
                json={"reason": "Try retire while booked"},
                headers=h,
            ).status_code
            == 409
        )
        with Session(pg_engine) as db:
            db.execute(delete(MachineBooking).where(MachineBooking.id == bk_id))
            db.commit()

        # 5c. Active allocation blocks retirement -> 409 (using tool_res)
        r_tool = c.post(
            f"/api/v1/inventory/resources/{tool_res_id}/assets",
            json={"asset_tag": f"DRL-01-{suffix}"},
            headers=h,
        )
        assert r_tool.status_code == 201
        tool_asset_id = uuid.UUID(r_tool.json()["asset"]["id"])
        with Session(pg_engine) as db:
            alloc = ResourceAllocation(
                allocation_source="direct_staff",
                resource_id=tool_res_id,
                resource_type="reusable_tool",
                usage_mode="take_away",
                asset_id=tool_asset_id,
                allocated_by=mgr_id,
                allocated_to=mgr_id,
                allocated_qty=Decimal(1),
                status="active",
                notes="Checked out for test",
            )
            db.add(alloc)
            db.commit()
            alloc_id = alloc.id
        assert (
            c.post(
                f"/api/v1/inventory/assets/{tool_asset_id}/retire",
                json={"reason": "Try retire while allocated"},
                headers=h,
            ).status_code
            == 409
        )
        with Session(pg_engine) as db:
            db.execute(delete(ResourceAllocation).where(ResourceAllocation.id == alloc_id))
            db.commit()

        # 5d. Planned maintenance & open damage block retirement -> 409
        with Session(pg_engine) as db:
            maint = MaintenanceRecord(
                resource_id=machine_res_id,
                resource_type="asset",
                asset_id=asset1_id,
                maintenance_type="preventive",
                status="planned",
                quantity_affected=Decimal(1),
                description="Scheduled tune-up",
                scheduled_start=now + timedelta(days=1),
                scheduled_end=now + timedelta(days=1, hours=2),
                created_by=mgr_id,
            )
            db.add(maint)
            db.commit()
            maint_id = maint.id
        assert (
            c.post(
                f"/api/v1/inventory/assets/{asset1_id}/retire",
                json={"reason": "Try retire under maintenance"},
                headers=h,
            ).status_code
            == 409
        )
        with Session(pg_engine) as db:
            db.execute(delete(MaintenanceRecord).where(MaintenanceRecord.id == maint_id))
            dmg = DamageReport(
                resource_id=machine_res_id,
                resource_type="asset",
                asset_id=asset1_id,
                reported_by=mgr_id,
                quantity_affected=Decimal(1),
                severity="low",
                status="open",
                description="Cracked cover",
            )
            db.add(dmg)
            db.commit()
            dmg_id = dmg.id
        assert (
            c.post(
                f"/api/v1/inventory/assets/{asset1_id}/retire",
                json={"reason": "Try retire with open damage"},
                headers=h,
            ).status_code
            == 409
        )
        with Session(pg_engine) as db:
            db.execute(delete(DamageReport).where(DamageReport.id == dmg_id))
            db.commit()

        # 6. Retirement success (soft retire, no hard-delete, retirement_disposal movement)
        r_ret = c.post(
            f"/api/v1/inventory/assets/{asset1_id}/retire",
            json={"reason": "End of useful life", "idempotency_key": f"ret1-{suffix}"},
            headers=h,
        )
        assert r_ret.status_code == 200, r_ret.text
        rd = r_ret.json()
        assert rd["asset"]["status"] == "retired"
        assert rd["asset"]["is_bookable"] is False
        assert rd["asset"]["max_booking_duration_minutes"] is None
        assert Decimal(rd["resource"]["on_hand_qty"]) == Decimal(0)
        assert rd["movement"]["movement_type"] == "retirement_disposal"
        assert Decimal(rd["movement"]["quantity"]) == Decimal(1)

        # Repeat retirement & PATCH on retired asset rejected -> 409
        assert (
            c.post(
                f"/api/v1/inventory/assets/{asset1_id}/retire",
                json={"reason": "Already retired"},
                headers=h,
            ).status_code
            == 409
        )
        assert (
            c.patch(
                f"/api/v1/inventory/assets/{asset1_id}",
                json={"location": "Scrap Bin"},
                headers=h,
            ).status_code
            == 409
        )

        # Confirm row still exists (never hard-deleted) & audit trail complete
        with Session(pg_engine) as chk:
            persisted = chk.execute(
                select(ResourceAsset).where(ResourceAsset.id == asset1_id)
            ).scalar_one_or_none()
            assert persisted is not None
            assert persisted.status == "retired"

            actions = set(
                chk.execute(
                    select(AuditLog.action).where(
                        AuditLog.entity_type == "resource_asset",
                        AuditLog.entity_id == asset1_id,
                    )
                )
                .scalars()
                .all()
            )
            assert {"asset.registered", "asset.updated", "asset.retired"}.issubset(actions)
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(MaintenanceRecord))
            cl.execute(delete(DamageReport))
            cl.execute(delete(MachineBooking))
            cl.execute(delete(ResourceAllocation))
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
