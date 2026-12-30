"""End-to-end PostgreSQL tests for Phase 7.4.6 Notifications, Audit & Reporting APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    PERM_AUDIT_READ,
    PERM_INVENTORY_MANAGE,
    PERM_INVENTORY_READ,
    REPORTING_PERMISSIONS,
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
    Project,
    ProjectMember,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.notifications import emit_notification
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


def test_notifications_audit_and_reporting_end_to_end(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC)

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []
    proj_ids: list = []
    req_ids: list = []

    try:
        with Session(rt_engine) as setup:
            user_a = User(
                email=f"rep-a-{suffix}@example.com",
                full_name="User A",
                password_hash=hash_password(password),
                is_active=True,
            )
            user_b = User(
                email=f"rep-b-{suffix}@example.com",
                full_name="User B",
                password_hash=hash_password(password),
                is_active=True,
            )
            admin = User(
                email=f"rep-admin-{suffix}@example.com",
                full_name="Report Admin",
                password_hash=hash_password(password),
                is_active=True,
            )
            admin_role = Role(name=f"rep_admin_{suffix}")
            setup.add_all([user_a, user_b, admin, admin_role])
            setup.flush()

            for code in REPORTING_PERMISSIONS:
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                setup.add(RolePermission(role_id=admin_role.id, permission_id=p.id))
            setup.add(UserRole(user_id=admin.id, role_id=admin_role.id))

            # Notifications for A (2 unread) and B (1 unread)
            n1 = emit_notification(
                setup,
                recipient_id=user_a.id,
                notification_type="system_notice",
                title="A1",
                message="First for A",
            )
            n2 = emit_notification(
                setup,
                recipient_id=user_a.id,
                notification_type="system_notice",
                title="A2",
                message="Second for A",
            )
            n3 = emit_notification(
                setup,
                recipient_id=user_b.id,
                notification_type="system_notice",
                title="B1",
                message="First for B",
            )

            # Seed representative data for dashboard metrics
            cat = make_category(setup)
            low_res = make_resource(
                setup,
                cat,
                resource_type="reusable_tool",
                on_hand_qty=Decimal(2),
            )
            low_res.low_stock_threshold = Decimal(2)
            ok_res = make_resource(
                setup,
                cat,
                resource_type="asset",
                usage_mode="onsite_only",
                on_hand_qty=Decimal(5),
            )
            ok_res.low_stock_threshold = Decimal(1)
            # Active depleted & inactive low-stock verify exclusive dashboard counts vs
            # inclusive /reports/low-stock replenishment semantics (Phase 4.8.2B / W16).
            oos_res = make_resource(
                setup,
                cat,
                resource_type="consumable",
                on_hand_qty=Decimal(0),
            )
            oos_res.low_stock_threshold = Decimal(2)
            inact_low_res = make_resource(
                setup,
                cat,
                resource_type="consumable",
                on_hand_qty=Decimal(1),
            )
            inact_low_res.low_stock_threshold = Decimal(3)
            inact_low_res.is_active = False
            asset = make_asset(setup, ok_res, is_bookable=True, status="available")

            req = ResourceRequest(
                request_number=f"REQ-{suffix}",
                requester_id=user_a.id,
                status="submitted",
            )
            proj = Project(
                code=f"PRJ-{suffix}",
                title="Dashboard Project",
                lead_id=user_a.id,
                created_by=user_a.id,
                status="active",
            )
            bk = MachineBooking(
                booking_number=f"BK-{suffix}",
                asset_id=asset.id,
                user_id=user_a.id,
                start_time=now + timedelta(hours=4),
                end_time=now + timedelta(hours=5),
                status="approved",
            )
            dmg = DamageReport(
                resource_id=low_res.id,
                resource_type=low_res.resource_type,
                reported_by=user_a.id,
                quantity_affected=Decimal(1),
                severity="low",
                status="open",
                description="Scratch",
            )
            maint = MaintenanceRecord(
                resource_id=ok_res.id,
                resource_type=ok_res.resource_type,
                asset_id=asset.id,
                created_by=admin.id,
                maintenance_type="preventive",
                status="planned",
                quantity_affected=Decimal(1),
                description="Tune-up",
                scheduled_start=now + timedelta(days=3),
                scheduled_end=now + timedelta(days=3, hours=1),
            )
            setup.add_all([req, proj, bk, dmg, maint])
            setup.flush()

            alloc = ResourceAllocation(
                allocation_source="direct_staff",
                resource_id=low_res.id,
                resource_type=low_res.resource_type,
                usage_mode=low_res.usage_mode,
                allocated_by=admin.id,
                allocated_to=user_a.id,
                allocated_qty=Decimal(1),
                status="active",
                notes="Dashboard test",
            )
            setup.add(alloc)
            setup.commit()

            n1_id, n2_id, n3_id = n1.id, n2.id, n3.id
            user_ids = [user_a.id, user_b.id, admin.id]
            role_ids = [admin_role.id]
            cat_ids = [cat.id]
            res_ids = [low_res.id, ok_res.id, oos_res.id, inact_low_res.id]
            asset_ids = [asset.id]
            proj_ids = [proj.id]
            req_ids = [req.id]

        client_a = _make_client(rt_engine)
        headers_a = _login(client_a, f"rep-a-{suffix}@example.com", password)

        client_b = _make_client(rt_engine)
        _login(client_b, f"rep-b-{suffix}@example.com", password)

        admin_client = _make_client(rt_engine)
        _login(admin_client, f"rep-admin-{suffix}@example.com", password)

        # 1. Notifications strictly scoped to recipient
        list_a = client_a.get("/api/v1/notifications?is_read=false")
        assert list_a.status_code == 200
        assert list_a.json()["total"] == 2
        ids_a = {item["id"] for item in list_a.json()["items"]}
        assert ids_a == {str(n1_id), str(n2_id)}
        assert client_a.get("/api/v1/notifications/unread-count").json() == {"unread_count": 2}

        # User A cannot mark User B's notification as read (403)
        assert (
            client_a.post(
                f"/api/v1/notifications/{n3_id}/read",
                headers=headers_a,
            ).status_code
            == 403
        )
        # CSRF required on mark-read
        assert (
            client_a.post(
                f"/api/v1/notifications/{n1_id}/read",
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )
        # Mark one read, then mark all remaining read
        assert (
            client_a.post(f"/api/v1/notifications/{n1_id}/read", headers=headers_a).status_code
            == 200
        )
        assert client_a.get("/api/v1/notifications/unread-count").json() == {"unread_count": 1}
        r_all = client_a.post("/api/v1/notifications/read-all", headers=headers_a)
        assert r_all.status_code == 200
        assert r_all.json() == {"marked_count": 1}
        assert client_a.get("/api/v1/notifications/unread-count").json() == {"unread_count": 0}
        # User B's notification remains unread
        assert client_b.get("/api/v1/notifications/unread-count").json() == {"unread_count": 1}

        # 2. Audit logs: read-only, permission-gated, date-range validated
        assert client_a.get("/api/v1/audit-logs").status_code == 403
        r_bad_dates = admin_client.get(
            "/api/v1/audit-logs",
            params={
                "from_time": (now + timedelta(days=1)).isoformat(),
                "to_time": now.isoformat(),
            },
        )
        assert r_bad_dates.status_code == 422
        r_audit = admin_client.get("/api/v1/audit-logs?action=auth.login&limit=10")
        assert r_audit.status_code == 200
        assert r_audit.json()["total"] >= 3
        assert "password_hash" not in r_audit.text.lower()
        assert "token_hash" not in r_audit.text.lower()

        # 3. Dashboard & low-stock reports: permission-gated, accurate, no PII
        assert client_a.get("/api/v1/reports/dashboard").status_code == 403
        assert client_a.get("/api/v1/reports/low-stock").status_code == 403

        r_dash = admin_client.get("/api/v1/reports/dashboard?upcoming_hours=48")
        assert r_dash.status_code == 200, r_dash.text
        dash = r_dash.json()
        assert dash["inventory"]["active_resource_count"] == 3
        assert Decimal(str(dash["inventory"]["total_on_hand_qty"])) == Decimal(7)
        # W16 exclusive dashboard counts: low_res only (excludes oos_res & inactive row)
        assert dash["inventory"]["low_stock_count"] == 1
        assert dash["inventory"]["out_of_stock_count"] == 1
        assert dash["pending_requests_count"] == 1
        assert dash["active_allocations_count"] == 1
        assert dash["upcoming_bookings_count"] == 1
        assert dash["maintenance_by_status"]["planned"] == 1
        assert dash["damage_by_status"]["open"] == 1
        assert dash["projects_by_status"]["active"] == 1
        assert f"rep-a-{suffix}@example.com" not in r_dash.text

        # W16 replenishment compatibility: /reports/low-stock stays inclusive (includes avail=0)
        r_low = admin_client.get("/api/v1/reports/low-stock")
        assert r_low.status_code == 200
        low_body = r_low.json()
        assert low_body["total"] == 2
        assert {item["id"] for item in low_body["items"]} == {str(res_ids[0]), str(res_ids[2])}
        assert all(item["sku"] is not None for item in low_body["items"])
        assert all(item["low_stock_threshold"] is not None for item in low_body["items"])
    finally:
        with Session(pg_engine) as cleanup:
            if res_ids:
                cleanup.execute(
                    delete(MaintenanceRecord).where(MaintenanceRecord.resource_id.in_(res_ids))
                )
                cleanup.execute(delete(DamageReport).where(DamageReport.resource_id.in_(res_ids)))
                cleanup.execute(
                    delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(res_ids))
                )
            if asset_ids:
                bk_subq = select(MachineBooking.id).where(MachineBooking.asset_id.in_(asset_ids))
                cleanup.execute(delete(BookingEvent).where(BookingEvent.booking_id.in_(bk_subq)))
                cleanup.execute(
                    delete(MachineBooking).where(MachineBooking.asset_id.in_(asset_ids))
                )
                cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
            if req_ids:
                cleanup.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            if proj_ids:
                cleanup.execute(delete(ProjectMember).where(ProjectMember.project_id.in_(proj_ids)))
                cleanup.execute(delete(Project).where(Project.id.in_(proj_ids)))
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


def test_phase_4_8_3l_c_independent_audit_read_and_ledger_boundaries(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Verify independent audit.read, inventory.read, and inventory.manage boundaries (L-C)."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []
    cat_ids: list[uuid.UUID] = []
    res_ids: list[uuid.UUID] = []

    try:
        with Session(pg_engine) as setup:
            perm_map: dict[str, Permission] = {}
            for code in (PERM_AUDIT_READ, PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
                p = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            pw_hash = hash_password(password)
            role_specs: dict[str, tuple[str, ...]] = {
                "inv_read": (PERM_INVENTORY_READ,),
                "inv_manage": (PERM_INVENTORY_MANAGE,),
                "inv_rm": (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE),
                "audit_only": (PERM_AUDIT_READ,),
            }
            emails: dict[str, str] = {}
            actor_ids: dict[str, uuid.UUID] = {}
            for key, perms in role_specs.items():
                role = Role(name=f"lc_{key}_{suffix}")
                email = f"lc-{key}-{suffix}@example.edu"
                user = User(
                    email=email,
                    full_name=f"LC {key}",
                    password_hash=pw_hash,
                    is_active=True,
                )
                setup.add_all([role, user])
                setup.flush()
                role_ids.append(role.id)
                user_ids.append(user.id)
                emails[key] = email
                actor_ids[key] = user.id
                for code in perms:
                    setup.add(
                        RolePermission(role_id=role.id, permission_id=perm_map[code].id)
                    )
                setup.add(UserRole(user_id=user.id, role_id=role.id))

            cat = Category(
                name=f"LC Cat {suffix}", slug=f"lc-cat-{suffix}", is_active=True
            )
            setup.add(cat)
            setup.flush()
            res = Resource(
                category_id=cat.id,
                sku=f"LC-SKU-{suffix}",
                name="LC Filament",
                resource_type="consumable",
                usage_mode="take_away",
                unit_of_measure="kg",
                on_hand_qty=Decimal("5.000"),
                low_stock_threshold=Decimal("1.000"),
                is_active=True,
            )
            setup.add(res)
            setup.flush()
            movement = InventoryMovement(
                resource_id=res.id,
                resource_type="consumable",
                movement_type="stock_receipt",
                quantity=Decimal("1.000"),
                on_hand_before=Decimal("4.000"),
                on_hand_after=Decimal("5.000"),
                reserved_before=Decimal("0.000"),
                reserved_after=Decimal("0.000"),
                allocated_before=Decimal("0.000"),
                allocated_after=Decimal("0.000"),
                unavailable_before=Decimal("0.000"),
                unavailable_after=Decimal("0.000"),
                actor_id=actor_ids["inv_rm"],
                reason="LC boundary seed movement",
            )
            setup.add(movement)
            setup.commit()
            cat_ids.append(cat.id)
            res_ids.append(res.id)
            res_id = res.id
            movement_id = movement.id

        def _boundary_snapshot() -> tuple:
            with Session(pg_engine) as snap:
                r = snap.get(Resource, res_id)
                assert r is not None
                counters = (
                    r.on_hand_qty,
                    r.reserved_qty,
                    r.allocated_qty,
                    r.unavailable_qty,
                    int(r.inventory_revision),
                    r.is_active,
                )
                moves = tuple(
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
                return (counters, moves, biz_audits, idems, notifs)

        clients: dict[str, TestClient] = {}
        headers: dict[str, dict[str, str]] = {}
        for key, email in emails.items():
            c = _make_client(rt_engine)
            headers[key] = _login(c, email, password)
            clients[key] = c

        # A. inventory.read without audit.read cannot access /api/v1/audit-logs
        r_a = clients["inv_read"].get("/api/v1/audit-logs")
        assert r_a.status_code == 403, r_a.text
        assert r_a.json() == {"detail": "Insufficient permissions."}

        # B. inventory.manage (alone or with inventory.read) without audit.read cannot read audits
        for key in ("inv_manage", "inv_rm"):
            r_b = clients[key].get("/api/v1/audit-logs")
            assert r_b.status_code == 403, (key, r_b.text)
            assert r_b.json() == {"detail": "Insufficient permissions."}

        # C. audit.read without inventory.read/manage can access /api/v1/audit-logs
        r_c = clients["audit_only"].get("/api/v1/audit-logs?action=auth.login&limit=10")
        assert r_c.status_code == 200, r_c.text
        assert r_c.json()["total"] >= 4
        assert "password_hash" not in r_c.text.lower()
        assert "token_hash" not in r_c.text.lower()

        # D. audit.read alone (and single R or M) cannot mutate inventory; zero business effects
        before_snap = _boundary_snapshot()
        for key in ("audit_only", "inv_read", "inv_manage"):
            r_d = clients[key].post(
                f"/api/v1/inventory/resources/{res_id}/receipts",
                json={"quantity": "2.000", "reason": f"Denied receipt by {key}"},
                headers={**headers[key], "Idempotency-Key": uuid.uuid4().hex},
            )
            assert r_d.status_code == 403, (key, r_d.text)
            assert r_d.json()["code"] == "PERMISSION_DENIED"
            assert _boundary_snapshot() == before_snap

        # E. Movement ledger follows inventory.read, not audit.read or inventory.manage alone
        for key in ("inv_read", "inv_rm"):
            r_ok = clients[key].get(
                "/api/v1/inventory/movements",
                params={"resource_id": str(res_id)},
            )
            assert r_ok.status_code == 200, (key, r_ok.text)
            assert str(movement_id) in {item["id"] for item in r_ok.json()["items"]}

        for key in ("audit_only", "inv_manage"):
            r_denied_mv = clients[key].get(
                "/api/v1/inventory/movements",
                params={"resource_id": str(res_id)},
            )
            assert r_denied_mv.status_code == 403, (key, r_denied_mv.text)
            assert r_denied_mv.json()["code"] == "PERMISSION_DENIED"
    finally:
        with Session(pg_engine) as cleanup:
            if user_ids:
                cleanup.execute(
                    delete(IdempotencyRecord).where(
                        IdempotencyRecord.actor_id.in_(user_ids)
                    )
                )
            if res_ids:
                cleanup.execute(
                    delete(InventoryMovement).where(
                        InventoryMovement.resource_id.in_(res_ids)
                    )
                )
                cleanup.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            if cat_ids:
                cleanup.execute(delete(Category).where(Category.id.in_(cat_ids)))
            if user_ids:
                cleanup.execute(
                    delete(Notification).where(Notification.recipient_id.in_(user_ids))
                )
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                cleanup.execute(
                    delete(UserSession).where(UserSession.user_id.in_(user_ids))
                )
                cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            if role_ids:
                cleanup.execute(
                    delete(RolePermission).where(RolePermission.role_id.in_(role_ids))
                )
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(
                    delete(Permission).where(Permission.id.in_(created_perm_ids))
                )
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
