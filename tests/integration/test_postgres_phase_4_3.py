"""PostgreSQL runtime integration tests for Step 40.15 Phase 4.3 completeness."""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    PERM_BOOKINGS_CREATE,
    PERM_DAMAGE_MANAGE,
    PERM_DAMAGE_REPORT,
    PERM_INVENTORY_MANAGE,
    PERM_INVENTORY_READ,
    PERM_MAINTENANCE_MANAGE,
    PERM_REPORTS_READ,
)
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    BookingEvent,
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
    ResourceReturn,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.bookings import BookingService
from app.services.errors import ConflictError
from app.services.returns import ReturnService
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


def test_phase_4_3_completeness_end_to_end(rt_engine: Engine, pg_engine: Engine) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    all_codes = (
        PERM_INVENTORY_READ,
        PERM_INVENTORY_MANAGE,
        PERM_REPORTS_READ,
        PERM_BOOKINGS_CREATE,
        PERM_DAMAGE_REPORT,
        PERM_DAMAGE_MANAGE,
        PERM_MAINTENANCE_MANAGE,
    )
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

        adm_role = Role(name=f"p43_adm_{suffix}")
        rdr_role = Role(name=f"p43_rdr_{suffix}")
        db.add_all([adm_role, rdr_role])
        db.flush()
        role_ids.extend([adm_role.id, rdr_role.id])

        for code in all_codes:
            db.add(RolePermission(role_id=adm_role.id, permission_id=perm_map[code].id))
        db.add(
            RolePermission(role_id=rdr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id)
        )

        pw_hash = hash_password(password)
        adm = User(
            full_name="Inventory Admin",
            email=f"p43-adm-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rdr = User(
            full_name="Inventory Reader",
            email=f"p43-rdr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([adm, rdr])
        db.flush()
        user_ids.extend([adm.id, rdr.id])
        adm_id, rdr_id = adm.id, rdr.id

        db.add_all(
            [
                UserRole(user_id=adm.id, role_id=adm_role.id),
                UserRole(user_id=rdr.id, role_id=rdr_role.id),
            ]
        )

        cat_active = Category(name=f"Active {suffix}", slug=f"p43-act-{suffix}", is_active=True)
        cat_inact = Category(
            name=f"Inactive {suffix}", slug=f"p43-inact-{suffix}", is_active=False
        )
        db.add_all([cat_active, cat_inact])
        db.flush()
        cat_active_id, cat_inact_id = cat_active.id, cat_inact.id

        cons_oos = Resource(
            category_id=cat_active_id,
            sku=f"OOS-{suffix}",
            name="Empty Glue",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="bottle",
            location="Shelf Z9",
            on_hand_qty=Decimal(0),
            low_stock_threshold=Decimal(2),
            requires_approval=False,
        )
        machine_res = Resource(
            category_id=cat_active_id,
            sku=f"LSR-{suffix}",
            name="Laser Cutter 100%",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            location="Bay 2",
            on_hand_qty=Decimal(3),
            low_stock_threshold=Decimal(1),
            requires_approval=True,
        )
        tool_res = Resource(
            category_id=cat_active_id,
            sku=f"TOOL-{suffix}",
            name="Torque Wrench",
            resource_type="reusable_tool",
            usage_mode="take_away",
            unit_of_measure="unit",
            location="Drawer 4",
            on_hand_qty=Decimal(1),
            low_stock_threshold=Decimal(1),
            requires_approval=True,
        )
        db.add_all([cons_oos, machine_res, tool_res])
        db.flush()
        machine_res_id, tool_res_id = machine_res.id, tool_res.id

        asset_ok = ResourceAsset(
            resource_id=machine_res_id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"LSR-OK-{suffix}",
            status="available",
            condition="good",
            is_bookable=True,
            notes="Confidential warranty key",
        )
        asset_ret = ResourceAsset(
            resource_id=machine_res_id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"LSR-RET-{suffix}",
            status="retired",
            condition="fair",
            is_bookable=False,
            notes="Scrapped motor",
        )
        asset_dmg_avail = ResourceAsset(
            resource_id=machine_res_id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"LSR-DMG-{suffix}",
            status="available",
            condition="damaged",
            is_bookable=True,
            notes="Cracked lens",
        )
        asset_dmg_repair = ResourceAsset(
            resource_id=machine_res_id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"LSR-RPR-{suffix}",
            status="damaged",
            condition="damaged",
            is_bookable=True,
            notes="Under repair",
        )
        asset_tool_dmg = ResourceAsset(
            resource_id=tool_res_id,
            resource_type="reusable_tool",
            usage_mode="take_away",
            asset_tag=f"WRN-DMG-{suffix}",
            status="allocated",
            condition="damaged",
            is_bookable=False,
        )
        db.add_all([asset_ok, asset_ret, asset_dmg_avail, asset_dmg_repair, asset_tool_dmg])
        db.flush()

        # Movement for enrichment & joined q search
        mv = InventoryMovement(
            resource_id=machine_res_id,
            resource_type="asset",
            asset_id=asset_ok.id,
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
            actor_id=adm_id,
            reason="Initial commissioning",
        )
        db.add(mv)

        # Active allocation on damaged tool (for return-good rejection test)
        alloc = ResourceAllocation(
            allocation_source="direct_staff",
            resource_id=tool_res_id,
            resource_type="reusable_tool",
            usage_mode="take_away",
            asset_id=asset_tool_dmg.id,
            allocated_by=adm_id,
            allocated_to=rdr_id,
            allocated_qty=Decimal(1),
            status="active",
            notes="Test alloc",
        )
        db.add(alloc)

        # Pending booking on asset_ok (will deactivate parent before approve)
        now = datetime.now(UTC)
        bk = MachineBooking(
            booking_number=f"BK-{suffix}",
            asset_id=asset_ok.id,
            user_id=rdr_id,
            start_time=now + timedelta(hours=2),
            end_time=now + timedelta(hours=3),
            status="pending",
        )
        db.add(bk)
        db.commit()

        asset_ok_id, asset_ret_id = asset_ok.id, asset_ret.id
        asset_dmg_avail_id, asset_dmg_repair_id = asset_dmg_avail.id, asset_dmg_repair.id
        asset_tool_dmg_id = asset_tool_dmg.id
        alloc_id, bk_id = alloc.id, bk.id

    try:
        rdr_c = _make_client(rt_engine)
        _login(rdr_c, f"p43-rdr-{suffix}@example.edu", password)

        adm_c = _make_client(rt_engine)
        adm_h = _login(adm_c, f"p43-adm-{suffix}@example.edu", password)

        # 1. Asset detail (includes retired; notes hidden) & admin detail (notes visible)
        r_det = rdr_c.get(f"/api/v1/inventory/assets/{asset_ret_id}")
        assert r_det.status_code == 200, r_det.text
        assert r_det.json()["status"] == "retired"
        assert r_det.json()["resource_name"] == "Laser Cutter 100%"
        assert r_det.json()["resource_sku"] == f"LSR-{suffix}"
        assert "notes" not in r_det.json()

        assert rdr_c.get(f"/api/v1/inventory/assets/{asset_ok_id}/admin").status_code == 403
        r_adm_det = adm_c.get(f"/api/v1/inventory/assets/{asset_ok_id}/admin")
        assert r_adm_det.status_code == 200
        assert r_adm_det.json()["notes"] == "Confidential warranty key"

        # 2. Asset filters & sorting + parent metadata
        r_af = rdr_c.get(
            "/api/v1/inventory/assets",
            params={
                "condition": "damaged",
                "category_id": str(cat_active_id),
                "q": "100%",
                "sort_by": "created_at",
                "sort_order": "desc",
            },
        )
        assert r_af.status_code == 200
        assert {i["id"] for i in r_af.json()["items"]} == {
            str(asset_dmg_avail_id),
            str(asset_dmg_repair_id),
        }
        assert (
            rdr_c.get("/api/v1/inventory/assets", params={"sort_by": "notes"}).status_code == 422
        )

        # 3. Resource filters (usage_mode, requires_approval, out_of_stock_only, location, bounds)
        r_oos = rdr_c.get(
            "/api/v1/inventory/resources",
            params={"out_of_stock_only": "true", "requires_approval": "false"},
        )
        assert r_oos.status_code == 200
        assert [i["sku"] for i in r_oos.json()["items"]] == [f"OOS-{suffix}"]

        r_loc = rdr_c.get(
            "/api/v1/inventory/resources",
            params={
                "usage_mode": "onsite_only",
                "location": "Bay 2",
                "min_available_qty": "1",
                "max_available_qty": "5",
            },
        )
        assert r_loc.status_code == 200
        assert len(r_loc.json()["items"]) == 1
        assert (
            rdr_c.get(
                "/api/v1/inventory/resources",
                params={"min_available_qty": "10", "max_available_qty": "2"},
            ).status_code
            == 422
        )

        # 4. Active-category assignment rules (INV-017)
        assert (
            adm_c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_inact_id),
                    "sku": f"INACT-RES-{suffix}",
                    "name": "Blocked",
                    "resource_type": "consumable",
                },
                headers=adm_h,
            ).status_code
            == 409
        )
        assert (
            adm_c.post(
                "/api/v1/inventory/categories",
                json={
                    "name": "Child Under Inactive",
                    "slug": f"child-inact-{suffix}",
                    "parent_id": str(cat_inact_id),
                },
                headers=adm_h,
            ).status_code
            == 409
        )

        # 5. Movement enrichment, joined q search, naive timestamp rejection
        r_mv = rdr_c.get("/api/v1/inventory/movements", params={"q": "100%"})
        assert r_mv.status_code == 200
        assert r_mv.json()["total"] == 1
        mv_item = r_mv.json()["items"][0]
        assert mv_item["resource_name"] == "Laser Cutter 100%"
        assert mv_item["resource_sku"] == f"LSR-{suffix}"
        assert mv_item["asset_tag"] == f"LSR-OK-{suffix}"
        assert mv_item["actor_name"] == "Inventory Admin"
        assert (
            rdr_c.get(
                "/api/v1/inventory/movements",
                params={"from_time": "2026-12-01T10:00:00"},
            ).status_code
            == 422
        )

        # 6. Exact out_of_stock_count on dashboard report
        r_dash = adm_c.get("/api/v1/reports/dashboard")
        assert r_dash.status_code == 200
        assert r_dash.json()["inventory"]["out_of_stock_count"] == 1

        # 7. bookable-assets excludes damaged/unusable condition
        r_ba = adm_c.get("/api/v1/bookings/bookable-assets")
        assert r_ba.status_code == 200
        ba_ids = {i["id"] for i in r_ba.json()["items"]}
        assert str(asset_ok_id) in ba_ids
        assert str(asset_dmg_avail_id) not in ba_ids

        # 8. HTTP restored_condition wiring on damage resolve
        r_d = adm_c.post(
            "/api/v1/damage-reports",
            json={
                "resource_id": str(machine_res_id),
                "asset_id": str(asset_dmg_repair_id),
                "severity": "medium",
                "description": "Lens crack",
            },
            headers=adm_h,
        )
        assert r_d.status_code == 201
        r_res_d = adm_c.post(
            f"/api/v1/damage-reports/{r_d.json()['id']}/resolve",
            json={
                "status": "resolved",
                "resolution_notes": "Lens replaced",
                "restore_asset_if_clear": True,
                "restored_condition": "good",
            },
            headers=adm_h,
        )
        assert r_res_d.status_code == 200
        restored_det = adm_c.get(f"/api/v1/inventory/assets/{asset_dmg_repair_id}").json()
        assert restored_det["status"] == "available"
        assert restored_det["condition"] == "good"

        # 9. Targeted lifecycle regressions: return(good) on damaged -> 409; approve after deactivate
        with Session(rt_engine) as db:
            with pytest.raises(ConflictError, match="damaged"):
                ReturnService.record_return(
                    db,
                    allocation_id=alloc_id,
                    received_by=adm_id,
                    returned_qty=Decimal(1),
                    return_condition="good",
                    asset_id=asset_tool_dmg_id,
                )
            db.rollback()

        assert (
            adm_c.post(
                f"/api/v1/inventory/resources/{machine_res_id}/deactivate", headers=adm_h
            ).status_code
            == 200
        )
        with Session(rt_engine) as db:
            with pytest.raises(ConflictError, match="inactive"):
                BookingService.approve_booking(
                    db,
                    booking_id=bk_id,
                    reviewer_id=adm_id,
                )
            db.rollback()
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(Notification))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(BookingEvent))
            cl.execute(delete(MachineBooking))
            cl.execute(delete(MaintenanceRecord))
            cl.execute(delete(DamageReport))
            cl.execute(delete(ResourceReturn))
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
