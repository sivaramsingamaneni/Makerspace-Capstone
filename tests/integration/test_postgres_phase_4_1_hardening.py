"""PostgreSQL runtime integration tests for Step 40.12 Phase 4.1 Inventory Hardening.

Covers INV-001 (student-safe catalog), INV-003 (condition/status/bookability),
INV-004 (inactive-resource guards), INV-016 (unit immutability after movements),
and INV-020 (concurrent category-cycle protection via advisory lock).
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
    DamageReport,
    IdempotencyRecord,
    InventoryMovement,
    MachineBooking,
    MaintenanceRecord,
    Notification,
    Permission,
    Resource,
    ResourceAsset,
    ResourceRequest,
    ResourceRequestItem,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.allocations import AllocationService
from app.services.assets import AssetService
from app.services.bookings import BookingService
from app.services.categories import CategoryService
from app.services.damage import DamageReportService
from app.services.errors import ConflictError, ValidationError
from app.services.maintenance import MaintenanceService
from app.services.requests import RequestService
from app.services.resources import ResourceService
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


def test_phase_4_1_hardening_end_to_end(rt_engine: Engine, pg_engine: Engine) -> None:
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

        browse_role = Role(name=f"p41_browse_{suffix}")
        plain_role = Role(name=f"p41_plain_{suffix}")
        db.add_all([browse_role, plain_role])
        db.flush()
        role_ids.extend([browse_role.id, plain_role.id])
        db.add(
            RolePermission(
                role_id=browse_role.id,
                permission_id=perm_map[PERM_INVENTORY_BROWSE].id,
            )
        )

        pw_hash = hash_password(password)
        browser = User(
            full_name="Catalog Browser",
            email=f"p41-br-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        staff = User(
            full_name="Catalog Staff",
            email=f"p41-st-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain = User(
            full_name="Plain User",
            email=f"p41-pl-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([browser, staff, plain])
        db.flush()
        user_ids.extend([browser.id, staff.id, plain.id])
        browser_id, staff_id = browser.id, staff.id

        db.add_all(
            [
                UserRole(user_id=browser.id, role_id=browse_role.id),
                UserRole(user_id=plain.id, role_id=plain_role.id),
            ]
        )

        cat_active = Category(name=f"Active Cat {suffix}", slug=f"act-{suffix}", is_active=True)
        cat_inactive = Category(
            name=f"Inactive Cat {suffix}", slug=f"inact-{suffix}", is_active=False
        )
        cat_a = Category(name=f"Node A {suffix}", slug=f"node-a-{suffix}", is_active=True)
        cat_b = Category(name=f"Node B {suffix}", slug=f"node-b-{suffix}", is_active=True)
        db.add_all([cat_active, cat_inactive, cat_a, cat_b])
        db.flush()

        res_active = Resource(
            category_id=cat_active.id,
            sku=f"SECRET-SKU-{suffix}",
            name="PLA Filament",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            location="Locked Cabinet 9",
            on_hand_qty=Decimal("5.000"),
            low_stock_threshold=Decimal("1.000"),
            is_active=True,
        )
        res_inactive = Resource(
            category_id=cat_active.id,
            sku=f"OLD-SKU-{suffix}",
            name="Retired Resin",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="L",
            on_hand_qty=Decimal("3.000"),
            low_stock_threshold=Decimal("1.000"),
            is_active=False,
        )
        machine_res = Resource(
            category_id=cat_active.id,
            sku=f"MCH-{suffix}",
            name="CNC Mill",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(1),
            low_stock_threshold=Decimal(1),
            is_active=True,
        )
        inactive_machine_res = Resource(
            category_id=cat_active.id,
            sku=f"IMCH-{suffix}",
            name="Inactive Mill",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(1),
            low_stock_threshold=Decimal(1),
            is_active=False,
        )
        db.add_all([res_active, res_inactive, machine_res, inactive_machine_res])
        db.flush()

        asset_ok = ResourceAsset(
            resource_id=machine_res.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"CNC-1-{suffix}",
            status="available",
            condition="good",
            is_bookable=True,
        )
        asset_inact = ResourceAsset(
            resource_id=inactive_machine_res.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"ICNC-1-{suffix}",
            status="available",
            condition="good",
            is_bookable=True,
        )
        asset_dmg = ResourceAsset(
            resource_id=machine_res.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"CNC-DMG-{suffix}",
            status="damaged",
            condition="damaged",
            is_bookable=True,
        )
        db.add_all([asset_ok, asset_inact, asset_dmg])
        db.flush()

        # Pending request item against inactive resource (tests approve_request_item block)
        req = ResourceRequest(
            request_number=f"REQ-{suffix}",
            requester_id=browser_id,
            status="submitted",
        )
        db.add(req)
        db.flush()
        req_item = ResourceRequestItem(
            request_id=req.id,
            requester_id=browser_id,
            resource_id=res_inactive.id,
            resource_type="consumable",
            usage_mode="take_away",
            requested_qty=Decimal("1.000"),
            status="pending",
        )
        db.add(req_item)
        db.commit()

        cat_active_id, cat_inactive_id, cat_a_id, cat_b_id = (
            cat_active.id,
            cat_inactive.id,
            cat_a.id,
            cat_b.id,
        )
        browse_role_id = browse_role.id
        browse_perm_id = perm_map[PERM_INVENTORY_BROWSE].id
        res_active_id, res_inactive_id = res_active.id, res_inactive.id
        machine_res_id, inactive_machine_res_id = machine_res.id, inactive_machine_res.id
        asset_ok_id, asset_inact_id, asset_dmg_id = asset_ok.id, asset_inact.id, asset_dmg.id
        req_item_id = req_item.id

    try:
        # 1. INV-001: Student-safe catalog endpoints (permission-based, strict allowlist)
        expected_resource_keys = {
            "id",
            "category_id",
            "name",
            "description",
            "resource_type",
            "usage_mode",
            "unit_of_measure",
            "requires_approval",
            "in_stock",
            "available_qty",
        }
        expected_category_keys = {"id", "name", "slug", "description", "parent_id"}

        def _authz_snapshot(resource_id: uuid.UUID) -> tuple:
            with Session(pg_engine) as snap:
                res = snap.get(Resource, resource_id)
                assert res is not None
                counters = (
                    res.on_hand_qty,
                    res.reserved_qty,
                    res.allocated_qty,
                    res.unavailable_qty,
                    int(res.inventory_revision),
                    res.is_active,
                )
                assets = tuple(
                    snap.execute(
                        select(
                            ResourceAsset.id,
                            ResourceAsset.status,
                            ResourceAsset.condition,
                            ResourceAsset.is_bookable,
                        ).order_by(ResourceAsset.id.asc())
                    ).all()
                )
                movements = tuple(
                    snap.execute(
                        select(InventoryMovement.id).order_by(
                            InventoryMovement.id.asc()
                        )
                    ).all()
                )
                biz_audits = tuple(
                    snap.execute(
                        select(AuditLog.id)
                        .where(~AuditLog.action.like("auth.%"))
                        .order_by(AuditLog.id.asc())
                    ).all()
                )
                idems = tuple(
                    snap.execute(
                        select(IdempotencyRecord.id).order_by(
                            IdempotencyRecord.id.asc()
                        )
                    ).all()
                )
                notifs = tuple(
                    snap.execute(
                        select(Notification.id).order_by(Notification.id.asc())
                    ).all()
                )
                return (counters, assets, movements, biz_audits, idems, notifs)

        anon = _make_client(rt_engine)
        assert anon.get("/api/v1/inventory/catalog/resources").status_code == 401

        plain_c = _make_client(rt_engine)
        _login(plain_c, f"p41-pl-{suffix}@example.edu", password)
        for path in (
            "/api/v1/inventory/catalog/resources",
            f"/api/v1/inventory/catalog/resources/{res_active_id}",
            "/api/v1/inventory/catalog/categories",
        ):
            r_denied_plain = plain_c.get(path)
            assert r_denied_plain.status_code == 403, path
            assert r_denied_plain.json()["code"] == "PERMISSION_DENIED"

        br_c = _make_client(rt_engine)
        br_headers = _login(br_c, f"p41-br-{suffix}@example.edu", password)
        # Browser has inventory.browse ONLY (no inventory.read or inventory.manage)
        snap_before_br_denied = _authz_snapshot(res_active_id)
        for admin_path in (
            "/api/v1/inventory/resources",
            "/api/v1/inventory/assets",
            "/api/v1/inventory/movements",
        ):
            r_admin_denied = br_c.get(admin_path)
            assert r_admin_denied.status_code == 403, admin_path
            assert r_admin_denied.json()["code"] == "PERMISSION_DENIED"
        r_mut_denied = br_c.post(
            f"/api/v1/inventory/resources/{res_active_id}/receipts",
            json={"quantity": "1.000", "reason": "Unauthorized browse mutation"},
            headers={**br_headers, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert r_mut_denied.status_code == 403, r_mut_denied.text
        assert r_mut_denied.json()["code"] == "PERMISSION_DENIED"
        assert _authz_snapshot(res_active_id) == snap_before_br_denied

        r_cat = br_c.get("/api/v1/inventory/catalog/categories")
        assert r_cat.status_code == 200
        cat_items = r_cat.json()["items"]
        cat_ids_returned = {item["id"] for item in cat_items}
        assert str(cat_active_id) in cat_ids_returned
        assert str(cat_inactive_id) not in cat_ids_returned
        for item in cat_items:
            assert set(item.keys()) == expected_category_keys

        r_res = br_c.get("/api/v1/inventory/catalog/resources", params={"in_stock_only": "true"})
        assert r_res.status_code == 200
        items = r_res.json()["items"]
        returned_ids = {item["id"] for item in items}
        assert str(res_active_id) in returned_ids
        assert str(res_inactive_id) not in returned_ids
        for item in items:
            assert set(item.keys()) == expected_resource_keys

        # Name search must not match hidden SKU values
        r_sku_search = br_c.get(
            "/api/v1/inventory/catalog/resources",
            params={"q": "SECRET-SKU"},
        )
        assert r_sku_search.status_code == 200
        assert r_sku_search.json()["items"] == []
        assert r_sku_search.json()["total"] == 0

        # Inactive detail returns 404; active detail uses exact 10-field allowlist
        assert br_c.get(f"/api/v1/inventory/catalog/resources/{res_inactive_id}").status_code == 404
        r_detail = br_c.get(f"/api/v1/inventory/catalog/resources/{res_active_id}")
        assert r_detail.status_code == 200
        assert set(r_detail.json().keys()) == expected_resource_keys

        # Explicit revocation and re-grant of inventory.browse on same authenticated session
        snap_before_revoke = _authz_snapshot(res_active_id)
        with Session(pg_engine) as db:
            db.execute(
                delete(RolePermission).where(
                    RolePermission.role_id == browse_role_id,
                    RolePermission.permission_id == browse_perm_id,
                )
            )
            db.commit()
        for path in (
            "/api/v1/inventory/catalog/resources",
            f"/api/v1/inventory/catalog/resources/{res_active_id}",
            "/api/v1/inventory/catalog/categories",
        ):
            r_revoked = br_c.get(path)
            assert r_revoked.status_code == 403, path
            assert r_revoked.json()["code"] == "PERMISSION_DENIED"
        assert _authz_snapshot(res_active_id) == snap_before_revoke

        with Session(pg_engine) as db:
            db.add(RolePermission(role_id=browse_role_id, permission_id=browse_perm_id))
            db.commit()
        for path in (
            "/api/v1/inventory/catalog/resources",
            f"/api/v1/inventory/catalog/resources/{res_active_id}",
            "/api/v1/inventory/catalog/categories",
        ):
            assert br_c.get(path).status_code == 200, path

        # 2. INV-003: Asset condition/status/bookability invariants
        with Session(rt_engine) as db:
            with pytest.raises(ConflictError, match="damaged or unusable"):
                AssetService.update_asset_metadata(
                    db,
                    asset_id=asset_ok_id,
                    actor_id=staff_id,
                    condition="damaged",
                )
            db.rollback()

            # Damage report resolve without restored_condition must NOT restore damaged asset
            dmg = DamageReportService.create_damage_report(
                db,
                resource_id=inactive_machine_res_id,  # even on inactive resource (allowed intake)
                reported_by=staff_id,
                severity="low",
                description="Historical scratch",
            )
            db.commit()
            assert dmg.id is not None

            dmg2 = DamageReportService.create_damage_report(
                db,
                resource_id=machine_res_id,
                asset_id=asset_dmg_id,
                reported_by=staff_id,
                severity="medium",
                description="Spindle damage",
            )
            db.commit()

            resolved_no_cond = DamageReportService.resolve_damage_report(
                db,
                damage_report_id=dmg2.id,
                resolved_by=staff_id,
                status="resolved",
                resolution_notes="Fixed but condition not explicitly confirmed",
                restore_asset_if_clear=True,
            )
            db.commit()
            assert resolved_no_cond.status == "resolved"
            assert (
                db.execute(select(ResourceAsset.status).where(ResourceAsset.id == asset_dmg_id))
                .scalar_one()
                == "damaged"
            )

            # Maintenance completion with restored_condition='good' restores cleanly
            now = datetime.now(UTC)
            maint = MaintenanceService.schedule_maintenance(
                db,
                resource_id=machine_res_id,
                asset_id=asset_dmg_id,
                created_by=staff_id,
                maintenance_type="corrective",
                description="Replace spindle",
                scheduled_start=now + timedelta(hours=1),
                scheduled_end=now + timedelta(hours=2),
            )
            db.commit()
            MaintenanceService.complete_maintenance(
                db,
                maintenance_id=maint.id,
                actual_start=now,
                actual_end=now + timedelta(minutes=30),
                completion_notes="Replaced spindle",
                inspection_outcome="passed",
                inspected_by=staff_id,
                inspected_at=now + timedelta(minutes=35),
                restored_condition="good",
            )
            db.commit()
            restored = db.execute(
                select(ResourceAsset.status, ResourceAsset.condition).where(
                    ResourceAsset.id == asset_dmg_id
                )
            ).one()
            assert restored == ("available", "good")

        # 3. INV-004: Inactive-resource guards across outbound workflows
        with Session(rt_engine) as db:
            with pytest.raises(ConflictError, match="inactive"):
                RequestService.approve_request_item(
                    db,
                    request_item_id=req_item_id,
                    reviewer_id=staff_id,
                    approve_qty=Decimal("1.000"),
                )
            db.rollback()

            with pytest.raises(ConflictError, match="inactive"):
                AllocationService.create_direct_allocation(
                    db,
                    resource_id=res_inactive_id,
                    allocated_by=staff_id,
                    allocated_to=browser_id,
                    allocated_qty=Decimal("1.000"),
                    notes="Should fail inactive",
                )
            db.rollback()

            with pytest.raises(ConflictError, match="inactive"):
                BookingService.create_booking(
                    db,
                    booking_number=f"BK-{suffix}",
                    asset_id=asset_inact_id,
                    user_id=browser_id,
                    start_time=now + timedelta(hours=4),
                    end_time=now + timedelta(hours=5),
                )
            db.rollback()

            with pytest.raises(ConflictError, match="inactive"):
                AssetService.register_asset(
                    db,
                    resource_id=inactive_machine_res_id,
                    actor_id=staff_id,
                    asset_tag=f"NEW-INACT-{suffix}",
                )
            db.rollback()

        # 4. INV-016: unit_of_measure editable before movements, blocked after first movement
        with Session(rt_engine) as db:
            updated = ResourceService.update_resource(
                db,
                resource_id=res_active_id,
                actor_id=staff_id,
                unit_of_measure="lb",
            )
            db.commit()
            assert updated.unit_of_measure == "lb"

            ResourceService.record_stock_receipt(
                db,
                resource_id=res_active_id,
                actor_id=staff_id,
                quantity=Decimal("1.000"),
                reason="First movement",
            )
            db.commit()

            with pytest.raises(ConflictError, match="unit_of_measure"):
                ResourceService.update_resource(
                    db,
                    resource_id=res_active_id,
                    actor_id=staff_id,
                    unit_of_measure="g",
                )
            db.rollback()

        # 5. INV-020: Concurrent category hierarchy moves cannot create a 2-node cycle
        def _move(child_id: uuid.UUID, new_parent_id: uuid.UUID) -> str:
            with Session(rt_engine) as db:
                try:
                    CategoryService.set_parent(
                        db,
                        category_id=child_id,
                        parent_id=new_parent_id,
                        actor_id=staff_id,
                    )
                    db.commit()
                    return "ok"
                except ValidationError:
                    db.rollback()
                    return "cycle_rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_move, cat_a_id, cat_b_id)
            f2 = pool.submit(_move, cat_b_id, cat_a_id)
            results = sorted([f1.result(), f2.result()])

        assert results == ["cycle_rejected", "ok"]
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(Notification))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(BookingEvent))
            cl.execute(delete(MachineBooking))
            cl.execute(delete(MaintenanceRecord))
            cl.execute(delete(DamageReport))
            cl.execute(delete(ResourceRequestItem))
            cl.execute(delete(ResourceRequest))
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
