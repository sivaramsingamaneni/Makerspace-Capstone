"""Pydantic response schemas for Notifications, Audit Logs, and Reporting (Phase 7.4.6)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# --- Notifications ---
class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recipient_id: uuid.UUID
    notification_type: str
    title: str
    message: str
    reference_type: str | None = None
    reference_id: uuid.UUID | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    limit: int
    offset: int


class UnreadCountResponse(BaseModel):
    unread_count: int


class MarkAllReadResponse(BaseModel):
    marked_count: int


# --- Audit Logs (read-only) ---
class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    actor_id: uuid.UUID
    action: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    before_data: dict[str, Any] | None = None
    after_data: dict[str, Any] | None = None
    metadata_: dict[str, Any] = Field(default_factory=dict, serialization_alias="metadata")
    reason: str | None = None
    correlation_id: str | None = None
    created_at: datetime


class AuditLogListResponse(BaseModel):
    items: list[AuditLogResponse]
    total: int
    limit: int
    offset: int


# --- Reporting ---
class InventorySummary(BaseModel):
    active_resource_count: int
    total_on_hand_qty: Decimal
    total_reserved_qty: Decimal
    total_allocated_qty: Decimal
    total_unavailable_qty: Decimal
    total_available_qty: Decimal
    low_stock_count: int
    out_of_stock_count: int = 0


class DashboardSummaryResponse(BaseModel):
    generated_at: datetime
    inventory: InventorySummary
    pending_requests_count: int
    active_allocations_count: int
    upcoming_bookings_count: int
    upcoming_bookings_window_hours: int
    maintenance_by_status: dict[str, int]
    damage_by_status: dict[str, int]
    projects_by_status: dict[str, int]


class LowStockItem(BaseModel):
    id: uuid.UUID
    name: str
    sku: str | None = None
    resource_type: str
    unit_of_measure: str
    on_hand_qty: Decimal
    reserved_qty: Decimal
    unavailable_qty: Decimal
    available_qty: Decimal
    low_stock_threshold: Decimal


class LowStockListResponse(BaseModel):
    items: list[LowStockItem]
    total: int
    limit: int
    offset: int
