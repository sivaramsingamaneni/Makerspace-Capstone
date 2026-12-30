"""Pydantic schemas for Requests, Allocations, Returns, and Inventory APIs (Phase 7.4.4)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.catalog import MAX_BOOKING_DURATION_MINUTES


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
    sku: str
    description: str | None = None
    resource_type: str
    usage_mode: str
    unit_of_measure: str
    location: str | None = None
    on_hand_qty: Decimal
    reserved_qty: Decimal
    allocated_qty: Decimal
    unavailable_qty: Decimal
    available_qty: Decimal
    low_stock_threshold: Decimal
    inventory_revision: str = "0"
    requires_approval: bool = True
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CreateResourcePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=150)
    resource_type: Literal["asset", "reusable_tool", "consumable"]
    usage_mode: Literal["take_away", "onsite_only", "both"] = "take_away"
    unit_of_measure: str = Field(default="unit", min_length=1, max_length=30)
    description: str | None = Field(default=None, max_length=2000)
    location: str | None = Field(default=None, max_length=150)
    low_stock_threshold: Decimal = Field(default=Decimal(0), ge=0)
    requires_approval: bool = True


class UpdateResourcePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID | None = None
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    unit_of_measure: str | None = Field(default=None, min_length=1, max_length=30)
    location: str | None = Field(default=None, max_length=150)
    low_stock_threshold: Decimal = Field(
        default=None,  # type: ignore[assignment]
        ge=0,
        json_schema_extra=lambda schema: schema.pop("default", None),
    )
    requires_approval: bool | None = None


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
    resource_name: str | None = None
    resource_sku: str | None = None
    asset_tag: str | None = None
    actor_name: str | None = None
    created_at: datetime


class InventoryMovementListResponse(BaseModel):
    items: list[InventoryMovementResponse]
    total: int
    limit: int
    offset: int


class StockReceiptPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: Decimal = Field(gt=0)
    reason: str = Field(min_length=1, max_length=2000)
    expected_revision: int | str | None = None
    reference_type: str | None = Field(default=None, max_length=50)
    reference_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class StockAdjustmentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    movement_type: Literal["consumable_adjustment", "admin_correction", "loss_write_off"]
    quantity_delta: Decimal
    reason: str = Field(min_length=1, max_length=2000)
    expected_revision: int | str | None = None
    reference_type: str | None = Field(default=None, max_length=50)
    reference_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class PhysicalCountPayload(BaseModel):
    """Physical count verification requiring mandatory ``expected_revision`` (INV-002)."""

    model_config = ConfigDict(extra="forbid")

    counted_quantity: Decimal = Field(ge=0)
    expected_revision: int | str
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class PhysicalCountResponse(BaseModel):
    resource: InventoryResourceResponse
    movement: InventoryMovementResponse | None = None
    no_change: bool = False
    replayed: bool = False


class StockOperationResponse(BaseModel):
    resource: InventoryResourceResponse
    movement: InventoryMovementResponse
    replayed: bool = False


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
    resource_name: str | None = None
    resource_sku: str | None = None
    created_at: datetime
    updated_at: datetime


class InventoryAssetAdminDetailResponse(InventoryAssetResponse):
    """Privileged administrative asset detail including internal ``notes`` (INV-014)."""

    notes: str | None = None


class InventoryAssetListResponse(BaseModel):
    items: list[InventoryAssetResponse]
    total: int
    limit: int
    offset: int


class CreateAssetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_tag: str = Field(min_length=1, max_length=64)
    serial_number: str | None = Field(default=None, max_length=100)
    condition: Literal["new", "good", "fair"] = "good"
    is_bookable: bool = False
    max_booking_duration_minutes: int | None = Field(
        default=None, gt=0, le=MAX_BOOKING_DURATION_MINUTES
    )
    location: str | None = Field(default=None, max_length=150)
    purchased_at: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    reason: str = Field(
        default="Initial serialized asset registration",
        min_length=1,
        max_length=2000,
    )
    idempotency_key: str | None = Field(default=None, max_length=128)


class UpdateAssetPayload(BaseModel):
    """Metadata-only updates; status/lifecycle/resource/snapshots are forbidden."""

    model_config = ConfigDict(extra="forbid")

    asset_tag: str | None = Field(default=None, min_length=1, max_length=64)
    serial_number: str | None = Field(default=None, max_length=100)
    condition: Literal["new", "good", "fair", "damaged", "unusable"] | None = None
    is_bookable: bool | None = None
    max_booking_duration_minutes: int | None = Field(
        default=None, gt=0, le=MAX_BOOKING_DURATION_MINUTES
    )
    location: str | None = Field(default=None, max_length=150)
    purchased_at: date | None = None
    notes: str | None = Field(default=None, max_length=2000)


class RetireAssetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class AssetOperationResponse(BaseModel):
    asset: InventoryAssetResponse
    resource: InventoryResourceResponse
    movement: InventoryMovementResponse
    replayed: bool = False


# --- Categories (Phase 4 Task 2) ---
class CreateCategoryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    parent_id: uuid.UUID | None = None


class UpdateCategoryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class SetCategoryParentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_id: uuid.UUID | None = None


class ReactivatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    parent_id: uuid.UUID | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CategoryListResponse(BaseModel):
    items: list[CategoryResponse]
    total: int
    limit: int
    offset: int


# --- Student-Safe Catalog (Phase 4.1 / INV-001) ---
class CatalogCategoryResponse(BaseModel):
    """Explicit allowlist for browsing active categories (no admin metadata)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    parent_id: uuid.UUID | None = None


class CatalogCategoryListResponse(BaseModel):
    items: list[CatalogCategoryResponse]
    total: int
    limit: int
    offset: int


class CatalogResourceResponse(BaseModel):
    """Explicit allowlist for browsing active resources.

    Omits ``sku``, ``location`` (pending disclosure policy), stock breakdowns,
    ``low_stock_threshold``, ``is_active``, and audit/admin timestamps.
    """

    id: uuid.UUID
    category_id: uuid.UUID
    name: str
    description: str | None = None
    resource_type: str
    usage_mode: str
    unit_of_measure: str
    requires_approval: bool
    in_stock: bool
    available_qty: Decimal


class CatalogResourceListResponse(BaseModel):
    items: list[CatalogResourceResponse]
    total: int
    limit: int
    offset: int


class OperationOutcomeResponse(BaseModel):
    """Candidate W11 read-only operation outcome recovery response (Option A)."""

    operation: Literal[
        "stock_receipt",
        "stock_adjustment",
        "physical_count",
        "asset_register",
        "asset_retire",
    ]
    outcome: Literal["committed", "unknown", "legacy_reconciliation_required"]
    target_type: Literal["resource", "resource_asset"] | None = None
    target_id: uuid.UUID | None = None
    original_status: int | None = None
    original_response: dict[str, Any] | None = None
