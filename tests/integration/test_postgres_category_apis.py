"""PostgreSQL runtime integration tests for Phase 4 Task 2 Category Management APIs.

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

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
    Resource,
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


def _bound_client(client, connection):
    bound = _make_client(connection.engine)
    bound.cookies.update(client.cookies)

    def db_override():
        with Session(
            connection,
            join_transaction_mode="create_savepoint",
            autoflush=False,
            expire_on_commit=False,
        ) as db:
            yield db

    bound.app.dependency_overrides[get_db] = db_override
    return bound


def _race_category_requests(
    rt_engine, pg_engine, client, contender, headers, first, second
):
    """Keep the winning HTTP transaction open until PostgreSQL confirms the loser waits."""
    with rt_engine.connect() as holder, rt_engine.connect() as waiter:
        holder.begin()
        waiter.begin()
        for conn in (holder, waiter):
            assert conn.scalar(text("SHOW transaction_isolation")) == "read committed"
            conn.execute(text("SET LOCAL statement_timeout = '10s'"))
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        waiter_pid = waiter.scalar(text("SELECT pg_backend_pid()"))
        with (
            _bound_client(client, holder) as winning_client,
            _bound_client(contender, waiter) as losing_client,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            winner = winning_client.request(
                first[0], first[1], json=first[2], headers=headers[0]
            )
            assert winner.status_code == first[3], winner.text
            pending = pool.submit(
                losing_client.request,
                second[0],
                second[1],
                json=second[2],
                headers=headers[1],
            )
            try:
                deadline = monotonic() + 5
                with pg_engine.connect().execution_options(
                    isolation_level="AUTOCOMMIT"
                ) as watch:
                    while monotonic() < deadline:
                        if watch.scalar(
                            text("""
                            SELECT EXISTS (
                                SELECT 1 FROM pg_locks
                                WHERE pid = :waiter AND locktype = 'advisory' AND NOT granted
                            ) AND :holder = ANY(pg_blocking_pids(:waiter))
                            """),
                            {"holder": holder_pid, "waiter": waiter_pid},
                        ):
                            break
                        if pending.done():
                            pytest.fail(
                                f"Contender finished before the advisory wait: {pending.result().text}"
                            )
                        Event().wait(0.02)
                    else:
                        pytest.fail(
                            "Contender never waited on the winner's advisory lock"
                        )
                holder.commit()
                return winner, pending.result(timeout=11)
            finally:
                if holder.in_transaction():
                    holder.rollback()


def _check_assignment_races(rt_engine, pg_engine, client, contender, headers, actor_id):
    base = "/api/v1/inventory"
    for action in (
        "child-create",
        "resource-create",
        "resource-move",
        "resource-reactivate",
        "child-reactivate",
        "child-move",
    ):
        for assignment_first in (True, False):
            suffix = make_unique_suffix()
            target_slug = f"w14-target-{suffix}"
            child_slug = f"w14-child-{suffix}"
            source_slug = f"w14-source-{suffix}"
            sku = f"W14-{suffix}"
            with Session(pg_engine) as db:
                target = Category(name="Race target", slug=target_slug)
                source = Category(name="Race source", slug=source_slug)
                db.add_all([target, source])
                db.flush()
                target_id, source_id = target.id, source.id
                subject_id = None
                if action in {"resource-move", "resource-reactivate"}:
                    subject = Resource(
                        name="Race resource",
                        sku=sku,
                        category_id=source_id
                        if action == "resource-move"
                        else target_id,
                        resource_type="consumable",
                        usage_mode="take_away",
                        unit_of_measure="unit",
                        is_active=action == "resource-move",
                    )
                elif action in {"child-reactivate", "child-move"}:
                    subject = Category(
                        name="Race child",
                        slug=child_slug,
                        parent_id=target_id
                        if action == "child-reactivate"
                        else source_id,
                        is_active=action == "child-move",
                    )
                else:
                    subject = None
                if subject is not None:
                    db.add(subject)
                    db.flush()
                    subject_id = subject.id
                db.commit()

            category = f"{base}/categories"
            resource = f"{base}/resources"
            requests = {
                "child-create": (
                    "POST",
                    category,
                    {
                        "name": "Race child",
                        "slug": child_slug,
                        "parent_id": str(target_id),
                    },
                    201,
                    "category.created",
                    "CATEGORY_DEPENDENCY",
                ),
                "resource-create": (
                    "POST",
                    resource,
                    {
                        "name": "Race resource",
                        "sku": sku,
                        "category_id": str(target_id),
                        "resource_type": "consumable",
                    },
                    201,
                    "resource.created",
                    "LIFECYCLE_CONFLICT",
                ),
                "resource-move": (
                    "PATCH",
                    f"{resource}/{subject_id}",
                    {"category_id": str(target_id)},
                    200,
                    "resource.updated",
                    "LIFECYCLE_CONFLICT",
                ),
                "resource-reactivate": (
                    "POST",
                    f"{resource}/{subject_id}/reactivate",
                    {"reason": "W14 race"},
                    200,
                    "resource.reactivated",
                    "LIFECYCLE_CONFLICT",
                ),
                "child-reactivate": (
                    "POST",
                    f"{category}/{subject_id}/reactivate",
                    {"reason": "W14 race"},
                    200,
                    "category.reactivated",
                    "CATEGORY_DEPENDENCY",
                ),
                "child-move": (
                    "PATCH",
                    f"{category}/{subject_id}/parent",
                    {"parent_id": str(target_id)},
                    200,
                    "category.parent_updated",
                    "CATEGORY_DEPENDENCY",
                ),
            }
            assignment = requests[action]
            deactivation = ("POST", f"{category}/{target_id}/deactivate", None, 200)
            first, second = (
                (assignment, deactivation)
                if assignment_first
                else (deactivation, assignment)
            )
            try:
                with Session(pg_engine) as db:
                    audits = set(
                        db.scalars(
                            select(AuditLog.id).where(AuditLog.actor_id == actor_id)
                        )
                    )
                winner, loser = _race_category_requests(
                    rt_engine, pg_engine, client, contender, headers, first, second
                )
                assert loser.status_code == 409, (action, assignment_first, loser.text)
                assert loser.json()["code"] == (
                    "CATEGORY_DEPENDENCY" if assignment_first else assignment[5]
                )
                assert isinstance(loser.json()["detail"], str)
                with Session(pg_engine) as db:
                    assert db.get(Category, target_id).is_active is assignment_first
                    if action.startswith("child"):
                        row = db.scalar(
                            select(Category).where(Category.slug == child_slug)
                        )
                        parent_attr = "parent_id"
                    else:
                        row = db.scalar(select(Resource).where(Resource.sku == sku))
                        parent_attr = "category_id"
                    if assignment_first:
                        assert row.is_active and getattr(row, parent_attr) == target_id
                    elif action.endswith("create"):
                        assert row is None
                    else:
                        assert row.id == subject_id
                        assert row.is_active is action.endswith("move")
                        assert getattr(row, parent_attr) == (
                            source_id if action.endswith("move") else target_id
                        )
                    new_audits = db.scalars(
                        select(AuditLog).where(
                            AuditLog.actor_id == actor_id,
                            AuditLog.id.not_in(audits),
                            AuditLog.entity_type.in_(("category", "resource")),
                        )
                    ).all()
                    assert [(a.action, str(a.entity_id)) for a in new_audits] == [
                        (
                            assignment[4]
                            if assignment_first
                            else "category.deactivated",
                            winner.json()["id"],
                        )
                    ]
            finally:
                with Session(pg_engine) as db:
                    db.execute(delete(Resource).where(Resource.sku == sku))
                    db.execute(delete(Category).where(Category.slug == child_slug))
                    db.execute(delete(Category).where(Category.id.in_((target_id, source_id))))
                    db.commit()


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

        contender = _make_client(rt_engine)
        contender_headers = _login(contender, f"cat-mgr-{suffix}@example.edu", password)
        _check_assignment_races(rt_engine, pg_engine, c, contender, (h, contender_headers), user_ids[0])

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


def test_inactive_ancestor_chain_blocks_all_four_assignment_paths(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Seed a corrupt inactive-grandparent -> active-parent hierarchy and assert all 4
    assignment routes fail closed with zero partial mutations or audit entries.
    """
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    user_ids, role_ids, created_perm_ids = [], [], []
    cat_ids, res_ids = [], []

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

        role = Role(name=f"w14_anc_{suffix}")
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
            full_name="Ancestor Manager",
            email=f"w14-anc-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(mgr)
        db.flush()
        user_ids.append(mgr.id)
        db.add(UserRole(user_id=mgr.id, role_id=role.id))

        # Corrupt imported hierarchy: inactive grandparent -> active parent.
        gp = Category(name="Inactive GP", slug=f"w14-gp-{suffix}", is_active=False)
        healthy_src = Category(name="Healthy Src", slug=f"w14-src-{suffix}", is_active=True)
        db.add_all([gp, healthy_src])
        db.flush()
        parent = Category(
            name="Active Parent",
            slug=f"w14-par-{suffix}",
            parent_id=gp.id,
            is_active=True,
        )
        db.add(parent)
        db.flush()
        move_res = Resource(
            category_id=healthy_src.id,
            sku=f"W14-MV-{suffix}",
            name="Movable",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="unit",
            is_active=True,
        )
        inact_res = Resource(
            category_id=parent.id,
            sku=f"W14-RE-{suffix}",
            name="Inactive Under Corrupt Parent",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="unit",
            is_active=False,
        )
        db.add_all([move_res, inact_res])
        db.flush()
        cat_ids.extend([gp.id, parent.id, healthy_src.id])
        res_ids.extend([move_res.id, inact_res.id])
        gp_id, parent_id, src_id = gp.id, parent.id, healthy_src.id
        move_res_id, inact_res_id = move_res.id, inact_res.id
        actor_id = mgr.id
        db.commit()

    try:
        c = _make_client(rt_engine)
        h = _login(c, f"w14-anc-{suffix}@example.edu", password)

        with Session(pg_engine) as chk:
            audits_before = set(
                chk.scalars(select(AuditLog.id).where(AuditLog.actor_id == actor_id))
            )

        # 1. Child category creation under active parent with inactive grandparent -> 409
        r_child = c.post(
            "/api/v1/inventory/categories",
            json={"name": "Child", "slug": f"w14-ch-{suffix}", "parent_id": str(parent_id)},
            headers=h,
        )
        assert r_child.status_code == 409
        assert r_child.json()["code"] == "CATEGORY_DEPENDENCY"
        assert str(gp_id) in r_child.json()["detail"]

        # 2. Resource creation under active parent with inactive grandparent -> 409
        r_create = c.post(
            "/api/v1/inventory/resources",
            json={
                "name": "New",
                "sku": f"W14-NEW-{suffix}",
                "category_id": str(parent_id),
                "resource_type": "consumable",
            },
            headers=h,
        )
        assert r_create.status_code == 409
        assert r_create.json()["code"] == "LIFECYCLE_CONFLICT"
        assert str(gp_id) in r_create.json()["detail"]

        # 3. Resource reassignment to active parent with inactive grandparent -> 409
        r_move = c.patch(
            f"/api/v1/inventory/resources/{move_res_id}",
            json={"category_id": str(parent_id)},
            headers=h,
        )
        assert r_move.status_code == 409
        assert r_move.json()["code"] == "LIFECYCLE_CONFLICT"
        assert str(gp_id) in r_move.json()["detail"]

        # 4. Resource reactivation under active parent with inactive grandparent -> 409
        r_react = c.post(
            f"/api/v1/inventory/resources/{inact_res_id}/reactivate",
            json={"reason": "Attempt reactivate under inactive grandparent"},
            headers=h,
        )
        assert r_react.status_code == 409
        assert r_react.json()["code"] == "LIFECYCLE_CONFLICT"
        assert str(gp_id) in r_react.json()["detail"]

        with Session(pg_engine) as chk:
            assert chk.scalar(select(Category).where(Category.slug == f"w14-ch-{suffix}")) is None
            assert chk.scalar(select(Resource).where(Resource.sku == f"W14-NEW-{suffix}")) is None
            assert chk.get(Resource, move_res_id).category_id == src_id
            assert chk.get(Resource, inact_res_id).is_active is False
            assert chk.get(Category, gp_id).is_active is False
            assert chk.get(Category, parent_id).is_active is True
            new_audits = chk.scalars(
                select(AuditLog).where(
                    AuditLog.actor_id == actor_id,
                    AuditLog.id.not_in(audits_before),
                    AuditLog.entity_type.in_(("category", "resource")),
                )
            ).all()
            assert new_audits == []
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            cl.execute(delete(Category).where(Category.id.in_(cat_ids)))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()
