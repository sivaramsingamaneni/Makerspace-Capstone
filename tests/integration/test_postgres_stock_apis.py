"""PostgreSQL runtime integration tests for Phase 4 Task 4 stock receipts and adjustments.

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


def test_stock_receipts_adjustments_idempotency_concurrency_and_append_only(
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

        mgr_role = Role(name=f"stk_mgr_{suffix}")
        rdr_role = Role(name=f"stk_rdr_{suffix}")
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
            full_name="Stock Manager",
            email=f"stk-mgr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rdr = User(
            full_name="Stock Reader",
            email=f"stk-rdr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr, rdr])
        db.flush()
        user_ids.extend([mgr.id, rdr.id])

        db.add_all(
            [
                UserRole(user_id=mgr.id, role_id=mgr_role.id),
                UserRole(user_id=rdr.id, role_id=rdr_role.id),
            ]
        )

        cat = Category(name=f"Supplies {suffix}", slug=f"supplies-{suffix}")
        db.add(cat)
        db.flush()

        cons = Resource(
            category_id=cat.id,
            sku=f"CONS-{suffix}",
            name="PLA Filament",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            on_hand_qty=Decimal(0),
            reserved_qty=Decimal(0),
            allocated_qty=Decimal(0),
            unavailable_qty=Decimal(0),
            low_stock_threshold=Decimal("2.0"),
        )
        tool = Resource(
            category_id=cat.id,
            sku=f"TOOL-{suffix}",
            name="Calipers",
            resource_type="reusable_tool",
            usage_mode="take_away",
            unit_of_measure="unit",
            on_hand_qty=Decimal(2),
            reserved_qty=Decimal(0),
            allocated_qty=Decimal(0),
            unavailable_qty=Decimal(0),
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons, tool])
        db.commit()
        cons_id = cons.id
        tool_id = tool.id

    try:
        # 1. RBAC & CSRF enforcement
        anon = _make_client(rt_engine)
        assert (
            anon.post(
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={"quantity": "5", "reason": "Anon blocked"},
            ).status_code
            == 401
        )

        rdr_c = _make_client(rt_engine)
        rdr_h = _login(rdr_c, f"stk-rdr-{suffix}@example.edu", password)
        assert (
            rdr_c.post(
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={"quantity": "5", "reason": "Reader blocked"},
                headers=rdr_h,
            ).status_code
            == 403
        )
        assert (
            rdr_c.post(
                f"/api/v1/inventory/resources/{cons_id}/adjustments",
                json={
                    "movement_type": "consumable_adjustment",
                    "quantity_delta": "1",
                    "reason": "Reader blocked",
                },
                headers=rdr_h,
            ).status_code
            == 403
        )

        c = _make_client(rt_engine)
        h = _login(c, f"stk-mgr-{suffix}@example.edu", password)

        assert (
            c.post(
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={"quantity": "5", "reason": "No CSRF"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # 2. Missing resource -> 404
        assert (
            c.post(
                f"/api/v1/inventory/resources/{uuid.uuid4()}/receipts",
                json={"quantity": "1", "reason": "Missing"},
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
            ).status_code
            == 404
        )

        # 3. Stock receipt success + exact idempotent replay + conflicting reuse
        ref_id = uuid.uuid4()
        rcpt_key = f"rcpt-{suffix}"
        r1 = c.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={
                "quantity": "10.500",
                "reason": "PO-1001 delivery",
                "reference_type": "purchase_order",
                "reference_id": str(ref_id),
                "idempotency_key": rcpt_key,
            },
            headers=h,
        )
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        assert d1["replayed"] is False
        assert Decimal(d1["resource"]["on_hand_qty"]) == Decimal("10.500")
        assert Decimal(d1["movement"]["on_hand_before"]) == Decimal(0)
        assert Decimal(d1["movement"]["on_hand_after"]) == Decimal("10.500")
        mv1_id = d1["movement"]["id"]

        # Exact replay -> 200 OK, replayed=True, stock NOT double-counted
        r1_replay = c.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={
                "quantity": "10.500",
                "reason": "PO-1001 delivery",
                "reference_type": "purchase_order",
                "reference_id": str(ref_id),
                "idempotency_key": rcpt_key,
            },
            headers=h,
        )
        assert r1_replay.status_code == 200, r1_replay.text
        assert r1_replay.json()["replayed"] is True
        assert r1_replay.json()["movement"]["id"] == mv1_id
        assert Decimal(r1_replay.json()["resource"]["on_hand_qty"]) == Decimal("10.500")
        assert _count_movements(pg_engine, cons_id) == 1

        # Conflicting idempotency-key reuse -> 409
        r1_conflict = c.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={
                "quantity": "99.000",
                "reason": "PO-1001 delivery",
                "reference_type": "purchase_order",
                "reference_id": str(ref_id),
                "idempotency_key": rcpt_key,
            },
            headers=h,
        )
        assert r1_conflict.status_code == 409
        assert _count_movements(pg_engine, cons_id) == 1

        # 4. Stock adjustment success cases
        r_adj_neg = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "consumable_adjustment",
                "quantity_delta": "-2.500",
                "reason": "Cycle count shrinkage",
                "idempotency_key": f"adj-{suffix}",
            },
            headers=h,
        )
        assert r_adj_neg.status_code == 201, r_adj_neg.text
        assert Decimal(r_adj_neg.json()["resource"]["on_hand_qty"]) == Decimal("8.000")

        # Exact adjustment replay -> 200, no double-decrement
        r_adj_replay = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "consumable_adjustment",
                "quantity_delta": "-2.500",
                "reason": "Cycle count shrinkage",
                "idempotency_key": f"adj-{suffix}",
            },
            headers=h,
        )
        assert r_adj_replay.status_code == 200
        assert r_adj_replay.json()["replayed"] is True
        assert Decimal(r_adj_replay.json()["resource"]["on_hand_qty"]) == Decimal("8.000")

        # Positive admin_correction
        r_admin = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "admin_correction",
                "quantity_delta": "1.000",
                "reason": "Found misplaced spool",
            },
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert r_admin.status_code == 201, r_admin.text
        assert Decimal(r_admin.json()["resource"]["on_hand_qty"]) == Decimal("9.000")

        # Negative loss_write_off
        r_loss = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "loss_write_off",
                "quantity_delta": "-1.000",
                "reason": "Damaged spool discarded",
            },
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert r_loss.status_code == 201, r_loss.text
        assert Decimal(r_loss.json()["resource"]["on_hand_qty"]) == Decimal("8.000")

        # 5. Validation & rollback failures (counters & movement count unchanged)
        mv_before = _count_movements(pg_engine, cons_id)
        for bad_path, bad_body in (
            (
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                {"quantity": "0", "reason": "Zero receipt"},
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                {"quantity": "-3", "reason": "Negative receipt"},
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                {"quantity": "1", "reason": "   "},
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                {"quantity": "1", "reason": "Unpaired ref", "reference_type": "po"},
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                {"quantity": "1", "reason": "Bad snapshot", "on_hand_after": "999"},
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/adjustments",
                {
                    "movement_type": "consumable_adjustment",
                    "quantity_delta": "0",
                    "reason": "Zero delta",
                },
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/adjustments",
                {
                    "movement_type": "loss_write_off",
                    "quantity_delta": "2",
                    "reason": "Positive write-off disallowed",
                },
            ),
            (
                f"/api/v1/inventory/resources/{cons_id}/adjustments",
                {
                    "movement_type": "stock_receipt",
                    "quantity_delta": "2",
                    "reason": "Wrong endpoint movement type",
                },
            ),
            (
                f"/api/v1/inventory/resources/{tool_id}/adjustments",
                {
                    "movement_type": "consumable_adjustment",
                    "quantity_delta": "1",
                    "reason": "Non-consumable disallowed",
                },
            ),
            (
                f"/api/v1/inventory/resources/{tool_id}/adjustments",
                {
                    "movement_type": "admin_correction",
                    "quantity_delta": "0.5",
                    "reason": "Fractional tool disallowed",
                },
            ),
        ):
            bad_resp = c.post(
                bad_path,
                json=bad_body,
                headers={**h, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert bad_resp.status_code == 422, f"{bad_path} {bad_body} -> {bad_resp.status_code}"

        assert _count_movements(pg_engine, cons_id) == mv_before

        # 6. Insufficient stock & reserved + unavailable > on_hand -> 409 + rollback
        exceeds_on_hand = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "loss_write_off",
                "quantity_delta": "-100",
                "reason": "Exceeds on-hand",
            },
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert exceeds_on_hand.status_code == 409
        assert exceeds_on_hand.json()["code"] == "INSUFFICIENT_STOCK"
        with Session(pg_engine) as db:
            res_row = db.execute(select(Resource).where(Resource.id == cons_id)).scalar_one()
            res_row.reserved_qty = Decimal("5.000")
            res_row.unavailable_qty = Decimal("2.000")
            db.commit()

        # Dropping on_hand from 8 to 6 would violate reserved(5) + unavailable(2) <= on_hand(6)
        breaches_reserved_stock = c.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={
                "movement_type": "consumable_adjustment",
                "quantity_delta": "-2.000",
                "reason": "Would breach reserved+unavailable",
            },
            headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert breaches_reserved_stock.status_code == 409
        assert breaches_reserved_stock.json()["code"] == "INSUFFICIENT_STOCK"
        assert _count_movements(pg_engine, cons_id) == mv_before

        # Verify on_hand remained 8.000 after rollbacks
        detail = c.get(f"/api/v1/inventory/resources/{cons_id}")
        assert Decimal(detail.json()["on_hand_qty"]) == Decimal("8.000")
        assert Decimal(detail.json()["available_qty"]) == Decimal("1.000")

        # 7. Append-only ledger check: runtime role cannot UPDATE or DELETE inventory_movements
        with rt_engine.connect() as conn:
            with pytest.raises(ProgrammingError):
                conn.execute(text("UPDATE inventory_movements SET reason = 'tampered'"))
            conn.rollback()
            with pytest.raises(ProgrammingError):
                conn.execute(text("DELETE FROM inventory_movements"))
            conn.rollback()

        # 8. Concurrent receipt updates (4 distinct receipts of +1.5 each -> +6.0 total)
        def _post_receipt(idx: int) -> int:
            tc = _make_client(rt_engine)
            th = _login(tc, f"stk-mgr-{suffix}@example.edu", password)
            resp = tc.post(
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={
                    "quantity": "1.500",
                    "reason": f"Concurrent receipt {idx}",
                    "idempotency_key": f"conc-{suffix}-{idx}",
                },
                headers=th,
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(_post_receipt, range(4)))
        assert statuses == [201, 201, 201, 201]

        final_res = c.get(f"/api/v1/inventory/resources/{cons_id}").json()
        assert Decimal(final_res["on_hand_qty"]) == Decimal("14.000")
        assert _count_movements(pg_engine, cons_id) == mv_before + 4

        # Verify audit logs written for receipts & adjustments (not duplicated on replays)
        # and W13 top-level AuditLog.reason matches after_data["reason"].
        with Session(pg_engine) as chk:
            audit_rows = chk.execute(
                select(AuditLog.action, AuditLog.reason, AuditLog.after_data).where(
                    AuditLog.entity_type == "resource",
                    AuditLog.entity_id == cons_id,
                )
            ).all()
            actions = [r.action for r in audit_rows]
            assert actions.count("inventory.stock_receipt_recorded") == 5  # 1 initial + 4 conc
            assert actions.count("inventory.stock_adjusted") == 3  # neg + admin + loss
            assert all(r.reason == r.after_data["reason"] for r in audit_rows)
            adj_reasons = {r.reason for r in audit_rows if r.action == "inventory.stock_adjusted"}
            assert adj_reasons == {
                "Cycle count shrinkage",
                "Found misplaced spool",
                "Damaged spool discarded",
            }
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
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
