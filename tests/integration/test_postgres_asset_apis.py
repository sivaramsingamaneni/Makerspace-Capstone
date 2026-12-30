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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
        duplicate_tag = c.post(
            f"/api/v1/inventory/resources/{machine_res_id}/assets",
            json={"asset_tag": f"LSR-01-{suffix}"},
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert duplicate_tag.status_code == 409
        assert duplicate_tag.json()["code"] == "DUPLICATE_IDENTIFIER"
        duplicate_serial = c.post(
            f"/api/v1/inventory/resources/{machine_res_id}/assets",
            json={"asset_tag": f"LSR-02-{suffix}", "serial_number": f"SN-001-{suffix}"},
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert duplicate_serial.status_code == 409
        assert duplicate_serial.json()["code"] == "DUPLICATE_IDENTIFIER"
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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
        booked_retirement = c.post(
            f"/api/v1/inventory/assets/{asset1_id}/retire",
            json={"reason": "Try retire while booked"},
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert booked_retirement.status_code == 409
        assert booked_retirement.json()["code"] == "LIFECYCLE_CONFLICT"
        with Session(pg_engine) as db:
            db.execute(delete(MachineBooking).where(MachineBooking.id == bk_id))
            db.commit()

        # 5c. Active allocation blocks retirement -> 409 (using tool_res)
        r_tool = c.post(
            f"/api/v1/inventory/resources/{tool_res_id}/assets",
            json={"asset_tag": f"DRL-01-{suffix}"},
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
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


@pytest.mark.parametrize("conflict_field", ["asset_tag", "serial_number"])
def test_concurrent_asset_registration_uniqueness_fallback(
    rt_engine: Engine,
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    conflict_field: str,
) -> None:
    """Deterministic PostgreSQL race across two parent resources and two request keys.

    Forces both concurrent registrations past the prechecks so PostgreSQL's unique
    constraint (``uq_resource_assets_asset_tag`` / ``uq_resource_assets_serial_number``)
    rejects the losing insert, verifying ``_recover_inventory_retry`` emits
    ``409 DUPLICATE_IDENTIFIER`` with zero partial loser effects.
    """
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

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

        role = Role(name=f"p463_race_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        mgr = User(
            full_name="Race Manager",
            email=f"p463-race-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(mgr)
        db.flush()
        user_ids.append(mgr.id)
        db.add(UserRole(user_id=mgr.id, role_id=role.id))

        cat = Category(name=f"P463 Cat {suffix}", slug=f"p463-{suffix}")
        db.add(cat)
        db.flush()
        res_a = Resource(
            category_id=cat.id,
            sku=f"P463-A-{suffix}",
            name="Machine A",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(0),
        )
        res_b = Resource(
            category_id=cat.id,
            sku=f"P463-B-{suffix}",
            name="Machine B",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(0),
        )
        db.add_all([res_a, res_b])
        db.commit()
        res_a_id, res_b_id = res_a.id, res_b.id

    try:
        c_a = _make_client(rt_engine)
        c_b = _make_client(rt_engine)
        h_a = _login(c_a, f"p463-race-{suffix}@example.edu", password)
        h_b = _login(c_b, f"p463-race-{suffix}@example.edu", password)

        shared_tag = f"RACE-TAG-{suffix}"
        shared_serial = f"RACE-SN-{suffix}"
        key_a = f"race-a-{suffix}"
        key_b = f"race-b-{suffix}"
        payload_a = (
            {"asset_tag": shared_tag, "reason": "Race A"}
            if conflict_field == "asset_tag"
            else {"asset_tag": f"UNIQ-A-{suffix}", "serial_number": shared_serial, "reason": "A"}
        )
        payload_b = (
            {"asset_tag": shared_tag, "reason": "Race B"}
            if conflict_field == "asset_tag"
            else {"asset_tag": f"UNIQ-B-{suffix}", "serial_number": shared_serial, "reason": "B"}
        )

        barrier = Barrier(2, timeout=10)
        orig_add = Session.add

        def _sync_add(self: Session, instance: object, *args, **kwargs) -> None:
            if isinstance(instance, ResourceAsset):
                barrier.wait(timeout=10)
            orig_add(self, instance, *args, **kwargs)

        def _submit(item):
            client, headers, res_id, payload, key = item
            return (
                res_id,
                key,
                payload,
                client.post(
                    f"/api/v1/inventory/resources/{res_id}/assets",
                    json=payload,
                    headers={**headers, "Idempotency-Key": key},
                ),
            )

        with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
            patch.setattr(Session, "add", _sync_add)
            futures = [
                pool.submit(_submit, (c_a, h_a, res_a_id, payload_a, key_a)),
                pool.submit(_submit, (c_b, h_b, res_b_id, payload_b, key_b)),
            ]
            outcomes = [f.result(timeout=20) for f in futures]

        assert sorted(r.status_code for _, _, _, r in outcomes) == [201, 409]
        winner = next(o for o in outcomes if o[3].status_code == 201)
        loser = next(o for o in outcomes if o[3].status_code == 409)
        win_res_id, win_key, win_payload, win_resp = winner
        lose_res_id, lose_key, _lose_payload, lose_resp = loser

        assert lose_resp.json()["code"] == "DUPLICATE_IDENTIFIER"
        assert "uq_resource_assets_asset_tag" not in lose_resp.text
        assert "uq_resource_assets_serial_number" not in lose_resp.text

        with Session(pg_engine) as chk:
            if conflict_field == "asset_tag":
                assets = chk.scalars(
                    select(ResourceAsset).where(ResourceAsset.asset_tag == shared_tag)
                ).all()
            else:
                assets = chk.scalars(
                    select(ResourceAsset).where(ResourceAsset.serial_number == shared_serial)
                ).all()
            assert len(assets) == 1
            assert assets[0].resource_id == win_res_id

            win_res = chk.get(Resource, win_res_id)
            lose_res = chk.get(Resource, lose_res_id)
            assert win_res.on_hand_qty == Decimal(1)
            assert win_res.inventory_revision == 1
            assert lose_res.on_hand_qty == Decimal(0)
            assert lose_res.inventory_revision == 0

            mvs = chk.scalars(select(InventoryMovement)).all()
            assert len(mvs) == 1
            assert mvs[0].resource_id == win_res_id

            audits = chk.scalars(
                select(AuditLog).where(AuditLog.action == "asset.registered")
            ).all()
            assert len(audits) == 1

            idem_keys = chk.scalars(select(IdempotencyRecord.idempotency_key)).all()
            assert idem_keys == [win_key]
            assert lose_key not in idem_keys

        # Winner replay returns exact original result.
        win_client, win_headers = (c_a, h_a) if win_res_id == res_a_id else (c_b, h_b)
        replay = win_client.post(
            f"/api/v1/inventory/resources/{win_res_id}/assets",
            json=win_payload,
            headers={**win_headers, "Idempotency-Key": win_key},
        )
        assert replay.status_code == 200
        assert replay.json() == {**win_resp.json(), "replayed": True}
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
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


def _asset_state_snapshot(
    pg_engine: Engine,
    resource_id: uuid.UUID,
    asset_id: uuid.UUID,
) -> tuple:
    """Capture complete asset row, parent counters/revision/active flag, ledger, audits, and durable rows."""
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
        asset_row = db.execute(
            select(*asset_cols).where(ResourceAsset.id == asset_id)
        ).one()
        mv_cols = [
            getattr(InventoryMovement, attr.key)
            for attr in sa_inspect(InventoryMovement).column_attrs
        ]
        movements = tuple(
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
        durable = tuple(
            db.execute(
                select(
                    IdempotencyRecord.id,
                    IdempotencyRecord.actor_id,
                    IdempotencyRecord.operation,
                    IdempotencyRecord.target_type,
                    IdempotencyRecord.target_id,
                    IdempotencyRecord.idempotency_key,
                    IdempotencyRecord.request_hash,
                    IdempotencyRecord.response_status,
                    IdempotencyRecord.response_body,
                    IdempotencyRecord.expires_at,
                ).order_by(IdempotencyRecord.created_at.asc(), IdempotencyRecord.id.asc())
            ).all()
        )
        return (counters, tuple(asset_row), movements, audits, durable)


def test_phase_4_8_3l_b1_metadata_patch_integrity(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-B.1 PostgreSQL acceptance for asset metadata PATCH integrity."""
    from datetime import date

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

        role = Role(name=f"lb1_meta_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        mgr = User(
            full_name="Metadata Manager",
            email=f"lb1-meta-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(mgr)
        db.flush()
        user_ids.append(mgr.id)
        db.add(UserRole(user_id=mgr.id, role_id=role.id))

        cat = Category(name=f"LB1 Meta Cat {suffix}", slug=f"lb1-meta-{suffix}")
        db.add(cat)
        db.flush()

        parents: dict[tuple[str, bool], tuple[uuid.UUID, str]] = {}
        unsafe_assets: list[tuple[uuid.UUID, uuid.UUID, str, str, bool]] = []
        terminal_assets: list[tuple[uuid.UUID, uuid.UUID, str]] = []
        for rtype, mode in (("asset", "onsite_only"), ("reusable_tool", "take_away")):
            for is_active in (True, False):
                res = Resource(
                    category_id=cat.id,
                    sku=f"LBM-{rtype[:1].upper()}{int(is_active)}-{suffix}",
                    name=f"Meta {rtype} {is_active}",
                    resource_type=rtype,
                    usage_mode=mode,
                    unit_of_measure="unit",
                    on_hand_qty=Decimal(4),
                    unavailable_qty=Decimal(2),
                    inventory_revision=3,
                    low_stock_threshold=Decimal(0),
                    is_active=is_active,
                )
                db.add(res)
                db.flush()
                parents[(rtype, is_active)] = (res.id, mode)
                for cond in ("damaged", "unusable"):
                    a = ResourceAsset(
                        resource_id=res.id,
                        resource_type=rtype,
                        usage_mode=mode,
                        asset_tag=f"LBM-{rtype[:1]}-{int(is_active)}-{cond[:3]}-{suffix}",
                        serial_number=f"LBSN-{rtype[:1]}-{int(is_active)}-{cond[:3]}-{suffix}",
                        status="damaged" if cond == "damaged" else "maintenance",
                        condition=cond,
                        is_bookable=False,
                        location="Cage A",
                        notes="Keep safe",
                    )
                    db.add(a)
                    db.flush()
                    unsafe_assets.append((res.id, a.id, rtype, cond, is_active))
                if is_active:
                    for term_status in ("lost", "retired"):
                        ta = ResourceAsset(
                            resource_id=res.id,
                            resource_type=rtype,
                            usage_mode=mode,
                            asset_tag=f"LBM-{rtype[:1]}-{term_status}-{suffix}",
                            status=term_status,
                            condition="good",
                            is_bookable=False,
                        )
                        db.add(ta)
                        db.flush()
                        terminal_assets.append((res.id, ta.id, term_status))

        # Operational assets for legitimate edits, omission/null preservation, and null clearing.
        op_bookable = ResourceAsset(
            resource_id=parents[("asset", True)][0],
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"LBM-OP-A-{suffix}",
            serial_number=f"LBSN-OP-A-{suffix}",
            status="available",
            condition="new",
            is_bookable=True,
            max_booking_duration_minutes=90,
            location="Bay 2",
            purchased_at=date(2025, 6, 1),
            notes="Initial note",
        )
        op_tool = ResourceAsset(
            resource_id=parents[("reusable_tool", True)][0],
            resource_type="reusable_tool",
            usage_mode="take_away",
            asset_tag=f"LBM-OP-T-{suffix}",
            status="available",
            condition="good",
            is_bookable=False,
            location="Shelf 3",
        )
        db.add_all([op_bookable, op_tool])
        db.commit()
        op_bookable_res_id = parents[("asset", True)][0]
        op_bookable_id = op_bookable.id
        op_tool_id = op_tool.id

    try:
        c = _make_client(rt_engine)
        h = _login(c, f"lb1-meta-{suffix}@example.edu", password)

        # 1. Unsafe -> operational transitions blocked across both types, active/inactive parents.
        for res_id, asset_id, rtype, _cond, _is_active in unsafe_assets:
            before = _asset_state_snapshot(pg_engine, res_id, asset_id)
            for target_cond in ("new", "good", "fair"):
                # Condition-only PATCH.
                r_cond = c.patch(
                    f"/api/v1/inventory/assets/{asset_id}",
                    json={"condition": target_cond},
                    headers=h,
                )
                assert r_cond.status_code == 409, r_cond.text
                assert r_cond.json()["code"] == "LIFECYCLE_CONFLICT"
                assert _asset_state_snapshot(pg_engine, res_id, asset_id) == before

            if rtype == "asset":
                # Combined condition + bookability PATCH.
                r_comb = c.patch(
                    f"/api/v1/inventory/assets/{asset_id}",
                    json={"condition": "good", "is_bookable": True},
                    headers=h,
                )
                assert r_comb.status_code == 409, r_comb.text
                assert r_comb.json()["code"] == "LIFECYCLE_CONFLICT"
                assert _asset_state_snapshot(pg_engine, res_id, asset_id) == before

                # Condition-first sequential bypass attempt.
                for step_payload in ({"condition": "good"}, {"is_bookable": True}):
                    r_seq1 = c.patch(
                        f"/api/v1/inventory/assets/{asset_id}",
                        json=step_payload,
                        headers=h,
                    )
                    assert r_seq1.status_code == 409, r_seq1.text
                    assert r_seq1.json()["code"] == "LIFECYCLE_CONFLICT"
                    assert _asset_state_snapshot(pg_engine, res_id, asset_id) == before

                # Bookability-first sequential bypass attempt.
                for step_payload in ({"is_bookable": True}, {"condition": "fair"}):
                    r_seq2 = c.patch(
                        f"/api/v1/inventory/assets/{asset_id}",
                        json=step_payload,
                        headers=h,
                    )
                    assert r_seq2.status_code == 409, r_seq2.text
                    assert r_seq2.json()["code"] == "LIFECYCLE_CONFLICT"
                    assert _asset_state_snapshot(pg_engine, res_id, asset_id) == before

        # 2. Terminal lost/retired assets reject metadata edits with zero mutation.
        for res_id, ta_id, _status in terminal_assets:
            before_t = _asset_state_snapshot(pg_engine, res_id, ta_id)
            r_t = c.patch(
                f"/api/v1/inventory/assets/{ta_id}",
                json={"condition": "fair", "location": "Scrap"},
                headers=h,
            )
            assert r_t.status_code == 409, r_t.text
            assert r_t.json()["code"] == "LIFECYCLE_CONFLICT"
            assert _asset_state_snapshot(pg_engine, res_id, ta_id) == before_t

        # 3. Legitimate operational edits, omission/null preservation, and explicit null clearing.
        r_good = c.patch(
            f"/api/v1/inventory/assets/{op_bookable_id}",
            json={"condition": "good"},
            headers=h,
        )
        assert r_good.status_code == 200, r_good.text
        assert r_good.json()["condition"] == "good"

        r_preserve = c.patch(
            f"/api/v1/inventory/assets/{op_bookable_id}",
            json={"condition": None, "is_bookable": None, "location": "Bay 9"},
            headers=h,
        )
        assert r_preserve.status_code == 200, r_preserve.text
        assert r_preserve.json()["condition"] == "good"
        assert r_preserve.json()["is_bookable"] is True
        assert r_preserve.json()["location"] == "Bay 9"

        r_fair = c.patch(
            f"/api/v1/inventory/assets/{op_bookable_id}",
            json={
                "condition": "fair",
                "serial_number": None,
                "max_booking_duration_minutes": None,
                "location": None,
                "purchased_at": None,
                "notes": None,
            },
            headers=h,
        )
        assert r_fair.status_code == 200, r_fair.text
        body_fair = r_fair.json()
        assert body_fair["condition"] == "fair"
        assert body_fair["serial_number"] is None
        assert body_fair["max_booking_duration_minutes"] is None
        assert body_fair["location"] is None
        assert body_fair["purchased_at"] is None
        assert body_fair["is_bookable"] is True
        with Session(pg_engine) as chk:
            assert chk.get(ResourceAsset, op_bookable_id).notes is None
            assert chk.get(Resource, op_bookable_res_id).inventory_revision == 3

        r_tool_upd = c.patch(
            f"/api/v1/inventory/assets/{op_tool_id}",
            json={"condition": "fair", "location": "Van 1"},
            headers=h,
        )
        assert r_tool_upd.status_code == 200, r_tool_upd.text
        assert r_tool_upd.json()["condition"] == "fair"
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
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


def test_phase_4_8_3l_b1_inactive_parent_retirement(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-B.1 PostgreSQL acceptance for inactive-parent retirement & blockers."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC)
    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []
    targets: list[tuple[str, uuid.UUID, uuid.UUID]] = []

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

        role = Role(name=f"lb1_ret_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        mgr = User(
            full_name="Inactive Retire Manager",
            email=f"lb1-ret-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(mgr)
        db.flush()
        mgr_id = mgr.id
        user_ids.append(mgr_id)
        db.add(UserRole(user_id=mgr_id, role_id=role.id))

        cat = Category(name=f"LB1 Ret Cat {suffix}", slug=f"lb1-ret-{suffix}")
        db.add(cat)
        db.flush()

        for rtype, mode, bookable, dur in (
            ("asset", "onsite_only", True, 120),
            ("reusable_tool", "take_away", False, None),
        ):
            res = Resource(
                category_id=cat.id,
                sku=f"LBR-{rtype[:1].upper()}-{suffix}",
                name=f"Inactive {rtype}",
                resource_type=rtype,
                usage_mode=mode,
                unit_of_measure="unit",
                on_hand_qty=Decimal(1),
                reserved_qty=Decimal(0),
                allocated_qty=Decimal(0),
                unavailable_qty=Decimal(0),
                inventory_revision=2,
                low_stock_threshold=Decimal(0),
                is_active=False,
            )
            db.add(res)
            db.flush()
            asset = ResourceAsset(
                resource_id=res.id,
                resource_type=rtype,
                usage_mode=mode,
                asset_tag=f"LBR-TAG-{rtype[:1]}-{suffix}",
                status="available",
                condition="good",
                is_bookable=bookable,
                max_booking_duration_minutes=dur,
            )
            db.add(asset)
            db.flush()
            targets.append((rtype, res.id, asset.id))
        db.commit()

    try:
        c = _make_client(rt_engine)
        h = _login(c, f"lb1-ret-{suffix}@example.edu", password)

        # 1. Verify existing blockers on inactive-parent assets preserve state.
        asset_rtype, asset_res_id, asset_id = targets[0]
        tool_rtype, tool_res_id, tool_id = targets[1]
        for label, seed_fn, cleanup_fn, target_res_id, target_asset_id in (
            (
                "active_alloc",
                lambda db: db.add(
                    ResourceAllocation(
                        allocation_source="direct_staff",
                        resource_id=tool_res_id,
                        resource_type=tool_rtype,
                        usage_mode="take_away",
                        asset_id=tool_id,
                        allocated_by=mgr_id,
                        allocated_to=mgr_id,
                        allocated_qty=Decimal(1),
                        status="active",
                        notes="Active blocker",
                    )
                ),
                lambda db: db.execute(delete(ResourceAllocation)),
                tool_res_id,
                tool_id,
            ),
            (
                "pending_booking",
                lambda db: db.add(
                    MachineBooking(
                        booking_number=f"LBR-BK-{suffix}",
                        asset_id=asset_id,
                        user_id=mgr_id,
                        start_time=now + timedelta(hours=2),
                        end_time=now + timedelta(hours=3),
                        status="pending",
                    )
                ),
                lambda db: db.execute(delete(MachineBooking)),
                asset_res_id,
                asset_id,
            ),
            (
                "planned_maint",
                lambda db: db.add(
                    MaintenanceRecord(
                        resource_id=asset_res_id,
                        resource_type=asset_rtype,
                        asset_id=asset_id,
                        maintenance_type="preventive",
                        status="planned",
                        quantity_affected=Decimal(1),
                        description="Planned blocker",
                        scheduled_start=now + timedelta(days=1),
                        scheduled_end=now + timedelta(days=1, hours=2),
                        created_by=mgr_id,
                    )
                ),
                lambda db: db.execute(delete(MaintenanceRecord)),
                asset_res_id,
                asset_id,
            ),
            (
                "open_damage",
                lambda db: db.add(
                    DamageReport(
                        resource_id=asset_res_id,
                        resource_type=asset_rtype,
                        asset_id=asset_id,
                        reported_by=mgr_id,
                        quantity_affected=Decimal(1),
                        severity="medium",
                        status="open",
                        description="Damage blocker",
                    )
                ),
                lambda db: db.execute(delete(DamageReport)),
                asset_res_id,
                asset_id,
            ),
        ):
            with Session(pg_engine) as db:
                seed_fn(db)
                db.commit()
            before_blk = _asset_state_snapshot(pg_engine, target_res_id, target_asset_id)
            r_blk = c.post(
                f"/api/v1/inventory/assets/{target_asset_id}/retire",
                json={"reason": f"Blocked by {label}"},
                headers={**h, "Idempotency-Key": f"blk-{label}-{suffix}"},
            )
            assert r_blk.status_code == 409, f"{label}: {r_blk.text}"
            assert r_blk.json()["code"] == "LIFECYCLE_CONFLICT"
            assert _asset_state_snapshot(pg_engine, target_res_id, target_asset_id) == before_blk
            with Session(pg_engine) as db:
                cleanup_fn(db)
                db.commit()

        # 2. Succeed on both inactive parents once clear; check replay, W11, and repeat new key.
        for rtype, res_id, aid in targets:
            ret_key = f"lbr-ok-{rtype[:1]}-{suffix}"
            before_ok = _asset_state_snapshot(pg_engine, res_id, aid)
            r_ok = c.post(
                f"/api/v1/inventory/assets/{aid}/retire",
                json={"reason": "Decommission inactive parent"},
                headers={**h, "Idempotency-Key": ret_key},
            )
            assert r_ok.status_code == 200, r_ok.text
            orig = r_ok.json()
            assert orig["replayed"] is False
            assert orig["asset"]["status"] == "retired"
            assert orig["asset"]["is_bookable"] is False
            assert orig["asset"]["max_booking_duration_minutes"] is None
            assert orig["resource"]["is_active"] is False
            assert Decimal(orig["resource"]["on_hand_qty"]) == Decimal(0)
            assert orig["resource"]["inventory_revision"] == "3"
            assert orig["movement"]["movement_type"] == "retirement_disposal"
            assert orig["movement"]["asset_id"] == str(aid)
            assert Decimal(orig["movement"]["quantity"]) == Decimal(1)

            after_ok = _asset_state_snapshot(pg_engine, res_id, aid)
            assert after_ok[0] == (Decimal(0), Decimal(0), Decimal(0), Decimal(0), 3, False)
            assert len(after_ok[2]) == len(before_ok[2]) + 1
            assert len(after_ok[3]) == len(before_ok[3]) + 1
            assert after_ok[3][-1][2] == "asset.retired"
            assert len(after_ok[4]) == len(before_ok[4]) + 1
            assert after_ok[4][-1][9] is None  # expires_at stays None

            # Exact historical replay.
            r_rep = c.post(
                f"/api/v1/inventory/assets/{aid}/retire",
                json={"reason": "Decommission inactive parent"},
                headers={**h, "Idempotency-Key": ret_key},
            )
            assert r_rep.status_code == 200, r_rep.text
            assert r_rep.json() == {**orig, "replayed": True}
            assert _asset_state_snapshot(pg_engine, res_id, aid) == after_ok

            # W11 original outcome recovery.
            r_w11 = c.get(
                "/api/v1/inventory/operations/asset_retire/outcome",
                params={"target_id": str(aid)},
                headers={**h, "Idempotency-Key": ret_key},
            )
            assert r_w11.status_code == 200, r_w11.text
            assert r_w11.headers.get("cache-control") == "no-store"
            assert r_w11.json() == {
                "operation": "asset_retire",
                "outcome": "committed",
                "target_type": "resource_asset",
                "target_id": str(aid),
                "original_status": 200,
                "original_response": orig,
            }
            assert _asset_state_snapshot(pg_engine, res_id, aid) == after_ok

            # New key cannot retire already retired asset.
            r_again = c.post(
                f"/api/v1/inventory/assets/{aid}/retire",
                json={"reason": "Retire again"},
                headers={**h, "Idempotency-Key": f"lbr-again-{rtype[:1]}-{suffix}"},
            )
            assert r_again.status_code == 409, r_again.text
            assert r_again.json()["code"] == "LIFECYCLE_CONFLICT"
            assert _asset_state_snapshot(pg_engine, res_id, aid) == after_ok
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
