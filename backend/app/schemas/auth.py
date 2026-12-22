"""Pydantic request/response schemas for authentication endpoints.

Never include ``password_hash``, ``token_hash``, ``csrf_token_hash``, or raw
session tokens in any response model.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    """Credentials payload for ``POST /api/v1/auth/login``."""

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class AuthUserResponse(BaseModel):
    """Public representation of an authenticated user."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    student_or_staff_id: str | None = None
    department: str | None = None
    is_active: bool
    last_login_at: datetime | None = None


class LoginResponse(BaseModel):
    """Response for ``POST /api/v1/auth/login`` (session token is HttpOnly cookie only)."""

    user: AuthUserResponse
    csrf_token: str
    idle_expires_at: datetime
    absolute_expires_at: datetime


class MeResponse(BaseModel):
    """Response for ``GET /api/v1/auth/me``."""

    user: AuthUserResponse
    roles: list[str]
    permissions: list[str]
    idle_expires_at: datetime
    absolute_expires_at: datetime


class LogoutResponse(BaseModel):
    """Response for ``POST /api/v1/auth/logout``."""

    detail: str = "Logged out."


class CsrfTokenResponse(BaseModel):
    """Response for ``GET /api/v1/auth/csrf`` returning a fresh synchronizer token."""

    csrf_token: str
