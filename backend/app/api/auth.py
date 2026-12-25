"""Authentication endpoints: login, logout, and current user identity (Phase 7.4.1.4)."""

import hmac

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_session,
    get_current_user,
    require_csrf,
    validate_origin_header,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.rate_limit import login_rate_limiter
from app.core.security import derive_csrf_token, hash_token
from app.models.identity import User, UserSession
from app.schemas.auth import (
    AuthUserResponse,
    CsrfTokenResponse,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    MeResponse,
)
from app.services.auth import AuthService
from app.services.errors import AuthenticationError

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password and issue HttpOnly session cookie",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> LoginResponse:
    """Verify credentials, enforce rate limiting, persist opaque session hash, and set cookie."""
    validate_origin_header(request, settings)

    client_ip = request.client.host if request.client else "unknown"
    normalized_email = payload.email.strip().lower()
    rate_key = f"{client_ip}:{normalized_email}"

    if login_rate_limiter.is_limited(
        rate_key,
        max_attempts=settings.login_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
        )

    try:
        user, user_session, raw_token, raw_csrf_token = AuthService.authenticate_and_create_session(
            db,
            email=payload.email,
            password=payload.password,
            idle_minutes=settings.session_idle_minutes,
            absolute_hours=settings.session_absolute_hours,
            user_agent=request.headers.get("user-agent"),
            ip_address=client_ip,
        )
    except AuthenticationError as exc:
        db.rollback()
        login_rate_limiter.record_failure(
            rate_key,
            window_seconds=settings.login_rate_limit_window_seconds,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    db.commit()
    login_rate_limiter.clear_key(rate_key)

    max_age = settings.session_absolute_hours * 3600
    response.set_cookie(
        key=settings.effective_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
        max_age=max_age,
    )
    return LoginResponse(
        user=AuthUserResponse.model_validate(user),
        csrf_token=raw_csrf_token,
        idle_expires_at=user_session.idle_expires_at,
        absolute_expires_at=user_session.absolute_expires_at,
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke current session and clear authentication cookie",
)
def logout(
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user_session: UserSession = Depends(get_current_session),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> LogoutResponse:
    """Revoke server-side session record and clear the HttpOnly session cookie."""
    AuthService.revoke_session(
        db,
        user_session=user_session,
        actor_id=user_session.user_id,
        reason="logout",
    )
    db.commit()

    response.delete_cookie(
        key=settings.effective_cookie_name,
        path="/",
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.cookie_samesite,
    )
    return LogoutResponse()


@router.get(
    "/me",
    response_model=MeResponse,
    status_code=status.HTTP_200_OK,
    summary="Return currently authenticated user, roles, and permissions",
)
def me(
    user: User = Depends(get_current_user),  # noqa: B008
    user_session: UserSession = Depends(get_current_session),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MeResponse:
    """Return authenticated user profile along with server-loaded RBAC roles and permissions."""
    roles, permissions = AuthService.get_user_roles_and_permissions(db, user_id=user.id)
    db.commit()
    return MeResponse(
        user=AuthUserResponse.model_validate(user),
        roles=roles,
        permissions=permissions,
        idle_expires_at=user_session.idle_expires_at,
        absolute_expires_at=user_session.absolute_expires_at,
    )


@router.get(
    "/csrf",
    response_model=CsrfTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Issue a fresh CSRF synchronizer token bound to the current session",
)
def refresh_csrf_token(
    request: Request,
    _user: User = Depends(get_current_user),  # noqa: B008
    user_session: UserSession = Depends(get_current_session),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> CsrfTokenResponse:
    """Return the session-bound synchronizer CSRF token without invalidating other tabs (F3)."""
    validate_origin_header(request, settings)
    raw_session_token = request.cookies.get(settings.effective_cookie_name)
    if not raw_session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    raw_csrf_token = derive_csrf_token(raw_session_token)
    derived_hash = hash_token(raw_csrf_token)
    if not hmac.compare_digest(derived_hash, user_session.csrf_token_hash):
        user_session.csrf_token_hash = derived_hash
    db.commit()
    return CsrfTokenResponse(csrf_token=raw_csrf_token)
