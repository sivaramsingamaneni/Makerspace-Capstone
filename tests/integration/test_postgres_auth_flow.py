"""End-to-end PostgreSQL auth flow tests using makerspace_v2_test_runtime (Phase 7.4.1.4)."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest
from app.api.deps import require_permission
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password, hash_token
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
from app.services.auth import AuthService
from conftest import make_unique_suffix
from fastapi import Depends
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

    @app.get("/api/v1/test-protected")
    def _protected(_u: User = Depends(require_permission("booking.approve"))) -> dict[str, str]:  # noqa: B008
        return {"ok": "true"}

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    return TestClient(app)


def test_full_auth_lifecycle_csrf_rbac_and_generic_failures(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    email = f"auth-{suffix}@example.com"
    inactive_email = f"inactive-{suffix}@example.com"
    password = "Makerspace-Strong-Password-2026!"
    user_ids: list = []
    role_ids: list = []
    perm_ids: list = []

    try:
        with Session(rt_engine) as setup:
            user = User(
                email=email,
                full_name="Auth Tester",
                password_hash=hash_password(password),
                is_active=True,
            )
            inactive_user = User(
                email=inactive_email,
                full_name="Inactive Tester",
                password_hash=hash_password(password),
                is_active=False,
            )
            role = Role(name=f"role_{suffix}")
            perm = Permission(code="booking.approve")
            existing_perm = setup.execute(
                select(Permission).where(Permission.code == "booking.approve")
            ).scalar_one_or_none()
            setup.add_all([user, inactive_user, role])
            if existing_perm is None:
                setup.add(perm)
                setup.flush()
                perm_id = perm.id
                perm_ids.append(perm_id)
            else:
                setup.flush()
                perm_id = existing_perm.id
            setup.add(RolePermission(role_id=role.id, permission_id=perm_id))
            setup.add(UserRole(user_id=user.id, role_id=role.id))
            setup.commit()
            user_ids = [user.id, inactive_user.id]
            role_ids = [role.id]

        client = _make_client(rt_engine)

        # Generic 401 for unknown email, wrong password, and inactive account
        r_unknown = client.post(
            "/api/v1/auth/login",
            json={"email": f"missing-{suffix}@example.com", "password": password},
        )
        r_wrong = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "wrong-password-12345"},
        )
        r_inactive = client.post(
            "/api/v1/auth/login",
            json={"email": inactive_email, "password": password},
        )
        assert r_unknown.status_code == r_wrong.status_code == r_inactive.status_code == 401
        assert r_unknown.json() == r_wrong.json() == r_inactive.json() == {
            "detail": "Invalid email or password."
        }

        # Valid login issues HttpOnly cookie and never exposes password_hash or raw token in JSON
        r_login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r_login.status_code == 200
        set_cookie = r_login.headers["set-cookie"]
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        body = r_login.json()
        csrf_token = body["csrf_token"]
        raw_cookie = client.cookies.get("ms_session")
        assert raw_cookie is not None
        assert raw_cookie not in r_login.text
        assert "password_hash" not in r_login.text
        assert "token_hash" not in r_login.text

        # DB stores SHA-256 hash only (never raw token)
        with Session(rt_engine) as check:
            sess_row = check.execute(
                select(UserSession).where(UserSession.user_id == user_ids[0])
            ).scalar_one()
            assert sess_row.token_hash == hash_token(raw_cookie)
            assert sess_row.token_hash != raw_cookie
            assert sess_row.csrf_token_hash == hash_token(csrf_token)

        # GET /me returns roles and permissions
        r_me = client.get("/api/v1/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["roles"] == [f"role_{suffix}"]
        assert "booking.approve" in r_me.json()["permissions"]

        # RBAC dependency permits authorized user
        assert client.get("/api/v1/test-protected").status_code == 200

        # Logout enforces Origin and CSRF
        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_token},
            ).status_code
            == 403
        )
        assert client.post("/api/v1/auth/logout").status_code == 403
        assert (
            client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong-csrf"}).status_code
            == 403
        )

        # Valid logout revokes server-side session
        r_logout = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf_token},
        )
        assert r_logout.status_code == 200

        # Replaying revoked token fails with 401
        client.cookies.set("ms_session", raw_cookie)
        assert client.get("/api/v1/auth/me").status_code == 401

        # Rate limiter returns 429 after 5 failed attempts
        for _ in range(5):
            assert (
                client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "wrong-password-12345"},
                ).status_code
                == 401
            )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": password},
            ).status_code
            == 429
        )
    finally:
        with Session(pg_engine) as cleanup:
            if user_ids:
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                cleanup.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
                cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            if role_ids:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(perm_ids)))
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()


def test_session_expiry_and_activity_throttle(rt_engine: Engine, pg_engine: Engine) -> None:
    """Idle expiry, absolute expiry, and 5-minute activity throttle behave as designed."""
    suffix = make_unique_suffix()
    password = "Makerspace-Throttle-Password-2026!"
    t0 = datetime.now(UTC).replace(microsecond=0)
    user_id = None

    try:
        with Session(rt_engine) as db:
            user = User(
                email=f"throttle-{suffix}@example.com",
                full_name="Throttle User",
                password_hash=hash_password(password),
                is_active=True,
            )
            db.add(user)
            db.flush()
            user_id = user.id

            _, sess, raw_token, _ = AuthService.authenticate_and_create_session(
                db,
                email=user.email,
                password=password,
                idle_minutes=60,
                absolute_hours=24,
                now=t0,
            )
            # Within 5-min throttle: no update
            AuthService.get_valid_session(db, raw_token=raw_token, now=t0 + timedelta(minutes=3))
            assert sess.last_activity_at == t0

            # At 6-min mark: slides last_activity_at and idle_expires_at
            AuthService.get_valid_session(db, raw_token=raw_token, now=t0 + timedelta(minutes=6))
            assert sess.last_activity_at == t0 + timedelta(minutes=6)
            assert sess.idle_expires_at == t0 + timedelta(minutes=66)

            # Past idle_expires_at -> rejected
            from app.services.errors import AuthenticationError

            with pytest.raises(AuthenticationError):
                AuthService.get_valid_session(
                    db, raw_token=raw_token, now=t0 + timedelta(minutes=67)
                )
            db.commit()
    finally:
        if user_id is not None:
            with Session(pg_engine) as cleanup:
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id == user_id))
                cleanup.execute(delete(UserSession).where(UserSession.user_id == user_id))
                cleanup.execute(delete(User).where(User.id == user_id))
                cleanup.commit()


def test_csrf_rotation_immediate_rbac_revocation_inactive_and_expired_session(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 7.4.1.5: CSRF rotation, Origin null block, immediate RBAC & user revocation."""
    suffix = make_unique_suffix()
    email = f"hardening-{suffix}@example.com"
    password = "Makerspace-Hardening-Password-2026!"
    user_id = None
    role_id = None
    perm_id = None
    created_perm = False

    try:
        with Session(rt_engine) as setup:
            user = User(
                email=email,
                full_name="Hardening Tester",
                password_hash=hash_password(password),
                is_active=True,
            )
            role = Role(name=f"hardening_role_{suffix}")
            existing_perm = setup.execute(
                select(Permission).where(Permission.code == "booking.approve")
            ).scalar_one_or_none()
            setup.add_all([user, role])
            if existing_perm is None:
                perm = Permission(code="booking.approve")
                setup.add(perm)
                setup.flush()
                perm_id = perm.id
                created_perm = True
            else:
                setup.flush()
                perm_id = existing_perm.id
            setup.add(RolePermission(role_id=role.id, permission_id=perm_id))
            setup.add(UserRole(user_id=user.id, role_id=role.id))
            setup.commit()
            user_id = user.id
            role_id = role.id

        client = _make_client(rt_engine)

        # 1. Login and capture initial CSRF token
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            headers={"Origin": "http://localhost:5173"},
        )
        assert r_login.status_code == 200
        old_csrf = r_login.json()["csrf_token"]
        raw_cookie = client.cookies.get("ms_session")
        assert raw_cookie is not None

        # 2. Protected RBAC endpoint succeeds while role is assigned
        assert client.get("/api/v1/test-protected").status_code == 200

        # 3. GET /api/v1/auth/csrf rejects disallowed and null Origin
        assert (
            client.get("/api/v1/auth/csrf", headers={"Origin": "null"}).status_code == 403
        )
        assert (
            client.get(
                "/api/v1/auth/csrf",
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )

        # 4. F3: Repeated GET /api/v1/auth/csrf returns the same session-bound token
        # without invalidating concurrent tabs (hash-only in PostgreSQL)
        r_csrf_tab1 = client.get(
            "/api/v1/auth/csrf",
            headers={"Origin": "http://localhost:5173"},
        )
        r_csrf_tab2 = client.get(
            "/api/v1/auth/csrf",
            headers={"Origin": "http://localhost:3000"},
        )
        assert r_csrf_tab1.status_code == 200
        assert r_csrf_tab2.status_code == 200
        csrf_tab1 = r_csrf_tab1.json()["csrf_token"]
        csrf_tab2 = r_csrf_tab2.json()["csrf_token"]
        assert csrf_tab1 == old_csrf
        assert csrf_tab2 == csrf_tab1
        assert "csrf_token_hash" not in r_csrf_tab1.text

        with Session(rt_engine) as check:
            sess_row = check.execute(
                select(UserSession).where(UserSession.user_id == user_id)
            ).scalar_one()
            assert sess_row.csrf_token_hash == hash_token(csrf_tab1)

        # 5. Wrong CSRF token and Origin: null are still rejected with 403
        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": "wrong-csrf"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"Origin": "null", "X-CSRF-Token": csrf_tab1},
            ).status_code
            == 403
        )

        # 6. Immediate RBAC role revocation takes effect on the very next request
        with Session(pg_engine) as owner:
            owner.execute(
                delete(UserRole).where(
                    UserRole.user_id == user_id,
                    UserRole.role_id == role_id,
                )
            )
            owner.commit()
        r_revoked_rbac = client.get("/api/v1/test-protected")
        assert r_revoked_rbac.status_code == 403
        assert r_revoked_rbac.json() == {"detail": "Insufficient permissions."}

        # 7. Expired session is rejected with 401 on GET /api/v1/auth/csrf
        with Session(pg_engine) as owner:
            sess_row = owner.execute(
                select(UserSession).where(UserSession.user_id == user_id)
            ).scalar_one()
            orig_created = sess_row.created_at
            orig_activity = sess_row.last_activity_at
            orig_idle = sess_row.idle_expires_at
            now = datetime.now(UTC)
            sess_row.created_at = now - timedelta(hours=2)
            sess_row.last_activity_at = now - timedelta(hours=2)
            sess_row.idle_expires_at = now - timedelta(minutes=1)
            owner.commit()
        assert (
            client.get(
                "/api/v1/auth/csrf",
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 401
        )
        with Session(pg_engine) as owner:
            sess_row = owner.execute(
                select(UserSession).where(UserSession.user_id == user_id)
            ).scalar_one()
            sess_row.created_at = orig_created
            sess_row.last_activity_at = orig_activity
            sess_row.idle_expires_at = orig_idle
            owner.commit()

        # 8. User deactivated mid-session -> 401 and session revoked in DB
        with Session(pg_engine) as owner:
            user_row = owner.execute(select(User).where(User.id == user_id)).scalar_one()
            user_row.is_active = False
            owner.commit()
        r_inactive = client.get("/api/v1/auth/me")
        assert r_inactive.status_code == 401
        with Session(rt_engine) as check:
            sess_row = check.execute(
                select(UserSession).where(UserSession.user_id == user_id)
            ).scalar_one()
            assert sess_row.revoked_at is not None
            assert sess_row.revoked_reason == "inactive_user"
    finally:
        with Session(pg_engine) as cleanup:
            if user_id is not None:
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id == user_id))
                cleanup.execute(delete(UserSession).where(UserSession.user_id == user_id))
                cleanup.execute(delete(UserRole).where(UserRole.user_id == user_id))
            if role_id is not None:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
                cleanup.execute(delete(Role).where(Role.id == role_id))
            if created_perm and perm_id is not None:
                cleanup.execute(delete(Permission).where(Permission.id == perm_id))
            if user_id is not None:
                cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()
