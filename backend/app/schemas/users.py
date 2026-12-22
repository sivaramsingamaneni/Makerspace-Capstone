"""Pydantic request/response schemas for users, roles, and permissions (Phase 7.4.2.2).

Never include ``password_hash``, ``token_hash``, ``csrf_token_hash``, or raw
session tokens in any response model.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserProfileResponse(BaseModel):
    """Public representation of a user profile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    student_or_staff_id: str | None = None
    department: str | None = None
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdminUserResponse(UserProfileResponse):
    """Admin representation of a user including assigned role names."""

    roles: list[str] = Field(default_factory=list)


class UserListResponse(BaseModel):
    """Paginated list of users for administrators."""

    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int


class UpdateSelfProfileRequest(BaseModel):
    """Strict allowlist for ``PATCH /api/v1/users/me``.

    Forbids unexpected fields to prevent mass assignment (e.g. ``is_active``,
    ``email``, ``roles``, ``password_hash``, ``student_or_staff_id``).
    """

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=1, max_length=150)
    department: str | None = Field(default=None, max_length=100)


class CreateUserRequest(BaseModel):
    """Admin request payload for ``POST /api/v1/users``."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=12, max_length=128)
    student_or_staff_id: str | None = Field(default=None, max_length=64)
    department: str | None = Field(default=None, max_length=100)


class UpdateUserStatusRequest(BaseModel):
    """Admin request payload for ``PATCH /api/v1/users/{user_id}/status``."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool
    reason: str | None = Field(default=None, max_length=255)


class UserStatusResponse(BaseModel):
    """Response for ``PATCH /api/v1/users/{user_id}/status``."""

    user: UserProfileResponse
    sessions_revoked: int


class RoleResponse(BaseModel):
    """Read-only representation of a role with its permission codes."""

    id: uuid.UUID
    name: str
    description: str | None = None
    created_at: datetime
    permissions: list[str] = Field(default_factory=list)


class PermissionResponse(BaseModel):
    """Read-only representation of a permission code."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    description: str | None = None
    created_at: datetime


class AssignRoleRequest(BaseModel):
    """Request payload for ``POST /api/v1/users/{user_id}/roles``."""

    model_config = ConfigDict(extra="forbid")

    role_id: uuid.UUID


class UserRoleAssignmentResponse(BaseModel):
    """Response for assigning a role to a user."""

    user_id: uuid.UUID
    role_id: uuid.UUID
    role_name: str
    assigned_by: uuid.UUID | None = None
    assigned_at: datetime


class RoleRemovalResponse(BaseModel):
    """Response for removing a role from a user."""

    user_id: uuid.UUID
    role_id: uuid.UUID
    role_name: str
    detail: str = "Role removed."
