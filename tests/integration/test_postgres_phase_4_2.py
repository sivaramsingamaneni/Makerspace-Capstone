"""PostgreSQL runtime integration tests for Phase 4.2 (INV-002 & INV-005).

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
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
    IdempotencyRecord,
    InventoryMovement,
    Permission,
    Resource,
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
from sqlalchemy.exc import ProgrammingError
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


def test_phase_4_2_inventory_revision_and_durable_idempotency(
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

        mgr_role = Role(name=f"p42_mgr_{suffix}")
        db.add(mgr_role)
        db.flush()
        role_ids.append(mgr_role.id)
        db.add_all(
            [
                RolePermission(role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
            ]
        )

        pw_hash = hash_password(password)
        mgr1 = User(
            full_name="Manager One",
            email=f"p42-m1-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        mgr2 = User(
            full_name="Manager Two",
            email=f"p42-m2-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr1, mgr2])
        db.flush()
        user_ids.extend([mgr1.id, mgr2.id])
        db.add_all(
            [
                UserRole(user_id=mgr1.id, role_id=mgr_role.id),
                UserRole(user_id=mgr2.id, role_id=mgr_role.id),
            ]
        )

        cat = Category(name=f"P42 Cat {suffix}", slug=f"p42-{suffix}")
        db.add(cat)
        db.flush()

        cons1 = Resource(
            category_id=cat.id,
            sku=f"P42-C1-{suffix}",
            name="Resin A",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="L",
            low_stock_threshold=Decimal("1.000"),
        )
        cons2 = Resource(
            category_id=cat.id,
            sku=f"P42-C2-{suffix}",
            name="Resin B",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="L",
            low_stock_threshold=Decimal("1.000"),
        )
        machine = Resource(
            category_id=cat.id,
            sku=f"P42-M1-{suffix}",
            name="Prusa Printer",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons1, cons2, machine])
        db.commit()
        cons1_id, cons2_id, machine_id = cons1.id, cons2.id, machine.id

    try:
        c1 = _make_client(rt_engine)
        h1 = _login(c1, f"p42-m1-{suffix}@example.edu", password)

        # 1. Starts at inventory_revision = "0"
        initial = c1.get(f"/api/v1/inventory/resources/{cons1_id}").json()
        assert initial["inventory_revision"] == "0"

        # Metadata-only PATCH does NOT bump inventory_revision
        upd = c1.patch(
            f"/api/v1/inventory/resources/{cons1_id}",
            json={"location": "Rack 4"},
            headers=h1,
        ).json()
        assert upd["inventory_revision"] == "0"

        # Excess decimal precision (>3 places) rejected -> 422
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons1_id}/receipts",
                json={"quantity": "1.2345", "reason": "Too precise"},
                headers=h1,
            ).status_code
            == 422
        )

        # 2. Receipt with idempotency_key bumps revision 0 -> 1
        rcpt_key = f"rcpt-42-{suffix}"
        r1 = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={
                "quantity": "10.5",
                "reason": "Initial PO",
                "expected_revision": "0",
                "idempotency_key": rcpt_key,
            },
            headers=h1,
        )
        assert r1.status_code == 201, r1.text
        assert r1.json()["resource"]["inventory_revision"] == "1"
        assert r1.json()["replayed"] is False

        # Equivalent decimal "10.500" replays 200 OK even via a brand-new client (restart sim)
        c1_restart = _make_client(rt_engine)
        h1_restart = _login(c1_restart, f"p42-m1-{suffix}@example.edu", password)
        r1_rep = c1_restart.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={
                "quantity": "10.500",
                "reason": "Initial PO",
                "expected_revision": "0",
                "idempotency_key": rcpt_key,
            },
            headers=h1_restart,
        )
        assert r1_rep.status_code == 200, r1_rep.text
        assert r1_rep.json()["replayed"] is True
        assert r1_rep.json()["movement"]["id"] == r1.json()["movement"]["id"]
        assert _count_movements(pg_engine, cons1_id) == 1

        # Cross-target reuse -> 409
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons2_id}/receipts",
                json={
                    "quantity": "10.500",
                    "reason": "Initial PO",
                    "expected_revision": "0",
                    "idempotency_key": rcpt_key,
                },
                headers=h1,
            ).status_code
            == 409
        )

        # Conflicting payload reuse -> 409
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons1_id}/receipts",
                json={
                    "quantity": "11.000",
                    "reason": "Initial PO",
                    "expected_revision": "0",
                    "idempotency_key": rcpt_key,
                },
                headers=h1,
            ).status_code
            == 409
        )

        # Different actor reusing same idempotency_key is isolated (allowed)
        c2 = _make_client(rt_engine)
        h2 = _login(c2, f"p42-m2-{suffix}@example.edu", password)
        r_m2 = c2.post(
            f"/api/v1/inventory/resources/{cons2_id}/receipts",
            json={
                "quantity": "5.000",
                "reason": "Actor 2 PO",
                "idempotency_key": rcpt_key,
            },
            headers=h2,
        )
        assert r_m2.status_code == 201, r_m2.text

        # Stale expected_revision on adjustment -> 409, no movement, no revision bump
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons1_id}/adjustments",
                json={
                    "movement_type": "consumable_adjustment",
                    "quantity_delta": "-1.000",
                    "reason": "Stale attempt",
                    "expected_revision": "0",
                },
                headers=h1,
            ).status_code
            == 409
        )
        assert _count_movements(pg_engine, cons1_id) == 1

        # 3. Physical count: zero-diff keeps revision & writes NO movement
        pc_zero = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.500",
                "expected_revision": "1",
                "reason": "Verified shelf",
                "idempotency_key": f"pc-zero-{suffix}",
            },
            headers=h1,
        )
        assert pc_zero.status_code == 200, pc_zero.text
        assert pc_zero.json()["no_change"] is True
        assert pc_zero.json()["movement"] is None
        assert pc_zero.json()["resource"]["inventory_revision"] == "1"
        assert _count_movements(pg_engine, cons1_id) == 1

        # Two concurrent physical counts with same expected_revision=1 -> 1 succeeds, 1 gets 409
        def _count(qty: str, key: str) -> int:
            tc = _make_client(rt_engine)
            th = _login(tc, f"p42-m1-{suffix}@example.edu", password)
            return tc.post(
                f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
                json={
                    "counted_quantity": qty,
                    "expected_revision": "1",
                    "reason": f"Concurrent count {qty}",
                    "idempotency_key": key,
                },
                headers=th,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_count, "8.000", f"pc-c1-{suffix}")
            f2 = pool.submit(_count, "9.000", f"pc-c2-{suffix}")
            assert sorted([f1.result(), f2.result()]) == [201, 409]

        assert (
            c1.get(f"/api/v1/inventory/resources/{cons1_id}").json()["inventory_revision"] == "2"
        )

        # 4. Asset registration & retirement durable replay + concurrent duplicate
        reg_key = f"reg-dup-{suffix}"
        def _reg() -> tuple[int, bool]:
            tc = _make_client(rt_engine)
            th = _login(tc, f"p42-m1-{suffix}@example.edu", password)
            resp = tc.post(
                f"/api/v1/inventory/resources/{machine_id}/assets",
                json={
                    "asset_tag": f"PRUSA-1-{suffix}",
                    "is_bookable": True,
                    "reason": "Commission",
                    "idempotency_key": reg_key,
                },
                headers=th,
            )
            return resp.status_code, bool(resp.json().get("replayed", False))

        with ThreadPoolExecutor(max_workers=2) as pool:
            r_pair = list(pool.map(lambda _: _reg(), range(2)))
        assert sorted(r_pair) == [(200, True), (201, False)]
        assert _count_movements(pg_engine, machine_id) == 1

        # Replay after retiring asset: register replay still 200; retire replay still 200
        asset_id = c1.get(f"/api/v1/inventory/resources/{machine_id}/assets").json()["items"][0][
            "id"
        ]
        ret_key = f"ret-42-{suffix}"
        ret1 = c1.post(
            f"/api/v1/inventory/assets/{asset_id}/retire",
            json={"reason": "Decommissioned", "idempotency_key": ret_key},
            headers=h1,
        )
        assert ret1.status_code == 200, ret1.text
        assert ret1.json()["replayed"] is False
        assert ret1.json()["resource"]["inventory_revision"] == "2"

        ret2 = c1.post(
            f"/api/v1/inventory/assets/{asset_id}/retire",
            json={"reason": "Decommissioned", "idempotency_key": ret_key},
            headers=h1,
        )
        assert ret2.status_code == 200, ret2.text
        assert ret2.json()["replayed"] is True
        assert ret2.json()["movement"]["id"] == ret1.json()["movement"]["id"]

        # 5. Verify idempotency_records never auto-expire & runtime role is append-only
        with Session(pg_engine) as chk:
            expiries = chk.execute(select(IdempotencyRecord.expires_at)).scalars().all()
            assert len(expiries) > 0
            assert all(e is None for e in expiries)

        with rt_engine.connect() as conn:
            with pytest.raises(ProgrammingError):
                conn.execute(text("UPDATE idempotency_records SET response_status = 200"))
            conn.rollback()
            with pytest.raises(ProgrammingError):
                conn.execute(text("DELETE FROM idempotency_records"))
            conn.rollback()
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
