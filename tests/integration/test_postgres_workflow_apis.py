"""End-to-end PostgreSQL tests for Phase 7.4.4 Requests, Allocations, Returns & Inventory APIs.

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
from app.core.permissions import PERM_REQUESTS_CREATE, WORKFLOW_PERMISSIONS
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    IdempotencyRecord,
    InventoryMovement,
    Notification,
    Permission,
    RequestReview,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.errors import InsufficientStockError
from app.services.requests import RequestService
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


def test_requests_allocations_returns_inventory_and_concurrency(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []
    req_ids: list = []

    try:
        with Session(rt_engine) as setup:
            student = User(
                email=f"wf-student-{suffix}@example.com",
                full_name="Workflow Student",
                password_hash=hash_password(password),
                is_active=True,
            )
            staff = User(
                email=f"wf-staff-{suffix}@example.com",
                full_name="Workflow Staff",
                password_hash=hash_password(password),
                is_active=True,
            )
            student_role = Role(name=f"wf_student_{suffix}")
            staff_role = Role(name=f"wf_staff_{suffix}")
            setup.add_all([student, staff, student_role, staff_role])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in WORKFLOW_PERMISSIONS:
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            setup.add(
                RolePermission(
                    role_id=student_role.id,
                    permission_id=perm_map[PERM_REQUESTS_CREATE].id,
                )
            )
            for code in WORKFLOW_PERMISSIONS:
                setup.add(RolePermission(role_id=staff_role.id, permission_id=perm_map[code].id))

            setup.add(UserRole(user_id=student.id, role_id=student_role.id))
            setup.add(UserRole(user_id=staff.id, role_id=staff_role.id))

            cat = make_category(setup)
            tool = make_resource(setup, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))
            machine = make_resource(
                setup, cat, resource_type="asset", usage_mode="onsite_only", on_hand_qty=Decimal(1)
            )
            asset = make_asset(
                setup, machine, is_bookable=True, status="available"
            )
            asset.max_booking_duration_minutes = 120
            asset.notes = "internal-do-not-expose"
            setup.commit()

            student_id, staff_id, tool_id, machine_id, asset_id = (
                student.id,
                staff.id,
                tool.id,
                machine.id,
                asset.id,
            )
            user_ids = [student_id, staff_id]
            role_ids = [student_role.id, staff_role.id]
            cat_ids = [cat.id]
            res_ids = [tool_id, machine_id]
            asset_ids = [asset_id]

        student_client = _make_client(rt_engine)
        student_headers = _login(student_client, f"wf-student-{suffix}@example.com", password)

        staff_client = _make_client(rt_engine)
        staff_headers = _login(staff_client, f"wf-staff-{suffix}@example.com", password)

        # 1. Student creates request for 3 units
        r_req = student_client.post(
            "/api/v1/requests",
            json={
                "purpose": "Lab project",
                "items": [{"resource_id": str(tool_id), "requested_qty": "3"}],
            },
            headers=student_headers,
        )
        assert r_req.status_code == 201, r_req.text
        req_id = r_req.json()["id"]
        item_id = r_req.json()["items"][0]["id"]
        req_ids.append(req_id)

        # Student denied staff-only endpoints
        assert student_client.get("/api/v1/inventory/resources").status_code == 403
        assert student_client.get("/api/v1/inventory/assets").status_code == 403

        # F1: Staff can list serialized assets and filter by bookability & parent resource
        r_assets = staff_client.get(
            f"/api/v1/inventory/assets?resource_id={machine_id}&is_bookable=true"
        )
        assert r_assets.status_code == 200, r_assets.text
        assert r_assets.json()["total"] == 1
        a_item = r_assets.json()["items"][0]
        assert a_item["id"] == str(asset_id)
        assert a_item["is_bookable"] is True
        assert a_item["max_booking_duration_minutes"] == 120
        assert "internal-do-not-expose" not in r_assets.text

        r_res_assets = staff_client.get(f"/api/v1/inventory/resources/{machine_id}/assets")
        assert r_res_assets.status_code == 200
        assert r_res_assets.json()["total"] == 1
        assert (
            staff_client.get(
                f"/api/v1/inventory/resources/{student_id}/assets"
            ).status_code
            == 404
        )
        assert (
            student_client.post(
                f"/api/v1/requests/items/{item_id}/approve",
                json={"approve_qty": "3"},
                headers=student_headers,
            ).status_code
            == 403
        )

        # 2. Staff approves 3 units -> reserves stock WITHOUT decrementing on_hand_qty
        r_app = staff_client.post(
            f"/api/v1/requests/items/{item_id}/approve",
            json={"approve_qty": "3", "idempotency_key": f"app-{suffix}"},
            headers=staff_headers,
        )
        assert r_app.status_code == 200, r_app.text

        bal = staff_client.get(f"/api/v1/inventory/resources/{tool_id}").json()
        assert Decimal(str(bal["on_hand_qty"])) == Decimal(5)
        assert Decimal(str(bal["reserved_qty"])) == Decimal(3)
        assert Decimal(str(bal["available_qty"])) == Decimal(2)

        # 3. Checkout all 3 units; duplicate idempotency key rejected (409)
        r_chk = staff_client.post(
            "/api/v1/allocations/checkout",
            json={
                "request_item_id": item_id,
                "allocated_qty": "3",
                "idempotency_key": f"chk-{suffix}",
            },
            headers=staff_headers,
        )
        assert r_chk.status_code == 201, r_chk.text
        alloc_id = r_chk.json()["id"]
        assert (
            staff_client.post(
                "/api/v1/allocations/checkout",
                json={
                    "request_item_id": item_id,
                    "allocated_qty": "1",
                    "idempotency_key": f"chk-{suffix}",
                },
                headers=staff_headers,
            ).status_code
            == 409
        )

        # 4. Partial returns: 1 good, 1 damaged, 1 lost
        assert (
            staff_client.post(
                f"/api/v1/allocations/{alloc_id}/returns",
                json={"returned_qty": "1", "return_condition": "good"},
                headers=staff_headers,
            ).status_code
            == 201
        )
        assert (
            staff_client.post(
                f"/api/v1/allocations/{alloc_id}/returns",
                json={"returned_qty": "1", "return_condition": "damaged"},
                headers=staff_headers,
            ).status_code
            == 201
        )
        assert (
            staff_client.post(
                f"/api/v1/allocations/{alloc_id}/returns",
                json={"returned_qty": "1", "return_condition": "lost"},
                headers=staff_headers,
            ).status_code
            == 201
        )
        # Excessive return rejected (409)
        assert (
            staff_client.post(
                f"/api/v1/allocations/{alloc_id}/returns",
                json={"returned_qty": "1", "return_condition": "good"},
                headers=staff_headers,
            ).status_code
            == 409
        )

        # Check final physical/reserved/unavailable/available balances:
        # started 5 -> checkout 3 (on_hand=2, alloc=3)
        # -> good return 1 (on_hand=3, alloc=2)
        # -> damaged return 1 (on_hand=4, unavail=1, alloc=1)
        # -> lost 1 (on_hand=4, unavail=1, alloc=0) => available=3
        bal_final = staff_client.get(f"/api/v1/inventory/resources/{tool_id}").json()
        assert Decimal(str(bal_final["on_hand_qty"])) == Decimal(4)
        assert Decimal(str(bal_final["reserved_qty"])) == Decimal(0)
        assert Decimal(str(bal_final["allocated_qty"])) == Decimal(0)
        assert Decimal(str(bal_final["unavailable_qty"])) == Decimal(1)
        assert Decimal(str(bal_final["available_qty"])) == Decimal(3)

        # Movement ledger reflects all 5 entries
        movs = staff_client.get(f"/api/v1/inventory/movements?resource_id={tool_id}").json()
        assert movs["total"] == 5

        # 5. Concurrent reservation approvals prevent over-allocation (available=3, 2 x qty=2)
        r1 = student_client.post(
            "/api/v1/requests",
            json={"items": [{"resource_id": str(tool_id), "requested_qty": "2"}]},
            headers=student_headers,
        )
        r2 = student_client.post(
            "/api/v1/requests",
            json={"items": [{"resource_id": str(tool_id), "requested_qty": "2"}]},
            headers=student_headers,
        )
        req_ids.extend([r1.json()["id"], r2.json()["id"]])
        i1, i2 = r1.json()["items"][0]["id"], r2.json()["items"][0]["id"]

        def _approve(iid):
            with Session(rt_engine) as s:
                try:
                    RequestService.approve_request_item(
                        s,
                        request_item_id=iid,
                        reviewer_id=staff_id,
                        approve_qty=Decimal(2),
                    )
                    s.commit()
                    return "ok"
                except InsufficientStockError:
                    s.rollback()
                    return "insufficient"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_approve, i1)
            f2 = pool.submit(_approve, i2)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["insufficient", "ok"]

        # 6. Cancellation releases reserved stock on the approved request
        approved_req_id = (
            r1.json()["id"]
            if student_client.get(f"/api/v1/requests/{r1.json()['id']}").json()["items"][0]["status"]
            == "approved"
            else r2.json()["id"]
        )
        r_cancel = student_client.post(
            f"/api/v1/requests/{approved_req_id}/cancel",
            json={"reason": "No longer needed"},
            headers=student_headers,
        )
        assert r_cancel.status_code == 200, r_cancel.text
        bal_after_cancel = staff_client.get(f"/api/v1/inventory/resources/{tool_id}").json()
        assert Decimal(str(bal_after_cancel["reserved_qty"])) == Decimal(0)

        # 7. Expiration sweep releases overdue reservations
        r_exp = student_client.post(
            "/api/v1/requests",
            json={"items": [{"resource_id": str(tool_id), "requested_qty": "1"}]},
            headers=student_headers,
        )
        req_ids.append(r_exp.json()["id"])
        exp_item_id = r_exp.json()["items"][0]["id"]
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        assert (
            staff_client.post(
                f"/api/v1/requests/items/{exp_item_id}/approve",
                json={"approve_qty": "1", "reservation_expires_at": past},
                headers=staff_headers,
            ).status_code
            == 200
        )
        r_sweep = staff_client.post(
            "/api/v1/requests/expire-reservations",
            headers=staff_headers,
        )
        assert r_sweep.status_code == 200
        assert exp_item_id in r_sweep.json()["expired_item_ids"]
    finally:
        with Session(pg_engine) as cleanup:
            if res_ids:
                cleanup.execute(
                    delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(ResourceReturn).where(ResourceReturn.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
                )
            if req_ids:
                cleanup.execute(delete(RequestReview).where(RequestReview.request_id.in_(req_ids)))
                cleanup.execute(
                    delete(ResourceRequestItem).where(ResourceRequestItem.request_id.in_(req_ids))
                )
                cleanup.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            if asset_ids:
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


def _workflow_state_snapshot(
    pg_engine: Engine,
    resource_id: uuid.UUID,
    asset_ids: list[uuid.UUID],
    request_item_ids: list[uuid.UUID],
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
        )
        asset_cols = [
            getattr(ResourceAsset, attr.key) for attr in sa_inspect(ResourceAsset).column_attrs
        ]
        assets = tuple(
            db.execute(
                select(*asset_cols)
                .where(ResourceAsset.id.in_(asset_ids))
                .order_by(ResourceAsset.id.asc())
            ).all()
        )
        alloc_cols = [
            getattr(ResourceAllocation, attr.key)
            for attr in sa_inspect(ResourceAllocation).column_attrs
        ]
        allocs = tuple(
            db.execute(
                select(*alloc_cols)
                .where(ResourceAllocation.resource_id == resource_id)
                .order_by(ResourceAllocation.created_at.asc(), ResourceAllocation.id.asc())
            ).all()
        )
        item_cols = [
            getattr(ResourceRequestItem, attr.key)
            for attr in sa_inspect(ResourceRequestItem).column_attrs
        ]
        items = (
            tuple(
                db.execute(
                    select(*item_cols)
                    .where(ResourceRequestItem.id.in_(request_item_ids))
                    .order_by(ResourceRequestItem.id.asc())
                ).all()
            )
            if request_item_ids
            else ()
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
        durable = tuple(
            db.execute(
                select(IdempotencyRecord.id, IdempotencyRecord.idempotency_key).order_by(
                    IdempotencyRecord.id.asc()
                )
            ).all()
        )
        notes = tuple(
            db.execute(
                select(
                    Notification.id,
                    Notification.recipient_id,
                    Notification.notification_type,
                    Notification.reference_type,
                    Notification.reference_id,
                ).order_by(Notification.created_at.asc(), Notification.id.asc())
            ).all()
        )
        return (counters, assets, allocs, items, mvs, audits, durable, notes)


def test_phase_4_8_3l_b1_serialized_allocation_integrity(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-B.1 PostgreSQL acceptance for unsafe serialized allocation & valid claims."""
    import uuid as _uuid

    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []
    req_ids: list = []

    try:
        with Session(pg_engine) as setup:
            student = User(
                email=f"lb1-wf-st-{suffix}@example.com",
                full_name="LB1 Student",
                password_hash=hash_password(password),
                is_active=True,
            )
            staff = User(
                email=f"lb1-wf-sf-{suffix}@example.com",
                full_name="LB1 Staff",
                password_hash=hash_password(password),
                is_active=True,
            )
            st_role = Role(name=f"lb1_wf_st_{suffix}")
            sf_role = Role(name=f"lb1_wf_sf_{suffix}")
            setup.add_all([student, staff, st_role, sf_role])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in WORKFLOW_PERMISSIONS:
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            setup.add(
                RolePermission(role_id=st_role.id, permission_id=perm_map[PERM_REQUESTS_CREATE].id)
            )
            for code in WORKFLOW_PERMISSIONS:
                setup.add(RolePermission(role_id=sf_role.id, permission_id=perm_map[code].id))
            setup.add_all(
                [
                    UserRole(user_id=student.id, role_id=st_role.id),
                    UserRole(user_id=staff.id, role_id=sf_role.id),
                ]
            )

            cat = make_category(setup)
            tool_res = make_resource(
                setup, cat, resource_type="reusable_tool", usage_mode="both", on_hand_qty=Decimal(8)
            )
            # Pooled resource for regression check.
            pool_res = make_resource(
                setup,
                cat,
                resource_type="reusable_tool",
                usage_mode="take_away",
                on_hand_qty=Decimal(4),
            )

            unsafe_avail_dmg = make_asset(
                setup, tool_res, status="available", condition="damaged", is_bookable=False
            )
            unsafe_avail_unu = make_asset(
                setup, tool_res, status="available", condition="unusable", is_bookable=False
            )
            unsafe_resv_dmg = make_asset(
                setup, tool_res, status="reserved", condition="damaged", is_bookable=False
            )
            unsafe_resv_unu = make_asset(
                setup, tool_res, status="reserved", condition="unusable", is_bookable=False
            )
            good_avail = make_asset(
                setup, tool_res, status="available", condition="good", is_bookable=False
            )
            fair_resv = make_asset(
                setup, tool_res, status="reserved", condition="fair", is_bookable=False
            )
            setup.commit()

            student_id, staff_id = student.id, staff.id
            tool_res_id, pool_res_id = tool_res.id, pool_res.id
            user_ids = [student_id, staff_id]
            role_ids = [st_role.id, sf_role.id]
            cat_ids = [cat.id]
            res_ids = [tool_res_id, pool_res_id]
            asset_ids = [
                unsafe_avail_dmg.id,
                unsafe_avail_unu.id,
                unsafe_resv_dmg.id,
                unsafe_resv_unu.id,
                good_avail.id,
                fair_resv.id,
            ]
            unsafe_direct = [unsafe_avail_dmg.id, unsafe_avail_unu.id]
            unsafe_checkout = [
                unsafe_avail_dmg.id,
                unsafe_avail_unu.id,
                unsafe_resv_dmg.id,
                unsafe_resv_unu.id,
            ]
            good_avail_id, fair_resv_id = good_avail.id, fair_resv.id

        st_c = _make_client(rt_engine)
        st_h = _login(st_c, f"lb1-wf-st-{suffix}@example.com", password)
        sf_c = _make_client(rt_engine)
        sf_h = _login(sf_c, f"lb1-wf-sf-{suffix}@example.com", password)

        # Create & approve a 2-unit request item so checkout has reserved stock.
        r_req = st_c.post(
            "/api/v1/requests",
            json={
                "purpose": "Serialized claim test",
                "items": [{"resource_id": str(tool_res_id), "requested_qty": "2"}],
            },
            headers=st_h,
        )
        assert r_req.status_code == 201, r_req.text
        req_id = _uuid.UUID(r_req.json()["id"])
        item_id = _uuid.UUID(r_req.json()["items"][0]["id"])
        req_ids.append(req_id)

        r_app = sf_c.post(
            f"/api/v1/requests/items/{item_id}/approve",
            json={"approve_qty": "2", "idempotency_key": f"lb1-app-{suffix}"},
            headers=sf_h,
        )
        assert r_app.status_code == 200, r_app.text

        # 1. Direct allocation rejects unsafe available assets (409) with zero state change.
        for aid in unsafe_direct:
            before = _workflow_state_snapshot(pg_engine, tool_res_id, asset_ids, [item_id])
            resp = sf_c.post(
                "/api/v1/allocations/direct",
                json={
                    "resource_id": str(tool_res_id),
                    "allocated_to": str(student_id),
                    "allocated_qty": "1",
                    "asset_id": str(aid),
                    "notes": "Should fail unsafe",
                },
                headers=sf_h,
            )
            assert resp.status_code == 409, resp.text
            assert "condition" in resp.json()["detail"]
            assert _workflow_state_snapshot(pg_engine, tool_res_id, asset_ids, [item_id]) == before

        # 2. Request-backed checkout rejects unsafe available & reserved assets (409).
        for aid in unsafe_checkout:
            before = _workflow_state_snapshot(pg_engine, tool_res_id, asset_ids, [item_id])
            resp = sf_c.post(
                "/api/v1/allocations/checkout",
                json={
                    "request_item_id": str(item_id),
                    "allocated_qty": "1",
                    "asset_id": str(aid),
                    "notes": "Should fail unsafe checkout",
                },
                headers=sf_h,
            )
            assert resp.status_code == 409, resp.text
            assert "condition" in resp.json()["detail"]
            assert _workflow_state_snapshot(pg_engine, tool_res_id, asset_ids, [item_id]) == before

        # 3. Legitimate operational nonbookable assets succeed in both paths.
        r_dir_ok = sf_c.post(
            "/api/v1/allocations/direct",
            json={
                "resource_id": str(tool_res_id),
                "allocated_to": str(student_id),
                "allocated_qty": "1",
                "asset_id": str(good_avail_id),
                "notes": "Operational nonbookable direct",
            },
            headers=sf_h,
        )
        assert r_dir_ok.status_code == 201, r_dir_ok.text
        assert r_dir_ok.json()["asset_id"] == str(good_avail_id)

        r_chk_ok = sf_c.post(
            "/api/v1/allocations/checkout",
            json={
                "request_item_id": str(item_id),
                "allocated_qty": "1",
                "asset_id": str(fair_resv_id),
                "notes": "Operational nonbookable checkout",
            },
            headers=sf_h,
        )
        assert r_chk_ok.status_code == 201, r_chk_ok.text
        assert r_chk_ok.json()["asset_id"] == str(fair_resv_id)

        with Session(pg_engine) as chk:
            assert chk.get(ResourceAsset, good_avail_id).status == "allocated"
            assert chk.get(ResourceAsset, fair_resv_id).status == "allocated"

        # 4. Pooled checkout & good return remain unchanged.
        r_pool = sf_c.post(
            "/api/v1/allocations/direct",
            json={
                "resource_id": str(pool_res_id),
                "allocated_to": str(student_id),
                "allocated_qty": "2",
                "notes": "Pooled issue",
            },
            headers=sf_h,
        )
        assert r_pool.status_code == 201, r_pool.text
        pool_alloc_id = r_pool.json()["id"]
        r_pool_ret = sf_c.post(
            f"/api/v1/allocations/{pool_alloc_id}/returns",
            json={"returned_qty": "2", "return_condition": "good"},
            headers=sf_h,
        )
        assert r_pool_ret.status_code == 201, r_pool_ret.text
        with Session(pg_engine) as chk:
            pr = chk.get(Resource, pool_res_id)
            assert (pr.on_hand_qty, pr.reserved_qty, pr.allocated_qty, pr.unavailable_qty) == (
                Decimal(4),
                Decimal(0),
                Decimal(0),
                Decimal(0),
            )
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(IdempotencyRecord))
            if res_ids:
                cleanup.execute(
                    delete(InventoryMovement).where(InventoryMovement.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(ResourceReturn).where(ResourceReturn.resource_id.in_(res_ids))
                )
                cleanup.execute(
                    delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
                )
            if req_ids:
                cleanup.execute(delete(RequestReview).where(RequestReview.request_id.in_(req_ids)))
                cleanup.execute(
                    delete(ResourceRequestItem).where(ResourceRequestItem.request_id.in_(req_ids))
                )
                cleanup.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            if asset_ids:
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
