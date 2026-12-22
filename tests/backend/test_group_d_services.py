"""Focused unit tests for Group D guards, ProjectService, and CategoryService."""

import uuid
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from app.models.identity import User
from app.models.projects import Project
from app.services import (
    ConflictError,
    InactiveUserError,
    NotFoundError,
    ProjectService,
    ValidationError,
    require_active_user,
    require_open_project,
)


def _mock_scalar_result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def test_require_active_user_distinguishes_missing_inactive_and_system() -> None:
    session = MagicMock()
    uid = uuid.uuid4()

    # Missing user -> NotFoundError
    session.execute.return_value = _mock_scalar_result(None)
    with pytest.raises(NotFoundError):
        require_active_user(session, uid, "Staff")

    # Inactive human user -> InactiveUserError
    inactive = User(id=uid, email="x@example.com", full_name="X", password_hash="h", is_active=False)
    session.execute.return_value = _mock_scalar_result(inactive)
    with pytest.raises(InactiveUserError):
        require_active_user(session, uid, "Staff")

    # Approved inactive system user exception -> allowed
    returned = require_active_user(session, uid, "System", allow_system_user_id=uid)
    assert returned is inactive


def test_require_open_project_rejects_missing_and_terminal() -> None:
    session = MagicMock()
    pid = uuid.uuid4()

    session.execute.return_value = _mock_scalar_result(None)
    with pytest.raises(NotFoundError):
        require_open_project(session, pid)

    for status in ("completed", "cancelled"):
        proj = Project(
            id=pid,
            code="P1",
            title="Test",
            lead_id=uuid.uuid4(),
            created_by=uuid.uuid4(),
            status=status,
        )
        session.execute.return_value = _mock_scalar_result(proj)
        with pytest.raises(ConflictError):
            require_open_project(session, pid)


def test_project_service_input_guards() -> None:
    session = MagicMock()
    uid = uuid.uuid4()

    with pytest.raises(ValidationError):
        ProjectService.create_project(session, code="   ", title="Valid", lead_id=uid, created_by=uid)

    with pytest.raises(ValidationError):
        ProjectService.create_project(session, code="PRJ-1", title="   ", lead_id=uid, created_by=uid)

    with pytest.raises(ValidationError):
        ProjectService.add_member(session, project_id=uid, user_id=uid, assigned_by=uid, role="lead")

    with pytest.raises(ValidationError):
        ProjectService.add_planned_resource(
            session, project_id=uid, resource_id=uid, planned_qty=Decimal(0), added_by=uid
        )
