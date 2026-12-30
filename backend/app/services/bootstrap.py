"""Controlled one-time initial administrator provisioning service (Phase 7.6).

Never runs automatically at application startup, never uses hardcoded or default
credentials, and fails safely with ``ConflictError`` if an administrator already exists.
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import (
    ADMIN_ACCESS_PERMISSIONS,
    DOCUMENT_PERMISSIONS,
    OPERATIONS_PERMISSIONS,
    PROJECT_PERMISSIONS,
    REPORTING_PERMISSIONS,
    USER_RBAC_PERMISSIONS,
    WORKFLOW_PERMISSIONS,
)
from app.core.security import hash_password
from app.models.identity import Permission, Role, RolePermission, User, UserRole
from app.services.audit import record_audit_log
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.users import _normalize_email, _normalize_optional_text, _normalize_required_text

ALL_CANONICAL_PERMISSIONS: tuple[str, ...] = tuple(
    sorted(
        set(USER_RBAC_PERMISSIONS)
        | set(PROJECT_PERMISSIONS)
        | set(WORKFLOW_PERMISSIONS)
        | set(OPERATIONS_PERMISSIONS)
        | set(REPORTING_PERMISSIONS)
        | set(DOCUMENT_PERMISSIONS)
    )
)


@dataclass(frozen=True)
class PermissionSyncResult:
    """Summary returned by ``sync_admin_permissions()``."""

    role_name: str
    created_permission_codes: tuple[str, ...]
    added_role_permission_codes: tuple[str, ...]
    total_canonical_permissions: int


def _ensure_canonical_permissions(
    session: Session,
) -> tuple[dict[str, Permission], tuple[str, ...]]:
    """Ensure all canonical permissions exist and return ``(perm_map, created_codes)``."""
    existing_perms = {
        p.code: p
        for p in session.execute(
            select(Permission).where(Permission.code.in_(ALL_CANONICAL_PERMISSIONS))
        )
        .scalars()
        .all()
    }
    created: list[str] = []
    for code in ALL_CANONICAL_PERMISSIONS:
        if code not in existing_perms:
            perm = Permission(code=code, description=f"Canonical permission {code}")
            session.add(perm)
            session.flush()
            existing_perms[code] = perm
            created.append(code)
    return existing_perms, tuple(created)


def sync_admin_permissions(
    session: Session,
    *,
    role_name: str = "admin",
) -> PermissionSyncResult:
    """Idempotently add missing canonical permissions to an existing admin role.

    Fails closed with ``NotFoundError`` if the target role does not exist.
    Never creates users or roles, never touches student or other roles, and
    never commits independently.
    """
    clean_role = role_name.strip()
    if not clean_role or len(clean_role) > 50:
        raise ValidationError("role_name must be between 1 and 50 characters.")

    admin_role = session.execute(
        select(Role).where(Role.name == clean_role)
    ).scalar_one_or_none()
    if admin_role is None:
        raise NotFoundError(
            f"Role '{clean_role}' does not exist. Permission synchronization aborted."
        )

    existing_perms, created_codes = _ensure_canonical_permissions(session)

    linked_perm_ids = set(
        session.execute(
            select(RolePermission.permission_id).where(
                RolePermission.role_id == admin_role.id
            )
        )
        .scalars()
        .all()
    )
    added_links: list[str] = []
    for code in ALL_CANONICAL_PERMISSIONS:
        perm = existing_perms[code]
        if perm.id not in linked_perm_ids:
            session.add(RolePermission(role_id=admin_role.id, permission_id=perm.id))
            added_links.append(code)

    if added_links:
        session.flush()

    return PermissionSyncResult(
        role_name=admin_role.name,
        created_permission_codes=created_codes,
        added_role_permission_codes=tuple(added_links),
        total_canonical_permissions=len(ALL_CANONICAL_PERMISSIONS),
    )


def has_existing_admin(session: Session) -> bool:
    """Return True if any active user already holds all ``ADMIN_ACCESS_PERMISSIONS``."""
    required = list(ADMIN_ACCESS_PERMISSIONS)
    subq = (
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(
            User.is_active.is_(True),
            Permission.code.in_(required),
        )
        .group_by(User.id)
        .having(func.count(func.distinct(Permission.code)) == len(required))
    )
    return session.execute(subq).first() is not None


def provision_initial_admin(
    session: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    student_or_staff_id: str | None = None,
    department: str | None = None,
    role_name: str = "admin",
) -> User:
    """Seed canonical permissions, create ``admin`` role, and provision the first admin user.

    Never commits independently and never logs or echoes passwords/hashes.
    Raises ``ConflictError`` if an active administrator already exists or if the
    email / external ID is already taken.
    """
    if has_existing_admin(session):
        raise ConflictError(
            "An active administrator account already exists. "
            "Initial admin provisioning is disabled."
        )

    normalized_email = _normalize_email(email)
    clean_name = _normalize_required_text(full_name, "full_name", 150)
    clean_ext_id = _normalize_optional_text(student_or_staff_id, "student_or_staff_id", 64)
    clean_dept = _normalize_optional_text(department, "department", 100)
    clean_role = role_name.strip()
    if not clean_role or len(clean_role) > 50:
        raise ValidationError("role_name must be between 1 and 50 characters.")

    if (
        session.execute(
            select(User.id).where(func.lower(User.email) == normalized_email)
        ).scalar_one_or_none()
        is not None
    ):
        raise ConflictError("A user with this email address already exists.")

    if (
        clean_ext_id is not None
        and session.execute(
            select(User.id).where(User.student_or_staff_id == clean_ext_id)
        ).scalar_one_or_none()
        is not None
    ):
        raise ConflictError("A user with this student or staff ID already exists.")

    pw_hash = hash_password(password)

    # Ensure all canonical permissions exist
    existing_perms, _created = _ensure_canonical_permissions(session)

    # Ensure admin role exists and holds all canonical permissions
    admin_role = session.execute(
        select(Role).where(Role.name == clean_role)
    ).scalar_one_or_none()
    if admin_role is None:
        admin_role = Role(
            name=clean_role,
            description="Initial system administrator role with all canonical permissions.",
        )
        session.add(admin_role)
        session.flush()

    linked_perm_ids = set(
        session.execute(
            select(RolePermission.permission_id).where(
                RolePermission.role_id == admin_role.id
            )
        )
        .scalars()
        .all()
    )
    for code in ALL_CANONICAL_PERMISSIONS:
        perm = existing_perms[code]
        if perm.id not in linked_perm_ids:
            session.add(RolePermission(role_id=admin_role.id, permission_id=perm.id))

    admin_user = User(
        email=normalized_email,
        full_name=clean_name,
        password_hash=pw_hash,
        student_or_staff_id=clean_ext_id,
        department=clean_dept,
        is_active=True,
    )
    session.add(admin_user)
    session.flush()

    session.add(
        UserRole(
            user_id=admin_user.id,
            role_id=admin_role.id,
            assigned_by=admin_user.id,
        )
    )
    session.flush()

    record_audit_log(
        session,
        actor_id=admin_user.id,
        action="bootstrap.initial_admin_provisioned",
        entity_type="user",
        entity_id=admin_user.id,
        after_data={
            "email": admin_user.email,
            "role": admin_role.name,
            "permission_count": len(ALL_CANONICAL_PERMISSIONS),
        },
        reason="Explicit operator bootstrap",
    )
    return admin_user
