"""PostgreSQL-backed opaque session and authentication service (Phase 7.4.1.4)."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import (
    derive_csrf_token,
    generate_opaque_token,
    hash_token,
    verify_and_update_password,
    verify_dummy_password,
)
from app.models.identity import Permission, Role, RolePermission, User, UserRole, UserSession
from app.services.audit import record_audit_log
from app.services.errors import AuthenticationError

DEFAULT_IDLE_MINUTES = 60
DEFAULT_ABSOLUTE_HOURS = 24
DEFAULT_ACTIVITY_THROTTLE_MINUTES = 5


class AuthService:
    """Credential verification, opaque session lifecycle, and RBAC loading.

    Never commits independently and never exposes account existence, password
    hashes, raw session tokens, or token hashes.
    """

    @staticmethod
    def authenticate_and_create_session(
        db: Session,
        *,
        email: str,
        password: str,
        idle_minutes: int = DEFAULT_IDLE_MINUTES,
        absolute_hours: int = DEFAULT_ABSOLUTE_HOURS,
        user_agent: str | None = None,
        ip_address: str | None = None,
        now: datetime | None = None,
    ) -> tuple[User, UserSession, str, str]:
        """Verify credentials and enqueue a new ``UserSession`` inside caller's transaction.

        Returns ``(user, user_session, raw_session_token, raw_csrf_token)``.
        Raises generic ``AuthenticationError`` for unknown email, wrong password,
        or inactive account.
        """
        normalized_email = email.strip().lower()
        user = db.execute(
            select(User).where(func.lower(User.email) == normalized_email)
        ).scalar_one_or_none()

        if user is None:
            verify_dummy_password(password)
            raise AuthenticationError()

        verified, updated_hash = verify_and_update_password(password, user.password_hash)
        if not verified or not user.is_active:
            raise AuthenticationError()

        if updated_hash is not None:
            user.password_hash = updated_hash

        effective_now = now or datetime.now(UTC)
        raw_session_token = generate_opaque_token(32)
        raw_csrf_token = derive_csrf_token(raw_session_token)
        absolute_expires_at = effective_now + timedelta(hours=absolute_hours)
        idle_expires_at = min(
            effective_now + timedelta(minutes=idle_minutes),
            absolute_expires_at,
        )

        user_session = UserSession(
            user_id=user.id,
            token_hash=hash_token(raw_session_token),
            csrf_token_hash=hash_token(raw_csrf_token),
            created_at=effective_now,
            last_activity_at=effective_now,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
            user_agent=user_agent[:255] if user_agent else None,
            ip_address=ip_address[:64] if ip_address else None,
        )
        user.last_login_at = effective_now
        db.add(user_session)
        db.flush()

        record_audit_log(
            db,
            actor_id=user.id,
            action="auth.login",
            entity_type="user_session",
            entity_id=user_session.id,
            after_data={"rehashed": updated_hash is not None},
        )
        return user, user_session, raw_session_token, raw_csrf_token

    @staticmethod
    def get_valid_session(
        db: Session,
        *,
        raw_token: str,
        idle_minutes: int = DEFAULT_IDLE_MINUTES,
        throttle_minutes: int = DEFAULT_ACTIVITY_THROTTLE_MINUTES,
        now: datetime | None = None,
    ) -> UserSession:
        """Resolve an opaque session token and enforce revocation and expiry."""
        if not raw_token:
            raise AuthenticationError("Invalid or expired session.")

        digest = hash_token(raw_token)
        user_session = db.execute(
            select(UserSession).where(UserSession.token_hash == digest)
        ).scalar_one_or_none()
        if user_session is None:
            raise AuthenticationError("Invalid or expired session.")

        effective_now = now or datetime.now(UTC)
        if (
            user_session.revoked_at is not None
            or user_session.idle_expires_at <= effective_now
            or user_session.absolute_expires_at <= effective_now
        ):
            raise AuthenticationError("Invalid or expired session.")

        # Throttled sliding idle expiration update
        if effective_now - user_session.last_activity_at >= timedelta(minutes=throttle_minutes):
            user_session.last_activity_at = effective_now
            user_session.idle_expires_at = min(
                effective_now + timedelta(minutes=idle_minutes),
                user_session.absolute_expires_at,
            )

        return user_session

    @staticmethod
    def revoke_session(
        db: Session,
        *,
        user_session: UserSession,
        actor_id: uuid.UUID,
        reason: str = "logout",
        now: datetime | None = None,
    ) -> UserSession:
        """Revoke an active session and enqueue an audit record."""
        effective_now = now or datetime.now(UTC)
        if user_session.revoked_at is None:
            user_session.revoked_at = max(effective_now, user_session.created_at)
            user_session.revoked_reason = reason.strip()[:50] if reason else "logout"
            record_audit_log(
                db,
                actor_id=actor_id,
                action="auth.logout",
                entity_type="user_session",
                entity_id=user_session.id,
                after_data={"revoked_reason": user_session.revoked_reason},
            )
        return user_session

    @staticmethod
    def revoke_all_user_sessions(
        db: Session,
        *,
        user_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str = "user_deactivated",
        now: datetime | None = None,
    ) -> int:
        """Atomically revoke all active sessions for ``user_id`` inside caller's transaction."""
        effective_now = now or datetime.now(UTC)
        clean_reason = reason.strip()[:50] if reason else "user_deactivated"
        active_sessions = (
            db.execute(
                select(UserSession).where(
                    UserSession.user_id == user_id,
                    UserSession.revoked_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for user_session in active_sessions:
            user_session.revoked_at = max(effective_now, user_session.created_at)
            user_session.revoked_reason = clean_reason
        if active_sessions:
            record_audit_log(
                db,
                actor_id=actor_id,
                action="auth.sessions_revoked",
                entity_type="user",
                entity_id=user_id,
                after_data={
                    "revoked_count": len(active_sessions),
                    "revoked_reason": clean_reason,
                },
            )
        return len(active_sessions)

    @staticmethod
    def get_user_roles_and_permissions(
        db: Session,
        *,
        user_id: uuid.UUID,
    ) -> tuple[list[str], list[str]]:
        """Load sorted distinct role names and permission codes for ``user_id``."""
        roles = (
            db.execute(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == user_id)
                .distinct()
                .order_by(Role.name.asc())
            )
            .scalars()
            .all()
        )
        permissions = (
            db.execute(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .join(UserRole, UserRole.role_id == RolePermission.role_id)
                .where(UserRole.user_id == user_id)
                .distinct()
                .order_by(Permission.code.asc())
            )
            .scalars()
            .all()
        )
        return list(roles), list(permissions)
