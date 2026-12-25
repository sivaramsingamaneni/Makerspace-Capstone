"""Pydantic schemas for Requests, Allocations, Returns, and Inventory APIs (Phase 7.4.4)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Requests ---
class CreateRequestItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: uuid.UUID
    requested_qty: Decimal = Field(gt=0)


class CreateRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    purpose: str | None = Field(default=None, max_length=2000)
    needed_from: datetime | None = None
    needed_until: datetime | None = None
    items: list[CreateRequestItemPayload] = Field(min_length=1, max_length=50)


class ApproveRequestItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve_qty: Decimal = Field(gt=0)
    reservation_expires_at: datetime | None = None
    comment: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=100)


class RejectRequestItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=1000)


class CancelRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)


class ExpireReservationsResponse(BaseModel):
    expired_item_ids: list[uuid.UUID]
    expired_count: int


class RequestItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    usage_mode: str
    requested_qty: Decimal
    approved_qty: Decimal
    allocated_qty: Decimal
    released_qty: Decimal
    status: str
    reservation_expires_at: datetime | None = None
    expired_at: datetime | None = None


class RequestReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: uuid.UUID
    request_item_id: uuid.UUID | None = None
    reviewer_id: uuid.UUID
    decision: str
    approved_qty: Decimal | None = None
    comment: str | None = None
    created_at: datetime


class ResourceRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_number: str
    requester_id: uuid.UUID
    project_id: uuid.UUID | None = None
    status: str
    purpose: str | None = None
    needed_from: datetime | None = None
    needed_until: datetime | None = None
    submitted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ResourceRequestDetailResponse(ResourceRequestResponse):
    items: list[RequestItemResponse] = Field(default_factory=list)
    reviews: list[RequestReviewResponse] = Field(default_factory=list)


class ResourceRequestListResponse(BaseModel):
    items: list[ResourceRequestResponse]
    total: int
    limit: int
    offset: int


# --- Allocations & Returns ---
class CheckoutRequestItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_item_id: uuid.UUID
    allocated_qty: Decimal = Field(gt=0)
    asset_id: uuid.UUID | None = None
    due_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=100)


class DirectAllocationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: uuid.UUID
    allocated_to: uuid.UUID
    allocated_qty: Decimal = Field(gt=0)
    notes: str = Field(min_length=1, max_length=1000)
    asset_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    due_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=100)


class RecordReturnPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    returned_qty: Decimal = Field(gt=0)
    return_condition: Literal[
        "good", "damaged", "needs_maintenance", "lost", "unused_consumable"
    ]
    asset_id: uuid.UUID | None = None
    verified_unopened: bool = False
    verified_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=100)


class AllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    allocation_source: str
    request_item_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    resource_id: uuid.UUID
    resource_type: str
    usage_mode: str
    asset_id: uuid.UUID | None = None
    allocated_by: uuid.UUID
    allocated_to: uuid.UUID
    allocated_qty: Decimal
    returned_qty: Decimal
    lost_qty: Decimal
    status: str
    due_at: datetime | None = None
    notes: str | None = None
    created_at: datetime


class AllocationListResponse(BaseModel):
    items: list[AllocationResponse]
    total: int
    limit: int
    offset: int


class ReturnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    allocation_id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    asset_id: uuid.UUID | None = None
    received_by: uuid.UUID
    returned_qty: Decimal
    return_condition: str
    verified_unopened: bool
    verified_by: uuid.UUID | None = None
    verified_at: datetime | None = None
    notes: str | None = None
    created_at: datetime


# --- Inventory ---
class InventoryResourceResponse(BaseModel):
    id: uuid.UUID
    category_id: uuid.UUID
    name: str
    sku: str | None = None
    resource_type: str
    usage_mode: str
    unit_of_measure: str
    on_hand_qty: Decimal
    reserved_qty: Decimal
    allocated_qty: Decimal
    unavailable_qty: Decimal
    available_qty: Decimal
    low_stock_threshold: Decimal | None = None
    is_active: bool


class InventoryResourceListResponse(BaseModel):
    items: list[InventoryResourceResponse]
    total: int
    limit: int
    offset: int


class InventoryMovementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    asset_id: uuid.UUID | None = None
    movement_type: str
    quantity: Decimal
    on_hand_before: Decimal
    on_hand_after: Decimal
    reserved_before: Decimal
    reserved_after: Decimal
    allocated_before: Decimal
    allocated_after: Decimal
    unavailable_before: Decimal
    unavailable_after: Decimal
    actor_id: uuid.UUID
    reason: str
    reference_type: str | None = None
    reference_id: uuid.UUID | None = None
    created_at: datetime


class InventoryMovementListResponse(BaseModel):
    items: list[InventoryMovementResponse]
    total: int
    limit: int
    offset: int


class InventoryAssetResponse(BaseModel):
    """Read-only public representation of a serialized physical asset (no internal notes)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    usage_mode: str
    asset_tag: str
    serial_number: str | None = None
    status: str
    condition: str
    is_bookable: bool
    max_booking_duration_minutes: int | None = None
    location: str | None = None
    purchased_at: date | None = None
    created_at: datetime
    updated_at: datetime


class InventoryAssetListResponse(BaseModel):
    items: list[InventoryAssetResponse]
    total: int
    limit: int
    offset: int
