"""Pydantic schemas for read-only operational intelligence endpoints (Phase 9.4)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DateRangeWindow(BaseModel):
    start_date: datetime
    end_date: datetime
    window_days: float


class MostUsedResourceItem(BaseModel):
    rank: int
    resource_id: uuid.UUID
    sku: str
    name: str
    resource_type: str
    usage_mode: str
    unit_of_measure: str
    # Populated for metric_basis="bookings"
    total_booking_count: int | None = None
    checked_in_or_completed_count: int | None = None
    no_show_count: int | None = None
    scheduled_hours: Decimal | None = None
    # Populated for metric_basis="allocations"
    allocation_count: int | None = None
    total_allocated_qty: Decimal | None = None


class MostUsedResourcesResponse(BaseModel):
    generated_at: datetime
    metric_basis: Literal["bookings", "allocations"]
    metric_definition: str
    date_range: DateRangeWindow
    insufficient_data: bool
    items: list[MostUsedResourceItem] = Field(default_factory=list)


class ConsumableStockItem(BaseModel):
    resource_id: uuid.UUID
    sku: str
    name: str
    unit_of_measure: str
    on_hand_qty: Decimal
    reserved_qty: Decimal
    allocated_qty: Decimal
    unavailable_qty: Decimal
    available_qty: Decimal
    low_stock_threshold: Decimal
    is_low_stock: bool


class ConsumableStockResponse(BaseModel):
    generated_at: datetime
    metric_definition: str
    low_stock_only: bool
    total: int
    low_stock_total: int
    limit: int
    offset: int
    items: list[ConsumableStockItem] = Field(default_factory=list)


class ConsumableDepletionItem(BaseModel):
    resource_id: uuid.UUID
    sku: str
    name: str
    unit_of_measure: str
    available_qty: Decimal
    issued_qty: Decimal
    received_qty: Decimal
    loss_or_disposal_qty: Decimal
    movement_count: int
    daily_depletion_rate: Decimal | None = None
    estimated_days_remaining: Decimal | None = None
    insufficient_history: bool


class ConsumableDepletionResponse(BaseModel):
    generated_at: datetime
    metric_definition: str
    date_range: DateRangeWindow
    insufficient_data: bool
    items: list[ConsumableDepletionItem] = Field(default_factory=list)


class ResourceUtilizationItem(BaseModel):
    resource_id: uuid.UUID
    sku: str
    name: str
    resource_type: str
    usage_mode: str
    unit_of_measure: str
    on_hand_qty: Decimal
    reserved_qty: Decimal
    allocated_qty: Decimal
    unavailable_qty: Decimal
    available_qty: Decimal
    active_allocation_count: int
    utilization_ratio: Decimal | None = None
    asset_status_counts: dict[str, int] = Field(default_factory=dict)


class ResourceUtilizationResponse(BaseModel):
    generated_at: datetime
    metric_definition: str
    resource_type_filter: str | None = None
    total: int
    limit: int
    offset: int
    items: list[ResourceUtilizationItem] = Field(default_factory=list)


class RequestSummaryResponse(BaseModel):
    generated_at: datetime
    metric_definition: str
    date_range: DateRangeWindow | None = None
    total_requests: int
    pending_approval_count: int
    active_fulfillment_count: int
    oldest_pending_submitted_at: datetime | None = None
    by_status: dict[str, int] = Field(default_factory=dict)


SUPPORTED_INTELLIGENCE_OPERATIONS: tuple[str, ...] = (
    "most_used_resources",
    "consumable_stock",
    "consumable_depletion",
    "resource_utilization",
    "requests_summary",
)

RouteOperation = Literal[
    "most_used_resources",
    "consumable_stock",
    "consumable_depletion",
    "resource_utilization",
    "requests_summary",
    "unsupported",
    "clarification_needed",
]


class IntelligenceRoutePlan(BaseModel):
    """Strict allowlist schema validating ``qwen2.5:3b`` routing output (no SQL, no extras)."""

    model_config = ConfigDict(extra="forbid")

    operation: RouteOperation
    metric_basis: Literal["bookings", "allocations"] | None = None
    days: int | None = Field(default=None, ge=1, le=366)
    limit: int | None = Field(default=None, ge=1, le=20)
    low_stock_only: bool | None = None
    resource_type: Literal["asset", "reusable_tool", "consumable"] | None = None
    reason: str | None = Field(default=None, max_length=300)


class IntelligenceAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)


class IntelligenceAskResponse(BaseModel):
    question: str
    status: Literal["answered", "unsupported", "clarification_needed"]
    operation: str | None = None
    explanation: str
    data: dict[str, Any] | None = None
    metric_definition: str | None = None
    date_range: DateRangeWindow | None = None
    generated_at: datetime
    limitations: list[str] = Field(default_factory=list)
    model: str
