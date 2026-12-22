"""Focused unit tests for Phase 7.4.3 Projects API schemas and permission constants."""

import uuid
from decimal import Decimal

import pytest
from app.core.permissions import PROJECT_PERMISSIONS
from app.schemas.projects import (
    AddMemberRequest,
    AddPlannedResourceRequest,
    CreateProjectRequest,
    UpdateProjectStatusRequest,
)
from pydantic import ValidationError


def test_project_permissions_use_dotted_notation_and_are_unique() -> None:
    assert len(PROJECT_PERMISSIONS) == len(set(PROJECT_PERMISSIONS))
    for code in PROJECT_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()


def test_create_project_request_forbids_extra_fields() -> None:
    ok = CreateProjectRequest(code="PRJ-001", title="Rover")
    assert ok.code == "PRJ-001"

    for bad in (
        {"code": "PRJ-001", "title": "Rover", "status": "active"},
        {"code": "PRJ-001", "title": "Rover", "lead_id": str(uuid.uuid4())},
        {"code": "PRJ-001", "title": "Rover", "created_by": str(uuid.uuid4())},
    ):
        with pytest.raises(ValidationError):
            CreateProjectRequest(**bad)


def test_member_status_and_resource_schemas_validate_strictly() -> None:
    with pytest.raises(ValidationError):
        AddMemberRequest(user_id=uuid.uuid4(), role="lead")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        UpdateProjectStatusRequest(status="proposed")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        AddPlannedResourceRequest(resource_id=uuid.uuid4(), planned_qty=Decimal(0))
