"""PostgreSQL runtime integration tests for Phase 4 Task 3 Resource Management APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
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


def test_resource_crud_filters_sorting_permissions_and_soft_deactivate(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []
    cat_a_id: uuid.UUID
    cat_b_id: uuid.UUID
    mgr_id: uuid.UUID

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

        mgr_role = Role(name=f"res_mgr_{suffix}")
        rdr_role = Role(name=f"res_rdr_{suffix}")
        plain_role = Role(name=f"res_plain_{suffix}")
        db.add_all([mgr_role, rdr_role, plain_role])
        db.flush()
        role_ids.extend([mgr_role.id, rdr_role.id, plain_role.id])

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
            full_name="Res Manager",
            email=f"res-mgr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rdr = User(
            full_name="Res Reader",
            email=f"res-rdr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain = User(
            full_name="Res Plain",
            email=f"res-plain-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr, rdr, plain])
        db.flush()
        mgr_id = mgr.id
        user_ids.extend([mgr.id, rdr.id, plain.id])

        db.add_all(
            [
                UserRole(user_id=mgr.id, role_id=mgr_role.id),
                UserRole(user_id=rdr.id, role_id=rdr_role.id),
                UserRole(user_id=plain.id, role_id=plain_role.id),
            ]
        )

        cat_a = Category(name=f"Machines {suffix}", slug=f"machines-{suffix}")
        cat_b = Category(name=f"Consumables {suffix}", slug=f"consumables-{suffix}")
        db.add_all([cat_a, cat_b])
        db.flush()
        cat_a_id = cat_a.id
        cat_b_id = cat_b.id
        db.commit()

    try:
        # Unauthenticated & missing inventory.read checks
        anon = _make_client(rt_engine)
        assert anon.get("/api/v1/inventory/resources").status_code == 401

        plain_c = _make_client(rt_engine)
        _login(plain_c, f"res-plain-{suffix}@example.edu", password)
        assert plain_c.get("/api/v1/inventory/resources").status_code == 403

        # Reader can list/get but cannot create/update/deactivate
        rdr_c = _make_client(rt_engine)
        rdr_h = _login(rdr_c, f"res-rdr-{suffix}@example.edu", password)
        assert rdr_c.get("/api/v1/inventory/resources").status_code == 200
        assert (
            rdr_c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": f"BLK-{suffix}",
                    "name": "Blocked Resource",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                },
                headers=rdr_h,
            ).status_code
            == 403
        )

        # Manager client
        c = _make_client(rt_engine)
        h = _login(c, f"res-mgr-{suffix}@example.edu", password)

        # CSRF enforced on mutation
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": f"NOCSRF-{suffix}",
                    "name": "No CSRF",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                },
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # Validation failures
        # 1. consumable with onsite_only -> 422
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": f"BADMODE-{suffix}",
                    "name": "Bad Mode",
                    "resource_type": "consumable",
                    "usage_mode": "onsite_only",
                },
                headers=h,
            ).status_code
            == 422
        )
        # 2. non-consumable fractional low_stock_threshold -> 422
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_a_id),
                    "sku": f"FRAC-{suffix}",
                    "name": "Bad Threshold",
                    "resource_type": "asset",
                    "usage_mode": "onsite_only",
                    "low_stock_threshold": "1.5",
                },
                headers=h,
            ).status_code
            == 422
        )
        # 3. negative low_stock_threshold -> 422
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": f"NEG-{suffix}",
                    "name": "Negative Threshold",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                    "low_stock_threshold": "-1",
                },
                headers=h,
            ).status_code
            == 422
        )
        # 3b. W03: explicit JSON null threshold rejected on POST (422 VALIDATION_ERROR)
        r_create_null = c.post(
            "/api/v1/inventory/resources",
            json={
                "category_id": str(cat_b_id),
                "sku": f"NULL-{suffix}",
                "name": "Null Threshold",
                "resource_type": "consumable",
                "usage_mode": "take_away",
                "low_stock_threshold": None,
            },
            headers=h,
        )
        assert r_create_null.status_code == 422
        assert r_create_null.json()["code"] == "VALIDATION_ERROR"
        assert isinstance(r_create_null.json()["detail"], list)
        # 3c. W18/W03: POST excess precision, above-max, and non-finite string thresholds -> 422
        bad_skus = []
        with Session(pg_engine) as chk:
            created_audits_before = len(
                chk.scalars(
                    select(AuditLog.id).where(
                        AuditLog.actor_id == mgr_id,
                        AuditLog.action == "resource.created",
                    )
                ).all()
            )
        for idx, bad_val in enumerate(("0.0001", "100000000000", "NaN")):
            bad_sku = f"BADT-{idx}-{suffix}"
            bad_skus.append(bad_sku)
            r_bad_thresh = c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": bad_sku,
                    "name": "Bad Create Threshold",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                    "low_stock_threshold": bad_val,
                },
                headers=h,
            )
            assert r_bad_thresh.status_code == 422, f"{bad_val}: {r_bad_thresh.text}"
            assert r_bad_thresh.json()["code"] == "VALIDATION_ERROR"
        with Session(pg_engine) as chk:
            assert chk.scalars(select(Resource.id).where(Resource.sku.in_(bad_skus))).all() == []
            created_audits_after = len(
                chk.scalars(
                    select(AuditLog.id).where(
                        AuditLog.actor_id == mgr_id,
                        AuditLog.action == "resource.created",
                    )
                ).all()
            )
            assert created_audits_after == created_audits_before
        # 4. missing category -> 404
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(uuid.uuid4()),
                    "sku": f"NOCAT-{suffix}",
                    "name": "No Category",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                },
                headers=h,
            ).status_code
            == 404
        )

        # Create consumable (take_away) with fractional threshold
        r_cons = c.post(
            "/api/v1/inventory/resources",
            json={
                "category_id": str(cat_b_id),
                "sku": f"PLA-{suffix}",
                "name": "PLA Filament 100%",
                "resource_type": "consumable",
                "usage_mode": "take_away",
                "unit_of_measure": "kg",
                "description": "Standard spool",
                "location": "Shelf B1",
                "low_stock_threshold": "2.5",
                "requires_approval": True,
            },
            headers=h,
        )
        assert r_cons.status_code == 201, r_cons.text
        cons_data = r_cons.json()
        cons_id = cons_data["id"]
        assert Decimal(cons_data["on_hand_qty"]) == Decimal(0)
        assert Decimal(cons_data["available_qty"]) == Decimal(0)
        assert Decimal(cons_data["low_stock_threshold"]) == Decimal("2.5")
        assert cons_data["sku"] == f"PLA-{suffix}"
        assert cons_data["created_at"] is not None
        assert cons_data["updated_at"] is not None

        # W03: PATCH explicit null rejects (persisted value unchanged); omitted preserves; 0 valid
        r_patch_null = c.patch(
            f"/api/v1/inventory/resources/{cons_id}",
            json={"low_stock_threshold": None},
            headers=h,
        )
        assert r_patch_null.status_code == 422
        assert r_patch_null.json()["code"] == "VALIDATION_ERROR"
        assert Decimal(
            c.get(f"/api/v1/inventory/resources/{cons_id}").json()["low_stock_threshold"]
        ) == Decimal("2.5")
        r_patch_omit = c.patch(
            f"/api/v1/inventory/resources/{cons_id}",
            json={"name": "PLA Filament 100%"},
            headers=h,
        )
        assert r_patch_omit.status_code == 200
        assert Decimal(r_patch_omit.json()["low_stock_threshold"]) == Decimal("2.5")
        r_patch_zero = c.patch(
            f"/api/v1/inventory/resources/{cons_id}",
            json={"low_stock_threshold": "0"},
            headers=h,
        )
        assert r_patch_zero.status_code == 200
        assert Decimal(r_patch_zero.json()["low_stock_threshold"]) == Decimal(0)

        resource_url = f"/api/v1/inventory/resources/{cons_id}"
        max_threshold = c.patch(
            resource_url, json={"low_stock_threshold": "99999999999.999"}, headers=h
        )
        assert max_threshold.status_code == 200, max_threshold.text
        for invalid in ("0.0001", "100000000000", None):
            denied_threshold = c.patch(
                resource_url, json={"low_stock_threshold": invalid}, headers=h
            )
            assert denied_threshold.status_code == 422, denied_threshold.text
            assert denied_threshold.json()["code"] == "VALIDATION_ERROR"
        assert Decimal(c.get(resource_url).json()["low_stock_threshold"]) == Decimal(
            "99999999999.999"
        )

        assert (
            c.patch(
                f"/api/v1/inventory/resources/{cons_id}",
                json={"low_stock_threshold": "2.5"},
                headers=h,
            ).status_code
            == 200
        )

        # Duplicate SKU -> 409
        assert (
            c.post(
                "/api/v1/inventory/resources",
                json={
                    "category_id": str(cat_b_id),
                    "sku": f"PLA-{suffix}",
                    "name": "Duplicate SKU",
                    "resource_type": "consumable",
                    "usage_mode": "take_away",
                },
                headers=h,
            ).status_code
            == 409
        )

        # Create serialized asset resource (onsite_only)
        r_asset_res = c.post(
            "/api/v1/inventory/resources",
            json={
                "category_id": str(cat_a_id),
                "sku": f"LSR-{suffix}",
                "name": "Alpha Laser Cutter",
                "resource_type": "asset",
                "usage_mode": "onsite_only",
                "description": "CO2 laser",
                "location": "Bay 3",
                "low_stock_threshold": "1",
            },
            headers=h,
        )
        assert r_asset_res.status_code == 201, r_asset_res.text
        asset_res_id = r_asset_res.json()["id"]

        # Reader can GET detail; manager endpoints reject reader mutations
        assert rdr_c.get(f"/api/v1/inventory/resources/{asset_res_id}").status_code == 200
        assert (
            rdr_c.patch(
                f"/api/v1/inventory/resources/{asset_res_id}",
                json={"name": "Nope"},
                headers=rdr_h,
            ).status_code
            == 403
        )
        assert (
            rdr_c.post(
                f"/api/v1/inventory/resources/{asset_res_id}/deactivate",
                headers=rdr_h,
            ).status_code
            == 403
        )

        # Seed a ResourceAsset + InventoryMovement directly via pg_engine (setup only)
        asset_tag = f"TAG-{suffix}"
        with Session(pg_engine) as db:
            res_row = db.execute(
                select(Resource).where(Resource.id == uuid.UUID(asset_res_id))
            ).scalar_one()
            res_row.on_hand_qty = Decimal(5)
            asset_row = ResourceAsset(
                resource_id=res_row.id,
                resource_type="asset",
                usage_mode="onsite_only",
                asset_tag=asset_tag,
                status="available",
                condition="good",
                is_bookable=True,
                max_booking_duration_minutes=120,
            )
            db.add(asset_row)
            db.flush()
            mv = InventoryMovement(
                resource_id=res_row.id,
                resource_type="asset",
                asset_id=asset_row.id,
                movement_type="stock_receipt",
                quantity=Decimal(1),
                on_hand_before=Decimal(4),
                on_hand_after=Decimal(5),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=mgr_id,
                reason="Initial test setup receipt",
            )
            db.add(mv)
            db.commit()
            asset_id = asset_row.id
            mv_id = mv.id

        # PATCH rejects extra forbidden stock/type/mode fields (extra="forbid")
        for bad_payload in (
            {"on_hand_qty": "99"},
            {"reserved_qty": "1"},
            {"resource_type": "consumable"},
            {"usage_mode": "both"},
        ):
            assert (
                c.patch(
                    f"/api/v1/inventory/resources/{asset_res_id}",
                    json=bad_payload,
                    headers=h,
                ).status_code
                == 422
            )

        # PATCH updates metadata and clears nullable description/location with explicit null
        r_upd = c.patch(
            f"/api/v1/inventory/resources/{asset_res_id}",
            json={
                "name": "Alpha Laser Pro",
                "description": None,
                "location": None,
                "requires_approval": False,
            },
            headers=h,
        )
        assert r_upd.status_code == 200, r_upd.text
        upd_data = r_upd.json()
        assert upd_data["name"] == "Alpha Laser Pro"
        assert upd_data["description"] is None
        assert upd_data["location"] is None
        assert upd_data["requires_approval"] is False
        assert Decimal(upd_data["on_hand_qty"]) == Decimal(5)

        # GET /resources: filters, LIKE-escaped search, pagination, allowlisted sorting
        assert c.get("/api/v1/inventory/resources", params={"category_id": str(cat_a_id)}).json()[
            "total"
        ] == 1
        assert (
            c.get("/api/v1/inventory/resources", params={"resource_type": "consumable"}).json()[
                "total"
            ]
            == 1
        )
        # W16 (jointly approved contract change in Phase 4.8.2B):
        # low_stock_only is now exclusive (available > 0 AND available <= threshold).
        # Consumable (avail 0, threshold 2.5) is out_of_stock, NOT low_stock; asset (avail 5 > 1)
        # is in_stock. Previously this asserted inclusive overlap returning [cons_id].
        low_resp = c.get("/api/v1/inventory/resources", params={"low_stock_only": "true"})
        assert low_resp.status_code == 200
        assert low_resp.json()["total"] == 0
        assert low_resp.json()["items"] == []

        # Escaped LIKE search for literal "%"
        q_resp = c.get("/api/v1/inventory/resources", params={"q": "100%"})
        assert q_resp.status_code == 200
        assert [item["id"] for item in q_resp.json()["items"]] == [cons_id]

        # Pagination
        pg_resp = c.get("/api/v1/inventory/resources", params={"limit": 1, "offset": 0})
        assert pg_resp.status_code == 200
        assert pg_resp.json()["total"] == 2
        assert len(pg_resp.json()["items"]) == 1

        # Valid sorting (desc by on_hand_qty puts asset first)
        sort_resp = c.get(
            "/api/v1/inventory/resources",
            params={"sort_by": "on_hand_qty", "sort_order": "desc"},
        )
        assert sort_resp.status_code == 200
        assert sort_resp.json()["items"][0]["id"] == asset_res_id

        # Unsupported sort_by rejected with 422
        assert (
            c.get(
                "/api/v1/inventory/resources",
                params={"sort_by": "password_hash"},
            ).status_code
            == 422
        )

        # Soft-deactivate asset resource (leaves ResourceAsset and InventoryMovement intact)
        r_deact = c.post(f"/api/v1/inventory/resources/{asset_res_id}/deactivate", headers=h)
        assert r_deact.status_code == 200, r_deact.text
        assert r_deact.json()["is_active"] is False

        # Repeat deactivate is idempotent
        assert (
            c.post(f"/api/v1/inventory/resources/{asset_res_id}/deactivate", headers=h).status_code
            == 200
        )

        # Filter is_active
        assert (
            c.get("/api/v1/inventory/resources", params={"is_active": "false"}).json()["items"][0][
                "id"
            ]
            == asset_res_id
        )
        assert (
            c.get("/api/v1/inventory/resources", params={"is_active": "true"}).json()["items"][0][
                "id"
            ]
            == cons_id
        )

        # Verify ResourceAsset, InventoryMovement, and AuditLog rows preserved/written
        with Session(pg_engine) as chk:
            assert (
                chk.execute(
                    select(ResourceAsset.id).where(ResourceAsset.id == asset_id)
                ).scalar_one_or_none()
                == asset_id
            )
            assert (
                chk.execute(
                    select(InventoryMovement.id).where(InventoryMovement.id == mv_id)
                ).scalar_one_or_none()
                == mv_id
            )
            actions = set(
                chk.execute(
                    select(AuditLog.action).where(AuditLog.entity_type == "resource")
                )
                .scalars()
                .all()
            )
            assert {"resource.created", "resource.updated", "resource.deactivated"}.issubset(
                actions
            )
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
