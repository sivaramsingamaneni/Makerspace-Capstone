"""PostgreSQL runtime integration tests for Phase 9.4 operational intelligence APIs.

Authenticated strictly as ``makerspace_v2_test_runtime`` against ``makerspace_v2_test``.
"""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import PERM_REPORTS_READ
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    InventoryMovement,
    MachineBooking,
    Permission,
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


def _login(client: TestClient, email: str, password: str) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text


def test_operational_intelligence_metrics_auth_and_read_only(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    win_start = (now - timedelta(days=10)).isoformat()
    win_end = (now + timedelta(days=1)).isoformat()

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    cat_ids: list = []
    res_ids: list = []
    asset_ids: list = []
    booking_ids: list = []
    alloc_ids: list = []
    req_ids: list = []

    with Session(pg_engine) as db:
        perm = db.execute(
            select(Permission).where(Permission.code == PERM_REPORTS_READ)
        ).scalar_one_or_none()
        if perm is None:
            perm = Permission(code=PERM_REPORTS_READ)
            db.add(perm)
            db.flush()
            created_perm_ids.append(perm.id)

        rep_role = Role(name=f"intel_rep_{suffix}")
        plain_role = Role(name=f"intel_plain_{suffix}")
        db.add_all([rep_role, plain_role])
        db.flush()
        role_ids.extend([rep_role.id, plain_role.id])
        db.add(RolePermission(role_id=rep_role.id, permission_id=perm.id))

        pw_hash = hash_password(password)
        analyst = User(
            full_name="Intel Analyst",
            email=f"intel-analyst-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        student = User(
            full_name="Intel Student",
            email=f"intel-student-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([analyst, student])
        db.flush()
        user_ids.extend([analyst.id, student.id])
        db.add_all(
            [
                UserRole(user_id=analyst.id, role_id=rep_role.id),
                UserRole(user_id=student.id, role_id=plain_role.id),
            ]
        )

        cat = Category(name=f"Fab {suffix}", slug=f"fab-{suffix}")
        db.add(cat)
        db.flush()
        cat_ids.append(cat.id)

        laser = Resource(
            category_id=cat.id,
            sku=f"LASER-{suffix}",
            name="Laser Cutter A",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(1),
        )
        printer = Resource(
            category_id=cat.id,
            sku=f"PRNT-{suffix}",
            name="3D Printer B",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            on_hand_qty=Decimal(2),
        )
        drill = Resource(
            category_id=cat.id,
            sku=f"DRILL-{suffix}",
            name="Cordless Drill",
            resource_type="reusable_tool",
            usage_mode="take_away",
            unit_of_measure="unit",
            on_hand_qty=Decimal(4),
            reserved_qty=Decimal(1),
            allocated_qty=Decimal(1),
        )
        pla = Resource(
            category_id=cat.id,
            sku=f"PLA-{suffix}",
            name="PLA Filament",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="spool",
            on_hand_qty=Decimal("5.000"),
            reserved_qty=Decimal("1.000"),
            low_stock_threshold=Decimal("5.000"),
        )
        acrylic = Resource(
            category_id=cat.id,
            sku=f"ACR-{suffix}",
            name="Acrylic Sheet",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="sheet",
            on_hand_qty=Decimal("20.000"),
            low_stock_threshold=Decimal("3.000"),
        )
        # Depleted consumable verifies W16 inclusive replenishment compatibility.
        empty_tape = Resource(
            category_id=cat.id,
            sku=f"TAPE-{suffix}",
            name="Empty Tape",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="roll",
            on_hand_qty=Decimal("0.000"),
            low_stock_threshold=Decimal("2.000"),
        )
        db.add_all([laser, printer, drill, pla, acrylic, empty_tape])
        db.flush()
        res_ids.extend([laser.id, printer.id, drill.id, pla.id, acrylic.id, empty_tape.id])

        a_laser = ResourceAsset(
            resource_id=laser.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"TAG-L-{suffix}",
            status="available",
            is_bookable=True,
        )
        a_printer = ResourceAsset(
            resource_id=printer.id,
            resource_type="asset",
            usage_mode="onsite_only",
            asset_tag=f"TAG-P-{suffix}",
            status="maintenance",
            is_bookable=True,
        )
        db.add_all([a_laser, a_printer])
        db.flush()
        asset_ids.extend([a_laser.id, a_printer.id])

        # Tie on booking count (2 each), broken by scheduled_hours (laser=4h > printer=2h)
        b1 = MachineBooking(
            booking_number=f"BK-1-{suffix}",
            asset_id=a_laser.id,
            user_id=student.id,
            start_time=now - timedelta(days=5),
            end_time=now - timedelta(days=5) + timedelta(hours=2),
            status="completed",
        )
        b2 = MachineBooking(
            booking_number=f"BK-2-{suffix}",
            asset_id=a_laser.id,
            user_id=student.id,
            start_time=now - timedelta(days=3),
            end_time=now - timedelta(days=3) + timedelta(hours=2),
            status="approved",
        )
        b3 = MachineBooking(
            booking_number=f"BK-3-{suffix}",
            asset_id=a_laser.id,
            user_id=student.id,
            start_time=now - timedelta(days=2),
            end_time=now - timedelta(days=2) + timedelta(hours=1),
            status="no_show",
        )
        b4 = MachineBooking(
            booking_number=f"BK-4-{suffix}",
            asset_id=a_printer.id,
            user_id=student.id,
            start_time=now - timedelta(days=4),
            end_time=now - timedelta(days=4) + timedelta(hours=1),
            status="completed",
        )
        b5 = MachineBooking(
            booking_number=f"BK-5-{suffix}",
            asset_id=a_printer.id,
            user_id=student.id,
            start_time=now - timedelta(days=1),
            end_time=now - timedelta(days=1) + timedelta(hours=1),
            status="approved",
        )
        db.add_all([b1, b2, b3, b4, b5])
        db.flush()
        booking_ids.extend([b1.id, b2.id, b3.id, b4.id, b5.id])

        # Direct staff allocation for drill
        alloc = ResourceAllocation(
            allocation_source="direct_staff",
            resource_id=drill.id,
            resource_type="reusable_tool",
            usage_mode="take_away",
            allocated_by=analyst.id,
            allocated_to=student.id,
            allocated_qty=Decimal(1),
            status="active",
            allocated_at=now - timedelta(days=2),
            notes="Workshop checkout",
        )
        db.add(alloc)
        db.flush()
        alloc_ids.append(alloc.id)

        # Consumable movements: PLA has issue (5.5) + receipt (2.0); Acrylic has receipt only
        db.add_all(
            [
                InventoryMovement(
                    resource_id=pla.id,
                    resource_type="consumable",
                    movement_type="consumable_issue",
                    quantity=Decimal("5.500"),
                    on_hand_before=Decimal("10.500"),
                    on_hand_after=Decimal("5.000"),
                    reserved_before=Decimal("1.000"),
                    reserved_after=Decimal("1.000"),
                    allocated_before=Decimal(0),
                    allocated_after=Decimal(0),
                    unavailable_before=Decimal(0),
                    unavailable_after=Decimal(0),
                    actor_id=analyst.id,
                    reason="Issued for lab",
                    created_at=now - timedelta(days=2),
                ),
                InventoryMovement(
                    resource_id=acrylic.id,
                    resource_type="consumable",
                    movement_type="stock_receipt",
                    quantity=Decimal("10.000"),
                    on_hand_before=Decimal("10.000"),
                    on_hand_after=Decimal("20.000"),
                    reserved_before=Decimal(0),
                    reserved_after=Decimal(0),
                    allocated_before=Decimal(0),
                    allocated_after=Decimal(0),
                    unavailable_before=Decimal(0),
                    unavailable_after=Decimal(0),
                    actor_id=analyst.id,
                    reason="Restock delivery",
                    created_at=now - timedelta(days=3),
                ),
            ]
        )

        # Requests across statuses
        t_oldest = now - timedelta(days=6)
        reqs = [
            ResourceRequest(
                request_number=f"RQ-1-{suffix}",
                requester_id=student.id,
                status="submitted",
                submitted_at=t_oldest,
                created_at=t_oldest,
            ),
            ResourceRequest(
                request_number=f"RQ-2-{suffix}",
                requester_id=student.id,
                status="under_review",
                submitted_at=now - timedelta(days=2),
                created_at=now - timedelta(days=2),
            ),
            ResourceRequest(
                request_number=f"RQ-3-{suffix}",
                requester_id=student.id,
                status="approved",
                submitted_at=now - timedelta(days=1),
                created_at=now - timedelta(days=1),
            ),
            ResourceRequest(
                request_number=f"RQ-4-{suffix}",
                requester_id=student.id,
                status="rejected",
                submitted_at=now - timedelta(days=1),
                created_at=now - timedelta(days=1),
            ),
        ]
        db.add_all(reqs)
        db.flush()
        req_ids.extend([r.id for r in reqs])
        db.commit()

    try:
        # Unauthenticated denied
        anon = _make_client(rt_engine)
        assert anon.get("/api/v1/intelligence/requests/summary").status_code == 401

        # Missing reports.read denied
        stu_client = _make_client(rt_engine)
        _login(stu_client, f"intel-student-{suffix}@example.edu", password)
        assert stu_client.get("/api/v1/intelligence/consumables/stock").status_code == 403

        # Analyst with reports.read
        client = _make_client(rt_engine)
        _login(client, f"intel-analyst-{suffix}@example.edu", password)

        # 1. Most used (bookings) -> laser beats printer on tie-break scheduled_hours
        mu = client.get(
            "/api/v1/intelligence/most-used-resources",
            params={"metric_basis": "bookings", "start_date": win_start, "end_date": win_end},
        )
        assert mu.status_code == 200, mu.text
        mu_body = mu.json()
        assert mu_body["insufficient_data"] is False
        assert mu_body["items"][0]["name"] == "Laser Cutter A"
        assert mu_body["items"][0]["total_booking_count"] == 2
        assert mu_body["items"][0]["checked_in_or_completed_count"] == 1
        assert mu_body["items"][0]["no_show_count"] == 1
        assert Decimal(str(mu_body["items"][0]["scheduled_hours"])) == Decimal("4.00")
        assert mu_body["items"][1]["name"] == "3D Printer B"
        assert Decimal(str(mu_body["items"][1]["scheduled_hours"])) == Decimal("2.00")

        # 2. Most used (allocations)
        ma = client.get(
            "/api/v1/intelligence/most-used-resources",
            params={"metric_basis": "allocations", "start_date": win_start, "end_date": win_end},
        )
        assert ma.status_code == 200
        assert ma.json()["items"][0]["name"] == "Cordless Drill"
        assert Decimal(str(ma.json()["items"][0]["total_allocated_qty"])) == Decimal(1)

        # 3. Consumable stock & low-stock (inclusive replenishment: includes available=0)
        cs = client.get("/api/v1/intelligence/consumables/stock", params={"low_stock_only": "true"})
        assert cs.status_code == 200
        assert cs.json()["total"] == 2
        assert cs.json()["low_stock_total"] == 2
        cs_by_name = {i["name"]: i for i in cs.json()["items"]}
        assert Decimal(str(cs_by_name["PLA Filament"]["available_qty"])) == Decimal("4.000")
        assert cs_by_name["PLA Filament"]["is_low_stock"] is True
        assert Decimal(str(cs_by_name["Empty Tape"]["available_qty"])) == Decimal("0.000")
        assert cs_by_name["Empty Tape"]["is_low_stock"] is True

        # 4. Consumable depletion: PLA has rate 5.5/11 = 0.5/day; Acrylic has insufficient_history
        cd = client.get(
            "/api/v1/intelligence/consumables/depletion",
            params={"start_date": win_start, "end_date": win_end},
        )
        assert cd.status_code == 200, cd.text
        cd_items = {i["name"]: i for i in cd.json()["items"]}
        assert Decimal(str(cd_items["PLA Filament"]["issued_qty"])) == Decimal("5.500")
        assert Decimal(str(cd_items["PLA Filament"]["daily_depletion_rate"])) == Decimal("0.5000")
        assert Decimal(str(cd_items["PLA Filament"]["estimated_days_remaining"])) == Decimal("8.00")
        assert cd_items["PLA Filament"]["insufficient_history"] is False
        assert cd_items["Acrylic Sheet"]["daily_depletion_rate"] is None
        assert cd_items["Acrylic Sheet"]["insufficient_history"] is True
        assert Decimal(str(cd_items["Acrylic Sheet"]["received_qty"])) == Decimal("10.000")

        # 5. Utilization
        ut = client.get("/api/v1/intelligence/utilization")
        assert ut.status_code == 200
        ut_map = {i["name"]: i for i in ut.json()["items"]}
        assert Decimal(str(ut_map["Cordless Drill"]["utilization_ratio"])) == Decimal("0.5000")
        assert ut_map["Cordless Drill"]["active_allocation_count"] == 1
        assert ut_map["3D Printer B"]["asset_status_counts"] == {"maintenance": 1}
        assert ut_map["PLA Filament"]["asset_status_counts"] == {}

        # 6. Requests summary
        rs = client.get(
            "/api/v1/intelligence/requests/summary",
            params={"start_date": win_start, "end_date": win_end},
        )
        assert rs.status_code == 200
        rs_body = rs.json()
        assert rs_body["total_requests"] == 4
        assert rs_body["pending_approval_count"] == 2
        assert rs_body["active_fulfillment_count"] == 1
        assert rs_body["by_status"]["submitted"] == 1
        assert rs_body["by_status"]["under_review"] == 1
        assert rs_body["oldest_pending_submitted_at"] is not None

        # Invalid date window -> 422
        bad = client.get(
            "/api/v1/intelligence/most-used-resources",
            params={"start_date": win_end, "end_date": win_start},
        )
        assert bad.status_code == 422

        # Verify read-only: row counts unchanged
        with Session(pg_engine) as chk:
            assert chk.execute(select(func.count(ResourceRequest.id))).scalar_one() == 4
            assert chk.execute(select(func.count(MachineBooking.id))).scalar_one() == 5
            assert chk.execute(select(func.count(InventoryMovement.id))).scalar_one() == 2
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cleanup.execute(delete(InventoryMovement))
            cleanup.execute(delete(ResourceAllocation).where(ResourceAllocation.id.in_(alloc_ids)))
            cleanup.execute(delete(MachineBooking).where(MachineBooking.id.in_(booking_ids)))
            cleanup.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(req_ids)))
            cleanup.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
            cleanup.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            cleanup.execute(delete(Category).where(Category.id.in_(cat_ids)))
            cleanup.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
