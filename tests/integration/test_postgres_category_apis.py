"""PostgreSQL runtime integration tests for Phase 4 Task 2 Category Management APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

from collections.abc import Generator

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
    Permission,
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


def test_category_crud_hierarchy_permissions_and_soft_deactivate(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids, role_ids, created_perm_ids = [], [], []
    cat_ids: list = []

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

        mgr_role = Role(name=f"cat_mgr_{suffix}")
        rdr_role = Role(name=f"cat_rdr_{suffix}")
        plain_role = Role(name=f"cat_plain_{suffix}")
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
            full_name="Cat Manager",
            email=f"cat-mgr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        rdr = User(
            full_name="Cat Reader",
            email=f"cat-rdr-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        plain = User(
            full_name="Cat Plain",
            email=f"cat-plain-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr, rdr, plain])
        db.flush()
        user_ids.extend([mgr.id, rdr.id, plain.id])

        db.add_all(
            [
                UserRole(user_id=mgr.id, role_id=mgr_role.id),
                UserRole(user_id=rdr.id, role_id=rdr_role.id),
                UserRole(user_id=plain.id, role_id=plain_role.id),
            ]
        )
        db.commit()

    try:
        # Unauthenticated & plain user checks
        anon = _make_client(rt_engine)
        assert anon.get("/api/v1/inventory/categories").status_code == 401

        plain_c = _make_client(rt_engine)
        _login(plain_c, f"cat-plain-{suffix}@example.edu", password)
        assert plain_c.get("/api/v1/inventory/categories").status_code == 403

        # Reader can read but cannot mutate
        rdr_c = _make_client(rt_engine)
        rdr_h = _login(rdr_c, f"cat-rdr-{suffix}@example.edu", password)
        assert rdr_c.get("/api/v1/inventory/categories").status_code == 200
        assert (
            rdr_c.post(
                "/api/v1/inventory/categories",
                json={"name": "Blocked", "slug": f"blocked-{suffix}"},
                headers=rdr_h,
            ).status_code
            == 403
        )

        # Manager full lifecycle
        c = _make_client(rt_engine)
        h = _login(c, f"cat-mgr-{suffix}@example.edu", password)

        # CSRF enforced
        assert (
            c.post(
                "/api/v1/inventory/categories",
                json={"name": "NoCSRF", "slug": f"nocsrf-{suffix}"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # Invalid slug -> 422
        assert (
            c.post(
                "/api/v1/inventory/categories",
                json={"name": "Bad Slug", "slug": "INVALID SLUG!"},
                headers=h,
            ).status_code
            == 422
        )

        # Create root -> child -> grandchild
        r_root = c.post(
            "/api/v1/inventory/categories",
            json={
                "name": "Fabrication",
                "slug": f"fab-{suffix}",
                "description": "Main shop",
            },
            headers=h,
        )
        assert r_root.status_code == 201, r_root.text
        root_id = r_root.json()["id"]
        cat_ids.append(root_id)

        # Duplicate slug -> 409
        assert (
            c.post(
                "/api/v1/inventory/categories",
                json={"name": "Dup", "slug": f"fab-{suffix}"},
                headers=h,
            ).status_code
            == 409
        )

        r_child = c.post(
            "/api/v1/inventory/categories",
            json={"name": "Laser Tools", "slug": f"laser-{suffix}", "parent_id": root_id},
            headers=h,
        )
        assert r_child.status_code == 201, r_child.text
        child_id = r_child.json()["id"]
        cat_ids.append(child_id)

        r_grand = c.post(
            "/api/v1/inventory/categories",
            json={"name": "Optics 100%", "slug": f"optics-{suffix}", "parent_id": child_id},
            headers=h,
        )
        assert r_grand.status_code == 201, r_grand.text
        grand_id = r_grand.json()["id"]
        cat_ids.append(grand_id)

        # List filtering & LIKE-escaped search
        assert c.get("/api/v1/inventory/categories", params={"root_only": "true"}).json()[
            "total"
        ] == 1
        assert (
            c.get("/api/v1/inventory/categories", params={"parent_id": root_id}).json()["total"]
            == 1
        )
        assert (
            c.get("/api/v1/inventory/categories", params={"q": "100%"}).json()["items"][0]["id"]
            == grand_id
        )

        # Update name + clear description via explicit null
        r_upd = c.patch(
            f"/api/v1/inventory/categories/{root_id}",
            json={"name": "Digital Fabrication", "description": None},
            headers=h,
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["name"] == "Digital Fabrication"
        assert r_upd.json()["description"] is None

        # Cycle checks: self-parent & multi-hop root -> grandchild rejected (422)
        assert (
            c.patch(
                f"/api/v1/inventory/categories/{root_id}/parent",
                json={"parent_id": root_id},
                headers=h,
            ).status_code
            == 422
        )
        assert (
            c.patch(
                f"/api/v1/inventory/categories/{root_id}/parent",
                json={"parent_id": grand_id},
                headers=h,
            ).status_code
            == 422
        )

        # Deactivating parent while active children exist is blocked (409)
        assert (
            c.post(f"/api/v1/inventory/categories/{root_id}/deactivate", headers=h).status_code
            == 409
        )

        # Deactivating bottom-up (leaf -> child -> root) succeeds without cascading
        assert (
            c.post(f"/api/v1/inventory/categories/{grand_id}/deactivate", headers=h).status_code
            == 200
        )
        assert (
            c.post(f"/api/v1/inventory/categories/{child_id}/deactivate", headers=h).status_code
            == 200
        )
        r_deact = c.post(f"/api/v1/inventory/categories/{root_id}/deactivate", headers=h)
        assert r_deact.status_code == 200
        assert r_deact.json()["is_active"] is False

        # Reactivating child while root is inactive is blocked (409)
        assert (
            c.post(
                f"/api/v1/inventory/categories/{child_id}/reactivate",
                json={"reason": "Should fail inactive parent"},
                headers=h,
            ).status_code
            == 409
        )

        # Reactivating root succeeds; child stays inactive (no cascade)
        r_react = c.post(
            f"/api/v1/inventory/categories/{root_id}/reactivate",
            json={"reason": "Reopened shop"},
            headers=h,
        )
        assert r_react.status_code == 200
        assert r_react.json()["is_active"] is True
        assert c.get(f"/api/v1/inventory/categories/{child_id}").json()["is_active"] is False

        # Second reactivate is idempotent
        assert (
            c.post(
                f"/api/v1/inventory/categories/{root_id}/reactivate",
                json={"reason": "Already active"},
                headers=h,
            ).status_code
            == 200
        )

        # Deactivating root again requires deactivating nothing (child already inactive)
        assert (
            c.post(f"/api/v1/inventory/categories/{root_id}/deactivate", headers=h).status_code
            == 200
        )
        # Second deactivate is idempotent
        assert (
            c.post(f"/api/v1/inventory/categories/{root_id}/deactivate", headers=h).status_code
            == 200
        )

        # Verify audit trail written
        with Session(pg_engine) as chk:
            actions = set(
                chk.execute(
                    select(AuditLog.action).where(AuditLog.entity_type == "category")
                )
                .scalars()
                .all()
            )
            assert {"category.created", "category.updated", "category.deactivated"}.issubset(
                actions
            )
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()
