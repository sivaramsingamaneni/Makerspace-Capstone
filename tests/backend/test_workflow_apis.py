"""Focused unit tests for Phase 7.4.4 workflow API schemas and permission constants."""

import uuid
from decimal import Decimal

import pytest
from app.core.permissions import WORKFLOW_PERMISSIONS
from app.schemas.workflows import (
    ApproveRequestItemPayload,
    CreateRequestPayload,
    DirectAllocationPayload,
    RecordReturnPayload,
)
from pydantic import ValidationError


def test_workflow_permissions_dotted_and_unique() -> None:
    assert len(WORKFLOW_PERMISSIONS) == len(set(WORKFLOW_PERMISSIONS))
    for code in WORKFLOW_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()


def test_workflow_payloads_forbid_extra_fields_and_validate_quantities() -> None:
    with pytest.raises(ValidationError):
        CreateRequestPayload(items=[])

    with pytest.raises(ValidationError):
        ApproveRequestItemPayload(approve_qty=Decimal(0))

    with pytest.raises(ValidationError):
        DirectAllocationPayload(
            resource_id=uuid.uuid4(),
            allocated_to=uuid.uuid4(),
            allocated_qty=Decimal(1),
            notes="",
        )

    with pytest.raises(ValidationError):
        RecordReturnPayload(
            returned_qty=Decimal(1),
            return_condition="broken",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        RecordReturnPayload(
            returned_qty=Decimal(1),
            return_condition="good",
            unexpected=True,  # type: ignore[call-arg]
        )
