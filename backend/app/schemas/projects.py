"""Pydantic request/response schemas for Projects APIs (Phase 7.4.3)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CreateProjectRequest(BaseModel):
    """Student/member payload for ``POST /api/v1/projects`` (always starts as ``proposed``)."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
    objectives: str | None = Field(default=None, max_length=4000)
    start_date: date | None = None
    target_end_date: date | None = None


class ApproveProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=1000)


class RejectProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)


class UpdateProjectStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "on_hold", "completed", "cancelled"]
    reason: str | None = Field(default=None, max_length=1000)


class TransferLeadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_lead_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=1000)


class AddMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    role: Literal["supervisor", "member"] = "member"


class AddPlannedResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: uuid.UUID
    planned_qty: Decimal = Field(gt=0)
    notes: str | None = Field(default=None, max_length=1000)


class UpdatePlannedResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planned_qty: Decimal | None = Field(default=None, gt=0)
    notes: str | None = Field(default=None, max_length=1000)


class ProjectMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    is_active: bool
    assigned_by: uuid.UUID
    joined_at: datetime
    left_at: datetime | None = None


class ProjectResourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    planned_qty: Decimal
    notes: str | None = None
    added_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    title: str
    description: str | None = None
    objectives: str | None = None
    lead_id: uuid.UUID
    created_by: uuid.UUID
    status: str
    start_date: date | None = None
    target_end_date: date | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProjectDetailResponse(ProjectResponse):
    members: list[ProjectMemberResponse] = Field(default_factory=list)
    planned_resources: list[ProjectResourceResponse] = Field(default_factory=list)


class ProjectListResponse(BaseModel):
    items: list[ProjectResponse]
    total: int
    limit: int
    offset: int
