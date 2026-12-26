"""PostgreSQL runtime integration tests for Phase 4 Task 6 movement ledger API enhancements.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import PERM_INVENTORY_READ
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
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
from sqlalchemy import Engine, create_engine, delete, select, text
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


def _login(client: TestClient, email: str, password: str) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text


def test_movement_ledger_filters_validation_pagination_and_read_only(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    ref_po = uuid.uuid4()

    with Session(pg_engine) as db:
        perm = db.execute(
            select(Permission).where(Permission.code == PERM_INVENTORY_READ)
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(code=PERM_INVENTORY_READ)
            db.add(perm)
            db.flush()
            created_perm_ids.append(perm.id)

        rdr_role = Role(name=f"mv_rdr_{suffix}")
        plain_role = Role(name=f"mv_plain_{suffix}")
        db.add_all([rdr_role, plain_role])
        db.flush()
        role_ids.extend([rdr_role.id, plain_role.id])

        db.add(RolePermission(role_id=rdr_role.id, permission_id=perm.id))

        pw_hash = hash_password(password)
        actor1 = User(
            full_name="Ledger Reader",
            email=f"mv-a1-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        actor2 = User(
            full_name="Ledger Actor 2",
            email=f"mv-a2-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain = User(
            full_name="Ledger Plain",
            email=f"mv-plain-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([actor1, actor2, plain])
        db.flush()
        user_ids.extend([actor1.id, actor2.id, plain.id])

        db.add_all(
            [
                UserRole(user_id=actor1.id, role_id=rdr_role.id),
                UserRole(user_id=plain.id, role_id=plain_role.id),
            ]
        )

        cat = Category(name=f"Ledger Cat {suffix}", slug=f"ledger-{suffix}")
        db.add(cat)
        db.flush()

        cons = Resource(
            category_id=cat.id,
            sku=f"MV-C-{suffix}",
            name="Soldering Wire",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="g",
            on_hand_qty=Decimal(80),
            low_stock_threshold=Decimal(10),
        )
        machine = Resource(
            category_id=cat.id,
            sku=f"MV-M-{suffix}",
            name="3D Printer",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(1),
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons, machine])
        db.flush()

        asset = ResourceAsset(
            resource_id=machine.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"MV-TAG-{suffix}",
            status="available",
            condition="good",
            is_bookable=True,
        )
        db.add(asset)
        db.flush()

        # Two movements sharing identical created_at (t1) to test stable tie-breaker (id ASC)
        mv1 = InventoryMovement(
            id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            resource_id=cons.id,
            resource_type="consumable",
            movement_type="stock_receipt",
            quantity=Decimal(100),
            on_hand_before=Decimal(0),
            on_hand_after=Decimal(100),
            reserved_before=Decimal(0),
            reserved_after=Decimal(0),
            allocated_before=Decimal(0),
            allocated_after=Decimal(0),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(0),
            actor_id=actor1.id,
            reason="Initial PO receipt",
            reference_type="purchase_order",
            reference_id=ref_po,
            idempotency_key=f"mv-k1-{suffix}",
            created_at=t1,
        )
        mv2 = InventoryMovement(
            id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            resource_id=cons.id,
            resource_type="consumable",
            movement_type="consumable_adjustment",
            quantity=Decimal(20),
            on_hand_before=Decimal(100),
            on_hand_after=Decimal(80),
            reserved_before=Decimal(0),
            reserved_after=Decimal(0),
            allocated_before=Decimal(0),
            allocated_after=Decimal(0),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(0),
            actor_id=actor2.id,
            reason="Audit shrinkage",
            created_at=t1,
        )
        mv3 = InventoryMovement(
            id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
            resource_id=machine.id,
            resource_type="asset",
            asset_id=asset.id,
            movement_type="stock_receipt",
            quantity=Decimal(1),
            on_hand_before=Decimal(0),
            on_hand_after=Decimal(1),
            reserved_before=Decimal(0),
            reserved_after=Decimal(0),
            allocated_before=Decimal(0),
            allocated_after=Decimal(0),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(0),
            actor_id=actor1.id,
            reason="Asset commission",
            created_at=t2,
        )
        db.add_all([mv1, mv2, mv3])
        db.commit()

        cons_id, asset_id, actor1_id, actor2_id = cons.id, asset.id, actor1.id, actor2.id
        mv1_id, mv2_id, mv3_id = str(mv1.id), str(mv2.id), str(mv3.id)

    try:
        # 1. RBAC
        anon = _make_client(rt_engine)
        assert anon.get("/api/v1/inventory/movements").status_code == 401

        plain_c = _make_client(rt_engine)
        _login(plain_c, f"mv-plain-{suffix}@example.edu", password)
        assert plain_c.get("/api/v1/inventory/movements").status_code == 403

        c = _make_client(rt_engine)
        _login(c, f"mv-a1-{suffix}@example.edu", password)

        # 2. Deterministic newest-first ordering + stable tie-breaker (created_at DESC, id ASC)
        r_all = c.get("/api/v1/inventory/movements")
        assert r_all.status_code == 200, r_all.text
        data = r_all.json()
        assert data["total"] == 3
        assert [row["id"] for row in data["items"]] == [mv3_id, mv1_id, mv2_id]
        # Internal idempotency_key must not be exposed
        assert all("idempotency_key" not in row for row in data["items"])

        # 3. Pagination
        p1 = c.get("/api/v1/inventory/movements", params={"limit": 1, "offset": 1}).json()
        assert p1["total"] == 3
        assert p1["limit"] == 1
        assert p1["offset"] == 1
        assert [row["id"] for row in p1["items"]] == [mv1_id]
        assert c.get("/api/v1/inventory/movements", params={"limit": 101}).status_code == 422

        # 4. Individual filters
        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements", params={"resource_id": str(cons_id)}
            ).json()["items"]
        ] == [mv1_id, mv2_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements", params={"asset_id": str(asset_id)}
            ).json()["items"]
        ] == [mv3_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements",
                params={"movement_type": "consumable_adjustment"},
            ).json()["items"]
        ] == [mv2_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements", params={"actor_id": str(actor2_id)}
            ).json()["items"]
        ] == [mv2_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements", params={"from_time": t2.isoformat()}
            ).json()["items"]
        ] == [mv3_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements", params={"to_time": t1.isoformat()}
            ).json()["items"]
        ] == [mv1_id, mv2_id]

        assert [
            r["id"]
            for r in c.get(
                "/api/v1/inventory/movements",
                params={"reference_type": "purchase_order", "reference_id": str(ref_po)},
            ).json()["items"]
        ] == [mv1_id]

        # 5. Combined filters
        r_comb = c.get(
            "/api/v1/inventory/movements",
            params={
                "resource_id": str(cons_id),
                "actor_id": str(actor1_id),
                "movement_type": "stock_receipt",
                "from_time": t0.isoformat(),
                "to_time": t1.isoformat(),
                "reference_type": "purchase_order",
                "reference_id": str(ref_po),
            },
        )
        assert r_comb.status_code == 200
        assert [r["id"] for r in r_comb.json()["items"]] == [mv1_id]

        # 6. Validation errors -> 422
        assert (
            c.get(
                "/api/v1/inventory/movements",
                params={"from_time": t2.isoformat(), "to_time": t0.isoformat()},
            ).status_code
            == 422
        )
        assert (
            c.get(
                "/api/v1/inventory/movements",
                params={"reference_type": "purchase_order"},
            ).status_code
            == 422
        )
        assert (
            c.get(
                "/api/v1/inventory/movements",
                params={"reference_id": str(ref_po)},
            ).status_code
            == 422
        )
        assert (
            c.get(
                "/api/v1/inventory/movements",
                params={"movement_type": "bogus_type"},
            ).status_code
            == 422
        )

        # 7. Append-only: runtime role cannot UPDATE or DELETE ledger records
        with rt_engine.connect() as conn:
            with pytest.raises(ProgrammingError):
                conn.execute(text("UPDATE inventory_movements SET reason = 'tampered'"))
            conn.rollback()
            with pytest.raises(ProgrammingError):
                conn.execute(text("DELETE FROM inventory_movements"))
            conn.rollback()
    finally:
        with Session(pg_engine) as cl:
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
