"""PostgreSQL integration tests for Phase 7.6 controlled initial admin provisioning.

Uses strictly ``makerspace_v2_test`` / ``makerspace_v2_test_runtime``. Never touches main V2.
"""

from collections.abc import Generator

import pytest
from app.core.config import get_settings
from app.core.database import validate_v2_test_database_target
from app.core.security import verify_password
from app.models import AuditLog, Permission, Role, RolePermission, User, UserRole
from app.services.bootstrap import ALL_CANONICAL_PERMISSIONS, provision_initial_admin
from app.services.errors import ConflictError, ValidationError
from conftest import make_unique_suffix
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.orm import Session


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


def test_provision_initial_admin_seeds_all_permissions_and_blocks_repeat(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    admin_email = f"bootstrap-{suffix}@example.edu"
    password = "Makerspace-Operator-Password-2026!"
    admin_id = None
    role_id = None
    created_perm_ids: list = []

    try:
        with Session(rt_engine) as session:
            existing_codes = set(
                session.execute(select(Permission.code)).scalars().all()
            )
            # Weak password rejected cleanly without creating user
            with pytest.raises(ValidationError):
                provision_initial_admin(
                    session,
                    email=admin_email,
                    full_name="Initial Admin",
                    password="short",
                )
            session.rollback()

            admin = provision_initial_admin(
                session,
                email=f"  {admin_email.upper()}  ",
                full_name="Initial Admin",
                password=password,
                department="Operations",
            )
            session.commit()
            admin_id = admin.id

            assert admin.email == admin_email
            assert admin.password_hash != password
            assert verify_password(password, admin.password_hash) is True

            role = session.execute(select(Role).where(Role.name == "admin")).scalar_one()
            role_id = role.id

            all_perms = session.execute(select(Permission)).scalars().all()
            created_perm_ids = [p.id for p in all_perms if p.code not in existing_codes]

            linked_codes = set(
                session.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role.id)
                )
                .scalars()
                .all()
            )
            assert set(ALL_CANONICAL_PERMISSIONS).issubset(linked_codes)

            audit = session.execute(
                select(AuditLog).where(
                    AuditLog.actor_id == admin_id,
                    AuditLog.action == "bootstrap.initial_admin_provisioned",
                )
            ).scalar_one()
            blob = f"{audit.before_data} {audit.after_data}".lower()
            assert "password" not in blob

            # Second attempt MUST fail safely with ConflictError
            with pytest.raises(ConflictError, match="already exists"):
                provision_initial_admin(
                    session,
                    email=f"second-{suffix}@example.edu",
                    full_name="Second Admin",
                    password=password,
                )
            session.rollback()
    finally:
        with Session(pg_engine) as cleanup:
            if admin_id is not None:
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id == admin_id))
                cleanup.execute(delete(UserRole).where(UserRole.user_id == admin_id))
            if role_id is not None:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
                cleanup.execute(delete(Role).where(Role.id == role_id))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            if admin_id is not None:
                cleanup.execute(delete(User).where(User.id == admin_id))
            cleanup.commit()
