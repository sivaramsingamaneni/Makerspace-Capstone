"""Transactional user, role, and permission management services (Phase 7.4.2.2 / 7.4.2.4)."""

import re
import uuid

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissions import ADMIN_ACCESS_PERMISSIONS
from app.core.security import hash_password
from app.models.identity import Permission, Role, RolePermission, User, UserRole
from app.services.audit import record_audit_log
from app.services.auth import AuthService
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)

_UNIQUE_VIOLATION_SQLSTATE = "23505"
_LOCAL_PART_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _escape_like_pattern(value: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters (``\\``, ``%``, ``_``) for literal substring search."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == _UNIQUE_VIOLATION_SQLSTATE


def _normalize_email(email: str) -> str:
    """Normalize and structurally validate an email address (L1)."""
    cleaned = email.strip().lower()
    if not cleaned or len(cleaned) > 255 or any(ch.isspace() for ch in cleaned):
        raise ValidationError("A valid email address is required.")
    if cleaned.count("@") != 1:
        raise ValidationError("A valid email address is required.")
    local, domain = cleaned.split("@", 1)
    if (
        not local
        or len(local) > 64
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not _LOCAL_PART_RE.match(local)
    ):
        raise ValidationError("A valid email address is required.")
    labels = domain.split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.match(lbl) for lbl in labels):
        raise ValidationError("A valid email address is required.")
    return cleaned


