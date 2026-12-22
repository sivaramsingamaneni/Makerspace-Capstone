"""FastAPI authentication, CSRF, Origin, and RBAC dependencies (Phase 7.4.1.4)."""

import hmac
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import hash_token
from app.models.identity import User, UserSession
from app.services.auth import AuthService
from app.services.errors import AuthenticationError


def validate_origin_header(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> None:
    """Reject cross-origin requests whose Origin header is not in ``effective_allowed_origins``."""
    origin = request.headers.get("origin")
    if origin is not None:
        normalized = origin.strip().rstrip("/")
        if not normalized or normalized == "null" or normalized not in (
            settings.effective_allowed_origins
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Origin not allowed.",
            )


def get_current_session(
    request: Request,
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> UserSession:
    """Authenticate the caller from the HttpOnly session cookie and return ``UserSession``."""
    raw_token = request.cookies.get(settings.effective_cookie_name)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    try:
        user_session = AuthService.get_valid_session(
            db,
            raw_token=raw_token,
            idle_minutes=settings.session_idle_minutes,
            throttle_minutes=settings.session_activity_throttle_minutes,
        )
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    return user_session


def get_current_user(
    user_session: UserSession = Depends(get_current_session),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> User:
    """Load the active ``User`` owning the validated ``UserSession``."""
    user = db.execute(
        select(User).where(User.id == user_session.user_id)
    ).scalar_one_or_none()
    if user is None or not user.is_active:
        AuthService.revoke_session(
            db,
            user_session=user_session,
            actor_id=user_session.user_id,
            reason="inactive_user",
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session.",
        )
    return user


def require_csrf(
    request: Request,
    user_session: UserSession = Depends(get_current_session),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> None:
    """Enforce Origin allowlist and constant-time ``X-CSRF-Token`` match on mutations."""
    validate_origin_header(request, settings)
    csrf_header = request.headers.get("x-csrf-token")
    if not csrf_header:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing CSRF token.",
        )
    expected_hash = user_session.csrf_token_hash
    actual_hash = hash_token(csrf_header)
    if not hmac.compare_digest(actual_hash, expected_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid CSRF token.",
        )


def require_permission(permission_code: str) -> Callable[..., User]:
    """Return a FastAPI dependency enforcing server-side RBAC ``permission_code``."""

    def _checker(
        user: User = Depends(get_current_user),  # noqa: B008
        db: Session = Depends(get_db),  # noqa: B008
    ) -> User:
        _roles, permissions = AuthService.get_user_roles_and_permissions(
            db, user_id=user.id
        )
        if permission_code not in permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        return user

    return _checker
