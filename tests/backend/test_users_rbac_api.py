"""Focused unit tests for Phase 7.4.2.2 user, role, and permission schemas & constants."""

import uuid
from datetime import UTC, datetime

import pytest
from app.core.permissions import ADMIN_ACCESS_PERMISSIONS, USER_RBAC_PERMISSIONS
from app.schemas.users import (
    AdminUserResponse,
    CreateUserRequest,
    UpdateSelfProfileRequest,
    UserProfileResponse,
)
from app.services.errors import ValidationError as ServiceValidationError
from app.services.references import ENTITY_MODEL_REGISTRY
from app.services.users import _escape_like_pattern, _normalize_email
from pydantic import ValidationError


def test_canonical_permissions_use_dotted_notation_and_are_unique() -> None:
    assert len(USER_RBAC_PERMISSIONS) == len(set(USER_RBAC_PERMISSIONS))
    for code in USER_RBAC_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()
    assert ADMIN_ACCESS_PERMISSIONS.issubset(set(USER_RBAC_PERMISSIONS))


def test_self_profile_update_forbids_disallowed_fields() -> None:
    ok = UpdateSelfProfileRequest(full_name="New Name", department="Robotics")
    assert ok.full_name == "New Name"
    assert ok.department == "Robotics"

    for forbidden in (
        {"email": "hacker@example.com"},
        {"is_active": False},
        {"roles": ["admin"]},
        {"password_hash": "abc"},
        {"student_or_staff_id": "S999"},
    ):
        with pytest.raises(ValidationError):
            UpdateSelfProfileRequest(**forbidden)


def test_create_user_request_enforces_password_bounds_and_extra_forbid() -> None:
    valid = CreateUserRequest(
        email="alice@example.com",
        full_name="Alice Example",
        password="Valid-Password-123!",
    )
    assert valid.email == "alice@example.com"

    with pytest.raises(ValidationError):
        CreateUserRequest(email="alice@example.com", full_name="Alice", password="short")

    with pytest.raises(ValidationError):
        CreateUserRequest(
            email="alice@example.com",
            full_name="Alice",
            password="Valid-Password-123!",
            is_active=False,  # type: ignore[call-arg]
        )


def test_user_response_schemas_exclude_secret_fields() -> None:
    now = datetime.now(UTC)
    profile = UserProfileResponse(
        id=uuid.uuid4(),
        email="alice@example.com",
        full_name="Alice",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    admin = AdminUserResponse(**profile.model_dump(), roles=["admin"])
    for dumped in (profile.model_dump(), admin.model_dump()):
        flat = str(dumped).lower()
        assert "password_hash" not in flat
        assert "token_hash" not in flat
        assert "csrf_token_hash" not in flat


def test_escape_like_pattern_neutralizes_wildcards() -> None:
    """M3: SQL LIKE metacharacters are escaped for literal substring matching."""
    assert _escape_like_pattern("100%_test\\a") == "100\\%\\_test\\\\a"
    assert _escape_like_pattern("alice") == "alice"


def test_normalize_email_rejects_malformed_addresses() -> None:
    """L1: malformed structural email strings are rejected."""
    assert _normalize_email("  Alice.Doe+1@Sub.Example.EDU ") == "alice.doe+1@sub.example.edu"
    for bad in ("@a.b", "a@.", "a..b@example.com", "a@b", "a @example.com", ".a@example.com"):
        with pytest.raises(ServiceValidationError):
            _normalize_email(bad)


def test_entity_registry_includes_role_and_permission() -> None:
    """L4: role and permission models are canonical audit entity references."""
    assert "role" in ENTITY_MODEL_REGISTRY
    assert "permission" in ENTITY_MODEL_REGISTRY
