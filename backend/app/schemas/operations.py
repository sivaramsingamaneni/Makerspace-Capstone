"""Pydantic schemas for Bookings, Damage Reports, and Maintenance APIs (Phase 7.4.5)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Bookings ---
class CreateBookingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    start_time: datetime
    end_time: datetime
    project_id: uuid.UUID | None = None
    purpose: str | None = Field(default=None, max_length=2000)


class ReviewBookingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=1000)


class CancelBookingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)


class RequestExtensionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requested_end_time: datetime


class ReviewExtensionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class BookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking_number: str
    asset_id: uuid.UUID
    user_id: uuid.UUID
    project_id: uuid.UUID | None = None
    start_time: datetime
    end_time: datetime
    status: str
    purpose: str | None = None
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_comment: str | None = None
    checked_in_by: uuid.UUID | None = None
    checked_in_at: datetime | None = None
    completed_at: datetime | None = None
    no_show_marked_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class BookingExtensionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    booking_id: uuid.UUID
    requested_by: uuid.UUID
    current_end_time: datetime
    requested_end_time: datetime
    status: str
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    review_comment: str | None = None
    created_at: datetime


class BookingDetailResponse(BookingResponse):
    extensions: list[BookingExtensionResponse] = Field(default_factory=list)


class BookingListResponse(BaseModel):
    items: list[BookingResponse]
    total: int
    limit: int
    offset: int


class BusyWindow(BaseModel):
    source: Literal["booking", "maintenance"]
    start_time: datetime
    end_time: datetime


class AssetAvailabilityResponse(BaseModel):
    asset_id: uuid.UUID
    is_bookable: bool
    asset_status: str
    window_start: datetime
    window_end: datetime
    busy_windows: list[BusyWindow] = Field(default_factory=list)


class BookableAssetResponse(BaseModel):
    """Minimal read-only projection of an active, bookable asset for booking selection.

    Intentionally excludes internal notes, serial numbers, purchase metadata,
    and inventory quantity fields.
    """

    id: uuid.UUID
    resource_id: uuid.UUID
    resource_name: str
    asset_tag: str
    usage_mode: str
    max_booking_duration_minutes: int | None = None
    location: str | None = None


class BookableAssetListResponse(BaseModel):
    items: list[BookableAssetResponse]
    total: int
    limit: int
    offset: int


# --- Damage Reports ---
class CreateDamageReportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: uuid.UUID
    severity: Literal["low", "medium", "high", "critical"]
    description: str = Field(min_length=1, max_length=4000)
    quantity_affected: Decimal = Field(default=Decimal(1), gt=0)
    asset_id: uuid.UUID | None = None
    allocation_id: uuid.UUID | None = None
    return_id: uuid.UUID | None = None


class UpdateDamageStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["investigating", "repairing"]


class ResolveDamagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["resolved", "written_off"]
    resolution_notes: str = Field(min_length=1, max_length=4000)
    restore_asset_if_clear: bool = False
    restored_condition: Literal["new", "good", "fair"] | None = None


class DamageReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    asset_id: uuid.UUID | None = None
    allocation_id: uuid.UUID | None = None
    return_id: uuid.UUID | None = None
    reported_by: uuid.UUID
    quantity_affected: Decimal
    severity: str
    status: str
    description: str
    reported_at: datetime
    resolved_by: uuid.UUID | None = None
    resolved_at: datetime | None = None
    resolution_notes: str | None = None
    updated_at: datetime


class DamageReportListResponse(BaseModel):
    items: list[DamageReportResponse]
    total: int
    limit: int
    offset: int


# --- Maintenance ---
class ScheduleMaintenancePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: uuid.UUID
    maintenance_type: Literal["preventive", "corrective", "calibration", "inspection"]
    description: str = Field(min_length=1, max_length=4000)
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    asset_id: uuid.UUID | None = None
    damage_report_id: uuid.UUID | None = None
    quantity_affected: Decimal = Field(default=Decimal(1), gt=0)
    assigned_to: uuid.UUID | None = None


class UpdateMaintenanceStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["in_progress", "cancelled"]


class CompleteMaintenancePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actual_start: datetime
    actual_end: datetime
    completion_notes: str = Field(min_length=1, max_length=4000)
    inspection_outcome: Literal["passed", "failed", "conditional_hold"]
    inspected_at: datetime
    inspection_notes: str | None = Field(default=None, max_length=4000)
    restored_condition: Literal["new", "good", "fair"] | None = None


class MaintenanceRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resource_id: uuid.UUID
    resource_type: str
    asset_id: uuid.UUID | None = None
    damage_report_id: uuid.UUID | None = None
    created_by: uuid.UUID
    assigned_to: uuid.UUID | None = None
    maintenance_type: str
    status: str
    quantity_affected: Decimal
    description: str
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    actual_start: datetime | None = None
    actual_end: datetime | None = None
    completion_notes: str | None = None
    inspection_outcome: str | None = None
    inspected_by: uuid.UUID | None = None
    inspected_at: datetime | None = None
    inspection_notes: str | None = None
    created_at: datetime
    updated_at: datetime


class MaintenanceListResponse(BaseModel):
    items: list[MaintenanceRecordResponse]
    total: int
    limit: int
    offset: int