def _normalize_required_text(value: str, field_name: str, max_len: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{field_name} must not be empty.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{field_name} must be at most {max_len} characters.")
    return cleaned


def _normalize_optional_text(value: str | None, field_name: str, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValidationError(f"{field_name} must be at most {max_len} characters.")
    return cleaned


class UserService:
    """User profile, listing, creation, and activation/deactivation operations.

    Lock ordering (H1 / M1): always lock ``users`` rows first, then ``user_roles``
    rows in ascending ``role_id`` order. Never commits independently.
    """

    @staticmethod
    def get_user_by_id(
        db: Session,
        *,
        user_id: uuid.UUID,
        for_update: bool = False,
    ) -> User:
        stmt = select(User).where(User.id == user_id)
        if for_update:
            stmt = stmt.with_for_update()
        user = db.execute(stmt).scalar_one_or_none()
        if user is None:
            raise NotFoundError(f"User '{user_id}' not found.")
        return user

    @staticmethod
    def update_self_profile(
        db: Session,
        *,
        user: User,
        full_name: str | None = None,
        department: str | None = None,
        department_provided: bool = False,
    ) -> User:
        """Update only allowlisted self-profile fields (``full_name``, ``department``)."""
        before = {"full_name": user.full_name, "department": user.department}
        changed = False

        if full_name is not None:
            new_name = _normalize_required_text(full_name, "full_name", 150)
            if new_name != user.full_name:
                user.full_name = new_name
                changed = True

        if department_provided:
            new_dept = _normalize_optional_text(department, "department", 100)
            if new_dept != user.department:
                user.department = new_dept
                changed = True

        if changed:
            db.flush()
            record_audit_log(
                db,
                actor_id=user.id,
                action="user.profile_updated",
                entity_type="user",
                entity_id=user.id,
                before_data=before,
                after_data={"full_name": user.full_name, "department": user.department},
            )
        return user

    @staticmethod
    def list_users(
        db: Session,
        *,
        limit: int = 20,
        offset: int = 0,
        is_active: bool | None = None,
        role_name: str | None = None,
        search: str | None = None,
    ) -> tuple[list[tuple[User, list[str]]], int]:
        """Return paginated users with sorted role names and total matching count."""
        stmt = select(User)
        count_stmt = select(func.count(func.distinct(User.id))).select_from(User)

        if is_active is not None:
            stmt = stmt.where(User.is_active.is_(is_active))
            count_stmt = count_stmt.where(User.is_active.is_(is_active))

        if role_name is not None and role_name.strip():
            clean_role = role_name.strip()
            role_filter = (
                select(UserRole.user_id)
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.name == clean_role)
            )
            stmt = stmt.where(User.id.in_(role_filter))
            count_stmt = count_stmt.where(User.id.in_(role_filter))

        if search is not None and search.strip():
            escaped = _escape_like_pattern(search.strip())
            pattern = f"%{escaped}%"
            cond = or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                User.student_or_staff_id.ilike(pattern, escape="\\"),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int(db.execute(count_stmt).scalar_one())
        users = (
            db.execute(
                stmt.order_by(User.created_at.desc(), User.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        if not users:
            return [], total

        user_ids = [u.id for u in users]
        role_rows = db.execute(
            select(UserRole.user_id, Role.name)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id.in_(user_ids))
            .order_by(Role.name.asc())
        ).all()
        roles_by_user: dict[uuid.UUID, list[str]] = {uid: [] for uid in user_ids}
        for uid, rname in role_rows:
            roles_by_user[uid].append(rname)

        return [(u, roles_by_user[u.id]) for u in users], total

    @staticmethod
    def create_user(
        db: Session,
        *,
        actor_id: uuid.UUID,
        email: str,
        full_name: str,
        password: str,
        student_or_staff_id: str | None = None,
        department: str | None = None,
    ) -> User:
        """Create a new active user with Argon2id password hashing and duplicate guards."""
        normalized_email = _normalize_email(email)
        clean_name = _normalize_required_text(full_name, "full_name", 150)
        clean_ext_id = _normalize_optional_text(student_or_staff_id, "student_or_staff_id", 64)
        clean_dept = _normalize_optional_text(department, "department", 100)

        existing_email = db.execute(
            select(User.id).where(func.lower(User.email) == normalized_email)
        ).scalar_one_or_none()
        if existing_email is not None:
            raise ConflictError("A user with this email address already exists.")

        if clean_ext_id is not None:
            existing_ext_id = db.execute(
                select(User.id).where(User.student_or_staff_id == clean_ext_id)
            ).scalar_one_or_none()
            if existing_ext_id is not None:
                raise ConflictError("A user with this student or staff ID already exists.")

        pw_hash = hash_password(password)
        user = User(
            email=normalized_email,
            full_name=clean_name,
            password_hash=pw_hash,
            student_or_staff_id=clean_ext_id,
            department=clean_dept,
            is_active=True,
        )
        db.add(user)
        try:
            db.flush()
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise ConflictError(
                    "A user with this email or student/staff ID already exists."
                ) from exc
            raise

        record_audit_log(
            db,
            actor_id=actor_id,
            action="user.created",
            entity_type="user",
            entity_id=user.id,
            after_data={
                "email": user.email,
                "full_name": user.full_name,
                "student_or_staff_id": user.student_or_staff_id,
                "department": user.department,
                "is_active": user.is_active,
            },
        )
        return user

    @staticmethod
    def set_user_status(
        db: Session,
        *,
        actor_id: uuid.UUID,
        target_user_id: uuid.UUID,
        is_active: bool,
        reason: str | None = None,
    ) -> tuple[User, int]:
        """Activate or deactivate a user under row lock (M1, L2).

        Deactivation always sweeps and revokes any active sessions for the user
        (even on repeated deactivation calls).
        """
        user = UserService.get_user_by_id(db, user_id=target_user_id, for_update=True)
        if not is_active and actor_id == user.id:
            raise ConflictError("Administrators cannot deactivate their own account.")

        clean_reason = _normalize_optional_text(reason, "reason", 255)
        before_active = user.is_active
        revoked_count = 0

        if not is_active:
            revoked_count = AuthService.revoke_all_user_sessions(
                db,
                user_id=user.id,
                actor_id=actor_id,
                reason="user_deactivated",
            )

        if before_active != is_active:
            user.is_active = is_active
            db.flush()
            record_audit_log(
                db,
                actor_id=actor_id,
                action="user.activated" if is_active else "user.deactivated",
                entity_type="user",
                entity_id=user.id,
                before_data={"is_active": before_active},
                after_data={"is_active": is_active, "sessions_revoked": revoked_count},
                reason=clean_reason,
            )
        elif revoked_count > 0:
            db.flush()
        return user, revoked_count


class RoleService:
    """Read-only role/permission queries and audited user role assignment/removal."""

    @staticmethod
    def list_roles_with_permissions(db: Session) -> list[tuple[Role, list[str]]]:
        roles = db.execute(select(Role).order_by(Role.name.asc())).scalars().all()
        if not roles:
            return []
        role_ids = [r.id for r in roles]
        rows = db.execute(
            select(RolePermission.role_id, Permission.code)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(RolePermission.role_id.in_(role_ids))
            .order_by(Permission.code.asc())
        ).all()
        perms_by_role: dict[uuid.UUID, list[str]] = {rid: [] for rid in role_ids}
        for rid, code in rows:
            perms_by_role[rid].append(code)
        return [(r, perms_by_role[r.id]) for r in roles]

    @staticmethod
    def list_permissions(db: Session) -> list[Permission]:
        return list(db.execute(select(Permission).order_by(Permission.code.asc())).scalars().all())

    @staticmethod
    def _lock_user_role_rows(db: Session, *, user_id: uuid.UUID) -> list[UserRole]:
        return (
            db.execute(
                select(UserRole)
                .where(UserRole.user_id == user_id)
                .order_by(UserRole.role_id.asc())
                .with_for_update()
            )
            .scalars()
            .all()
        )

    @staticmethod
    def assign_role(
        db: Session,
        *,
        actor_id: uuid.UUID,
        target_user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> tuple[UserRole, Role]:
        """Assign an existing role to an active user (M1 row lock, M2 subset check, L3)."""
        user = UserService.get_user_by_id(db, user_id=target_user_id, for_update=True)
        if not user.is_active:
            raise ConflictError("Cannot assign roles to an inactive user.")

        role = db.execute(select(Role).where(Role.id == role_id)).scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")

        # M2: prevent privilege escalation by requiring actor to hold all role permissions
        role_perms = set(
            db.execute(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == role_id)
            )
            .scalars()
            .all()
        )
        _actor_roles, actor_perms_list = AuthService.get_user_roles_and_permissions(
            db, user_id=actor_id
        )
        missing_perms = role_perms - set(actor_perms_list)
        if missing_perms:
            raise AuthorizationError(
                "Cannot assign a role containing permissions you do not possess."
            )

        existing = db.execute(
            select(UserRole).where(
                UserRole.user_id == target_user_id,
                UserRole.role_id == role_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("Role is already assigned to this user.")

        assignment = UserRole(
            user_id=target_user_id,
            role_id=role_id,
            assigned_by=actor_id,
        )
        db.add(assignment)
        try:
            db.flush()
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise ConflictError("Role is already assigned to this user.") from exc
            raise

        record_audit_log(
            db,
            actor_id=actor_id,
            action="user.role_assigned",
            entity_type="role",
            entity_id=role.id,
            after_data={
                "target_user_id": str(target_user_id),
                "role_id": str(role.id),
                "role_name": role.name,
            },
        )
        return assignment, role

    @staticmethod
    def remove_role(
        db: Session,
        *,
        actor_id: uuid.UUID,
        target_user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> Role:
        """Remove a role under ``users`` + ``user_roles`` row locks (H1 / M1)."""
        _ = UserService.get_user_by_id(db, user_id=target_user_id, for_update=True)
        locked_assignments = RoleService._lock_user_role_rows(db, user_id=target_user_id)

        role = db.execute(select(Role).where(Role.id == role_id)).scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")

        assignment_ids = {row.role_id for row in locked_assignments}
        if role_id not in assignment_ids:
            raise NotFoundError("Role assignment not found for this user.")

        if actor_id == target_user_id:
            remaining_role_ids = [rid for rid in assignment_ids if rid != role_id]
            remaining_perms: set[str] = set()
            if remaining_role_ids:
                remaining_perms = set(
                    db.execute(
                        select(Permission.code)
                        .join(RolePermission, RolePermission.permission_id == Permission.id)
                        .where(RolePermission.role_id.in_(remaining_role_ids))
                        .distinct()
                    )
                    .scalars()
                    .all()
                )
            current_perms = set(
                db.execute(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id.in_(list(assignment_ids)))
                    .distinct()
                )
                .scalars()
                .all()
            )
            lost_admin_perms = (current_perms & ADMIN_ACCESS_PERMISSIONS) - remaining_perms
            if lost_admin_perms:
                raise ConflictError(
                    "Administrators cannot remove a role that strips "
                    "their own administrative access."
                )

        db.execute(
            delete(UserRole).where(
                UserRole.user_id == target_user_id,
                UserRole.role_id == role_id,
            )
        )
        db.flush()

        record_audit_log(
            db,
            actor_id=actor_id,
            action="user.role_removed",
            entity_type="role",
            entity_id=role.id,
            before_data={
                "target_user_id": str(target_user_id),
                "role_id": str(role.id),
                "role_name": role.name,
            },
        )
        return role
