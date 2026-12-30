"""PostgreSQL integration tests for Phase 7.6 controlled initial admin provisioning.

Uses strictly ``makerspace_v2_test`` / ``makerspace_v2_test_runtime``. Never touches main V2.
"""

from collections.abc import Generator

import pytest
from app.core.config import get_settings
from app.core.database import validate_v2_test_database_target
from app.core.permissions import (
    PERM_BOOKINGS_CREATE,
    PERM_INVENTORY_MANAGE,
    PERM_INVENTORY_READ,
)
from app.core.security import verify_password
from app.models import AuditLog, Permission, Role, RolePermission, User, UserRole
from app.services.bootstrap import (
    ALL_CANONICAL_PERMISSIONS,
    provision_initial_admin,
    sync_admin_permissions,
)
from app.services.errors import ConflictError, NotFoundError, ValidationError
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


def test_sync_admin_permissions_upgrades_25_to_26_is_idempotent_and_safe(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    suffix = make_unique_suffix()
    admin_role_name = f"admin_sync_{suffix}"
    student_role_name = f"student_sync_{suffix}"
    missing_role_name = f"missing_role_{suffix}"
    role_ids: list = []
    created_perm_ids: list = []

    try:
        # 1. Missing admin role fails closed without creating permissions or roles
        with Session(rt_engine) as session:
            before_perm_count = len(session.execute(select(Permission.id)).scalars().all())
            with pytest.raises(NotFoundError, match="does not exist"):
                sync_admin_permissions(session, role_name=missing_role_name)
            session.rollback()
            after_perm_count = len(session.execute(select(Permission.id)).scalars().all())
            assert after_perm_count == before_perm_count
            assert (
                session.execute(
                    select(Role.id).where(Role.name == missing_role_name)
                ).scalar_one_or_none()
                is None
            )

        # 2. Seed pre-inventory-manage state: 25 permissions linked to admin, 1 perm to student
        pre_manage_codes = [
            c
            for c in ALL_CANONICAL_PERMISSIONS
            if c not in (PERM_INVENTORY_MANAGE, "inventory.browse")
        ]
        assert len(pre_manage_codes) == 25

        with Session(pg_engine) as seed:
            existing_codes = set(seed.execute(select(Permission.code)).scalars().all())
            perm_map: dict[str, Permission] = {}
            for code in pre_manage_codes:
                p = seed.execute(
                    select(Permission).where(Permission.code == code)
                ).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code, description=f"Canonical permission {code}")
                    seed.add(p)
                    seed.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            admin_role = Role(name=admin_role_name, description="Existing 25-perm admin")
            student_role = Role(name=student_role_name, description="Student role")
            seed.add_all([admin_role, student_role])
            seed.flush()
            role_ids.extend([admin_role.id, student_role.id])

            for code in pre_manage_codes:
                seed.add(RolePermission(role_id=admin_role.id, permission_id=perm_map[code].id))
            seed.add(
                RolePermission(
                    role_id=student_role.id,
                    permission_id=perm_map[PERM_BOOKINGS_CREATE].id,
                )
            )
            seed.commit()

        # 3. Run sync -> creates inventory.manage & links it to admin only (keeps inventory.read)
        with Session(rt_engine) as session:
            r1 = sync_admin_permissions(session, role_name=admin_role_name)
            session.commit()

            assert r1.role_name == admin_role_name
            assert r1.total_canonical_permissions == 27
            assert set(r1.created_permission_codes) == {
                PERM_INVENTORY_MANAGE,
                "inventory.browse",
            }
            assert set(r1.added_role_permission_codes) == {
                PERM_INVENTORY_MANAGE,
                "inventory.browse",
            }

            admin_codes = set(
                session.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role_ids[0])
                )
                .scalars()
                .all()
            )
            assert admin_codes == set(ALL_CANONICAL_PERMISSIONS)
            assert PERM_INVENTORY_READ in admin_codes
            assert PERM_INVENTORY_MANAGE in admin_codes

            student_codes = set(
                session.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role_ids[1])
                )
                .scalars()
                .all()
            )
            assert student_codes == {PERM_BOOKINGS_CREATE}

            # 4. Second run is strictly idempotent (zero created, zero linked)
            r2 = sync_admin_permissions(session, role_name=admin_role_name)
            session.commit()
            assert r2.created_permission_codes == ()
            assert r2.added_role_permission_codes == ()
            assert r2.total_canonical_permissions == 27

            # Track any permissions created by sync for clean teardown
            all_perms = session.execute(select(Permission)).scalars().all()
            created_perm_ids = [p.id for p in all_perms if p.code not in existing_codes]
    finally:
        with Session(pg_engine) as cleanup:
            if role_ids:
                cleanup.execute(
                    delete(RolePermission).where(RolePermission.role_id.in_(role_ids))
                )
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cleanup.commit()
