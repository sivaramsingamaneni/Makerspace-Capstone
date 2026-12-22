"""End-to-end PostgreSQL tests for Phase 7.4.2.2 user, role, and permission APIs.

Runs authenticated strictly as ``makerspace_v2_test_runtime`` to verify least-privilege
runtime behavior (including the narrow ``DELETE`` grant on ``public.user_roles``).
"""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import USER_RBAC_PERMISSIONS
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.errors import AuthorizationError, ConflictError
from app.services.users import RoleService, UserService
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


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["csrf_token"])


def test_runtime_role_delete_restricted_to_user_roles_only(rt_engine: Engine) -> None:
    """DELETE is allowed strictly on public.user_roles and denied on users/roles/permissions."""
    with rt_engine.connect() as conn:
        assert conn.execute(
            text("SELECT has_table_privilege(current_user, 'public.user_roles', 'DELETE')")
        ).scalar_one() is True
    for table in ("users", "roles", "permissions", "role_permissions"):
        with pytest.raises(ProgrammingError) as exc_info, rt_engine.connect() as conn:
            conn.execute(text(f"DELETE FROM public.{table} WHERE false"))
            conn.commit()
        assert exc_info.value.orig is not None
        assert exc_info.value.orig.sqlstate == "42501"


def test_users_roles_permissions_end_to_end(rt_engine: Engine, pg_engine: Engine) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    admin_email = f"admin-{suffix}@example.com"
    member_email = f"member-{suffix}@example.com"
    created_email = f"created-{suffix}@example.com"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []

    try:
        with Session(rt_engine) as setup:
            admin = User(
                email=admin_email,
                full_name="Admin User",
                password_hash=hash_password(password),
                student_or_staff_id=f"ADM-{suffix}",
                department="Ops",
                is_active=True,
            )
            member = User(
                email=member_email,
                full_name="Member User",
                password_hash=hash_password(password),
                student_or_staff_id=f"MEM-{suffix}",
                department="Mechanical",
                is_active=True,
            )
            admin_role = Role(name=f"admin_{suffix}", description="Full user/RBAC admin")
            member_role = Role(name=f"member_{suffix}", description="Basic member")
            setup.add_all([admin, member, admin_role, member_role])
            setup.flush()

            for code in USER_RBAC_PERMISSIONS:
                perm = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if perm is None:
                    perm = Permission(code=code, description=f"Permission {code}")
                    setup.add(perm)
                    setup.flush()
                    created_perm_ids.append(perm.id)
                setup.add(RolePermission(role_id=admin_role.id, permission_id=perm.id))

            setup.add(UserRole(user_id=admin.id, role_id=admin_role.id))
            setup.add(UserRole(user_id=member.id, role_id=member_role.id))
            setup.commit()

            admin_id = admin.id
            member_id = member.id
            admin_role_id = admin_role.id
            member_role_id = member_role.id
            user_ids = [admin_id, member_id]
            role_ids = [admin_role_id, member_role_id]

        # 1. Member can read/update self profile only, blocked from admin endpoints
        member_client = _make_client(rt_engine)
        member_csrf = _login(member_client, member_email, password)

        assert member_client.get("/api/v1/users/me").json()["email"] == member_email
        # CSRF required on PATCH /users/me
        assert (
            member_client.patch(
                "/api/v1/users/me",
                json={"full_name": "Nope"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )
        # Forbidden fields rejected by extra="forbid"
        assert (
            member_client.patch(
                "/api/v1/users/me",
                json={"is_active": False},
                headers={"Origin": "http://localhost:5173", "X-CSRF-Token": member_csrf},
            ).status_code
            == 422
        )
        r_upd = member_client.patch(
            "/api/v1/users/me",
            json={"full_name": "Member Renamed", "department": "Electronics"},
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": member_csrf},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["full_name"] == "Member Renamed"
        assert r_upd.json()["department"] == "Electronics"

        # Permission denials for member
        assert member_client.get("/api/v1/users").status_code == 403
        assert member_client.get("/api/v1/roles").status_code == 403
        assert member_client.get("/api/v1/permissions").status_code == 403
        assert (
            member_client.post(
                "/api/v1/users",
                json={
                    "email": created_email,
                    "full_name": "Blocked User",
                    "password": password,
                },
                headers={"Origin": "http://localhost:5173", "X-CSRF-Token": member_csrf},
            ).status_code
            == 403
        )

        # Open a second active session for member to prove ALL sessions revoke on deactivation
        member_client_2 = _make_client(rt_engine)
        _login(member_client_2, member_email, password)

        # 2. Admin operations
        admin_client = _make_client(rt_engine)
        admin_csrf = _login(admin_client, admin_email, password)
        admin_headers = {"Origin": "http://localhost:5173", "X-CSRF-Token": admin_csrf}

        # Create user (normalizes email to lower)
        r_create = admin_client.post(
            "/api/v1/users",
            json={
                "email": f"  {created_email.upper()}  ",
                "full_name": "Created User",
                "password": password,
                "student_or_staff_id": f"NEW-{suffix}",
                "department": "CAD Lab",
            },
            headers=admin_headers,
        )
        assert r_create.status_code == 201, r_create.text
        created_id = r_create.json()["id"]
        user_ids.append(created_id)
        assert r_create.json()["email"] == created_email
        assert "password" not in r_create.text.lower()
        assert "password_hash" not in r_create.text.lower()

        # Duplicate email (case-insensitive) -> 409
        assert (
            admin_client.post(
                "/api/v1/users",
                json={"email": created_email, "full_name": "Dup", "password": password},
                headers=admin_headers,
            ).status_code
            == 409
        )
        # Duplicate student_or_staff_id -> 409
        assert (
            admin_client.post(
                "/api/v1/users",
                json={
                    "email": f"other-{suffix}@example.com",
                    "full_name": "Dup ID",
                    "password": password,
                    "student_or_staff_id": f"NEW-{suffix}",
                },
                headers=admin_headers,
            ).status_code
            == 409
        )

        # Listing, filtering, and pagination
        r_list = admin_client.get(f"/api/v1/users?q={suffix}&limit=2&offset=0")
        assert r_list.status_code == 200
        body = r_list.json()
        assert body["total"] == 3
        assert len(body["items"]) == 2
        assert body["limit"] == 2
        assert body["offset"] == 0

        r_page2 = admin_client.get(f"/api/v1/users?q={suffix}&limit=2&offset=2")
        assert r_page2.status_code == 200
        assert len(r_page2.json()["items"]) == 1

        r_role_filter = admin_client.get(f"/api/v1/users?role=admin_{suffix}")
        assert r_role_filter.status_code == 200
        assert r_role_filter.json()["total"] == 1

        r_get = admin_client.get(f"/api/v1/users/{member_id}")
        assert r_get.status_code == 200
        assert r_get.json()["roles"] == [f"member_{suffix}"]

        # Roles and permissions listing
        r_roles = admin_client.get("/api/v1/roles")
        assert r_roles.status_code == 200
        found_admin_role = next(r for r in r_roles.json() if r["id"] == str(admin_role_id))
        assert set(USER_RBAC_PERMISSIONS).issubset(set(found_admin_role["permissions"]))

        r_perms = admin_client.get("/api/v1/permissions")
        assert r_perms.status_code == 200
        perm_codes = {p["code"] for p in r_perms.json()}
        assert set(USER_RBAC_PERMISSIONS).issubset(perm_codes)

        # Self-protection: cannot deactivate self or remove own admin role
        assert (
            admin_client.patch(
                f"/api/v1/users/{admin_id}/status",
                json={"is_active": False},
                headers=admin_headers,
            ).status_code
            == 409
        )
        assert (
            admin_client.delete(
                f"/api/v1/users/{admin_id}/roles/{admin_role_id}",
                headers=admin_headers,
            ).status_code
            == 409
        )

        # Role assignment and removal (real DELETE as makerspace_v2_test_runtime)
        r_assign = admin_client.post(
            f"/api/v1/users/{created_id}/roles",
            json={"role_id": str(member_role_id)},
            headers=admin_headers,
        )
        assert r_assign.status_code == 201, r_assign.text
        assert r_assign.json()["assigned_by"] == str(admin_id)
        # Duplicate assignment -> 409
        assert (
            admin_client.post(
                f"/api/v1/users/{created_id}/roles",
                json={"role_id": str(member_role_id)},
                headers=admin_headers,
            ).status_code
            == 409
        )
        r_remove = admin_client.delete(
            f"/api/v1/users/{created_id}/roles/{member_role_id}",
            headers=admin_headers,
        )
        assert r_remove.status_code == 200, r_remove.text
        assert (
            admin_client.delete(
                f"/api/v1/users/{created_id}/roles/{member_role_id}",
                headers=admin_headers,
            ).status_code
            == 404
        )

        # Deactivation revokes ALL active sessions for target user atomically
        r_deact = admin_client.patch(
            f"/api/v1/users/{member_id}/status",
            json={"is_active": False, "reason": "Graduated"},
            headers=admin_headers,
        )
        assert r_deact.status_code == 200, r_deact.text
        assert r_deact.json()["user"]["is_active"] is False
        assert r_deact.json()["sessions_revoked"] == 2
        assert member_client.get("/api/v1/users/me").status_code == 401
        assert member_client_2.get("/api/v1/users/me").status_code == 401

        # Assigning role to inactive user is rejected (409)
        assert (
            admin_client.post(
                f"/api/v1/users/{member_id}/roles",
                json={"role_id": str(admin_role_id)},
                headers=admin_headers,
            ).status_code
            == 409
        )

        # Reactivation allows fresh login
        r_react = admin_client.patch(
            f"/api/v1/users/{member_id}/status",
            json={"is_active": True, "reason": "Re-enrolled"},
            headers=admin_headers,
        )
        assert r_react.status_code == 200
        assert r_react.json()["user"]["is_active"] is True
        _login(member_client, member_email, password)

        # Audit logs exist for key admin mutations and contain no password/hash fields
        with Session(rt_engine) as verify_rt:
            actions = set(
                verify_rt.execute(
                    select(AuditLog.action).where(AuditLog.actor_id.in_(user_ids))
                )
                .scalars()
                .all()
            )
            assert {
                "user.profile_updated",
                "user.created",
                "user.role_assigned",
                "user.role_removed",
                "user.deactivated",
                "user.activated",
                "auth.sessions_revoked",
            }.issubset(actions)
            rows = (
                verify_rt.execute(select(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                .scalars()
                .all()
            )
            for row in rows:
                blob = f"{row.before_data} {row.after_data}".lower()
                assert "password" not in blob
                assert "token_hash" not in blob
    finally:
        with Session(pg_engine) as cleanup:
            if user_ids:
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


def test_security_remediation_h1_m1_m2_m3_l2_l4(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 7.4.2.4 regression & concurrency tests against makerspace_v2_test_runtime."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    admin_email = f"remed-admin-{suffix}@example.com"
    limited_email = f"remed-limited-{suffix}@example.com"
    literal_email = f"100%_lit_{suffix}@example.com"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []

    try:
        with Session(rt_engine) as setup:
            admin = User(
                email=admin_email,
                full_name="Remediation Admin",
                password_hash=hash_password(password),
                is_active=True,
            )
            limited = User(
                email=limited_email,
                full_name="Limited Assigner",
                password_hash=hash_password(password),
                is_active=True,
            )
            literal_user = User(
                email=literal_email,
                full_name="Wildcard User",
                password_hash=hash_password(password),
                is_active=True,
            )
            role_a = Role(name=f"admin_a_{suffix}")
            role_b = Role(name=f"admin_b_{suffix}")
            role_assign_only = Role(name=f"assign_only_{suffix}")
            setup.add_all([admin, limited, literal_user, role_a, role_b, role_assign_only])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in USER_RBAC_PERMISSIONS:
                perm = setup.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if perm is None:
                    perm = Permission(code=code)
                    setup.add(perm)
                    setup.flush()
                    created_perm_ids.append(perm.id)
                perm_map[code] = perm

            # Two distinct roles that both carry admin permissions (for H1 concurrency test)
            for code in ("roles.assign", "users.manage_status"):
                setup.add(RolePermission(role_id=role_a.id, permission_id=perm_map[code].id))
                setup.add(RolePermission(role_id=role_b.id, permission_id=perm_map[code].id))
            setup.add(
                RolePermission(
                    role_id=role_assign_only.id,
                    permission_id=perm_map["roles.assign"].id,
                )
            )
            setup.add(UserRole(user_id=admin.id, role_id=role_a.id))
            setup.add(UserRole(user_id=admin.id, role_id=role_b.id))
            setup.add(UserRole(user_id=limited.id, role_id=role_assign_only.id))
            setup.commit()

            admin_id = admin.id
            limited_id = limited.id
            literal_id = literal_user.id
            role_a_id = role_a.id
            role_b_id = role_b.id
            user_ids = [admin_id, limited_id, literal_id]
            role_ids = [role_a_id, role_b_id, role_assign_only.id]

        # H1: Concurrent removal of both admin roles by self -> EXACTLY ONE succeeds, one fails 409
        def _try_remove(rid):
            with Session(rt_engine) as sess:
                try:
                    RoleService.remove_role(
                        sess,
                        actor_id=admin_id,
                        target_user_id=admin_id,
                        role_id=rid,
                    )
                    sess.commit()
                    return "removed"
                except ConflictError:
                    sess.rollback()
                    return "blocked"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_try_remove, role_a_id)
            f2 = pool.submit(_try_remove, role_b_id)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["blocked", "removed"]

        # Verify audit log used canonical entity_type='role' (L4)
        with Session(rt_engine) as check:
            role_audit = check.execute(
                select(AuditLog).where(
                    AuditLog.actor_id == admin_id,
                    AuditLog.action == "user.role_removed",
                )
            ).scalar_one()
            assert role_audit.entity_type == "role"
            assert role_audit.entity_id in (role_a_id, role_b_id)

        # M2: Limited assigner (roles.assign only) CANNOT assign role_a (also has users.manage_status)
        with Session(rt_engine) as sess:
            with pytest.raises(AuthorizationError):
                RoleService.assign_role(
                    sess,
                    actor_id=limited_id,
                    target_user_id=literal_id,
                    role_id=role_a_id,
                )
            sess.rollback()

        # M3: Unescaped LIKE wildcards do NOT match unrelated users
        with Session(rt_engine) as sess:
            rows_pct, total_pct = UserService.list_users(sess, search="100%_")
            assert total_pct == 1
            assert rows_pct[0][0].id == literal_id
            _rows_all_pct, total_only_pct = UserService.list_users(sess, search="%")
            assert total_only_pct == 1

        # L2: Repeated deactivation still sweeps stale active sessions
        now = datetime.now(UTC)
        with Session(rt_engine) as sess:
            _, _ = UserService.set_user_status(
                sess,
                actor_id=admin_id,
                target_user_id=literal_id,
                is_active=False,
            )
            # Simulate an out-of-band stale active session inserted after deactivation
            stale = UserSession(
                user_id=literal_id,
                token_hash="a" * 64,
                csrf_token_hash="b" * 64,
                created_at=now,
                last_activity_at=now,
                idle_expires_at=now + timedelta(minutes=30),
                absolute_expires_at=now + timedelta(hours=2),
            )
            sess.add(stale)
            sess.commit()

        with Session(rt_engine) as sess:
            _u, swept = UserService.set_user_status(
                sess,
                actor_id=admin_id,
                target_user_id=literal_id,
                is_active=False,
            )
            sess.commit()
            assert swept == 1
    finally:
        with Session(pg_engine) as cleanup:
            if user_ids:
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
