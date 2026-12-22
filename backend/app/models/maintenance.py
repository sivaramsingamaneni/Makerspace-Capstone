"""Damage report and maintenance record SQLAlchemy 2.x models."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

DAMAGE_SEVERITIES = ("low", "medium", "high", "critical")
DAMAGE_STATUSES = ("open", "investigating", "repairing", "resolved", "written_off")
MAINTENANCE_TYPES = ("preventive", "corrective", "calibration", "inspection")
MAINTENANCE_STATUSES = ("planned", "in_progress", "completed", "cancelled")
INSPECTION_OUTCOMES = ("passed", "failed", "conditional_hold")


class DamageReport(Base):
    """Historical record of reported damage affecting a resource or serialized asset.

    Inventory counter adjustments and asset status changes are performed by the
    service layer transactionally alongside ``InventoryMovement`` records.
    Where ``asset_id`` is nullable, the service layer must also verify that any
    linked ``allocation_id`` / ``return_id`` matches the reported ``asset_id``
    (and that ``return.allocation_id == allocation_id`` when both are provided).
    """

    __tablename__ = "damage_reports"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "resource_id",
            "resource_type",
            name="uq_damage_reports_id_res_type",
        ),
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_damage_reports_resource_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["asset_id", "resource_id"],
            ["resource_assets.id", "resource_assets.resource_id"],
            name="fk_damage_reports_asset_resource",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["allocation_id", "resource_id", "resource_type"],
            [
                "resource_allocations.id",
                "resource_allocations.resource_id",
                "resource_allocations.resource_type",
            ],
            name="fk_damage_reports_allocation_res_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["return_id", "resource_id", "resource_type"],
            [
                "resource_returns.id",
                "resource_returns.resource_id",
                "resource_returns.resource_type",
            ],
            name="fk_damage_reports_return_res_type",
            ondelete="RESTRICT",
        ),
        CheckConstraint("quantity_affected > 0", name="quantity_affected_positive"),
        CheckConstraint(
            "resource_type <> 'consumable' OR asset_id IS NULL",
            name="consumable_no_serialized_asset",
        ),
        CheckConstraint(
            "asset_id IS NULL OR quantity_affected = 1",
            name="serialized_asset_qty_one",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR quantity_affected = trunc(quantity_affected)",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="valid_severity",
        ),
        CheckConstraint(
            "status IN ('open', 'investigating', 'repairing', 'resolved', 'written_off')",
            name="valid_status",
        ),
        CheckConstraint("length(btrim(description)) > 0", name="description_non_empty"),
        CheckConstraint(
            "status NOT IN ('resolved', 'written_off') OR ("
            "resolved_at IS NOT NULL "
            "AND resolved_by IS NOT NULL "
            "AND resolution_notes IS NOT NULL "
            "AND length(btrim(resolution_notes)) > 0"
            ")",
            name="resolved_requires_details",
        ),
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= reported_at",
            name="resolved_after_reported",
        ),
        Index("ix_damage_reports_resource_status", "resource_id", "status"),
        Index(
            "ix_damage_reports_asset_status",
            "asset_id",
            "status",
            postgresql_where=text("asset_id IS NOT NULL"),
        ),
        Index("ix_damage_reports_status_reported_at", "status", "reported_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    allocation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    return_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reported_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    quantity_affected: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(1),
        server_default=text("1"),
    )
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="open",
        server_default=text("'open'"),
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    maintenance_records: Mapped[list["MaintenanceRecord"]] = relationship(
        back_populates="damage_report",
        passive_deletes=True,
    )


class MaintenanceRecord(Base):
    """Maintenance activity record requiring post-maintenance inspection on completion.

    Completing maintenance must NOT automatically restore an asset to ``available``;
    the service layer checks ``inspection_outcome = 'passed'`` and coordinates
    asset status and ``InventoryMovement`` records in a single transaction.
    """

    __tablename__ = "maintenance_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_maintenance_records_resource_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["asset_id", "resource_id"],
            ["resource_assets.id", "resource_assets.resource_id"],
            name="fk_maintenance_records_asset_resource",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["damage_report_id", "resource_id", "resource_type"],
            [
                "damage_reports.id",
                "damage_reports.resource_id",
                "damage_reports.resource_type",
            ],
            name="fk_maintenance_records_damage_report_res_type",
            ondelete="RESTRICT",
        ),
        CheckConstraint("quantity_affected > 0", name="quantity_affected_positive"),
        CheckConstraint(
            "resource_type <> 'consumable' OR asset_id IS NULL",
            name="consumable_no_serialized_asset",
        ),
        CheckConstraint(
            "asset_id IS NULL OR quantity_affected = 1",
            name="serialized_asset_qty_one",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR quantity_affected = trunc(quantity_affected)",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint(
            "maintenance_type IN ('preventive', 'corrective', 'calibration', 'inspection')",
            name="valid_maintenance_type",
        ),
        CheckConstraint(
            "status IN ('planned', 'in_progress', 'completed', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "inspection_outcome IS NULL "
            "OR inspection_outcome IN ('passed', 'failed', 'conditional_hold')",
            name="valid_inspection_outcome",
        ),
        CheckConstraint("length(btrim(description)) > 0", name="description_non_empty"),
        CheckConstraint(
            "scheduled_end IS NULL OR scheduled_start IS NULL OR scheduled_end > scheduled_start",
            name="valid_scheduled_window",
        ),
        CheckConstraint(
            "actual_end IS NULL OR actual_start IS NULL OR actual_end >= actual_start",
            name="valid_actual_window",
        ),
        CheckConstraint(
            "status NOT IN ('planned', 'in_progress') "
            "OR asset_id IS NULL "
            "OR (scheduled_start IS NOT NULL AND scheduled_end IS NOT NULL)",
            name="active_asset_maintenance_requires_schedule",
        ),
        CheckConstraint(
            "status <> 'completed' OR ("
            "actual_start IS NOT NULL "
            "AND actual_end IS NOT NULL "
            "AND completion_notes IS NOT NULL "
            "AND length(btrim(completion_notes)) > 0 "
            "AND inspection_outcome IS NOT NULL "
            "AND inspected_by IS NOT NULL "
            "AND inspected_at IS NOT NULL"
            ")",
            name="completed_requires_details",
        ),
        CheckConstraint(
            "(inspection_outcome IS NULL AND inspected_by IS NULL AND inspected_at IS NULL) "
            "OR ("
            "inspection_outcome IS NOT NULL "
            "AND inspected_by IS NOT NULL "
            "AND inspected_at IS NOT NULL"
            ")",
            name="inspection_details_consistent",
        ),
        CheckConstraint(
            "inspected_at IS NULL OR actual_end IS NULL OR inspected_at >= actual_end",
            name="inspection_after_actual_end",
        ),
        Index(
            "ix_maintenance_records_asset_status_schedule",
            "asset_id",
            "status",
            "scheduled_start",
            "scheduled_end",
            postgresql_where=text("asset_id IS NOT NULL"),
        ),
        Index("ix_maintenance_records_resource_status", "resource_id", "status"),
        Index(
            "ix_maintenance_records_assigned_status",
            "assigned_to",
            "status",
            postgresql_where=text("assigned_to IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    damage_report_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    inspected_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    maintenance_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="planned",
        server_default=text("'planned'"),
    )
    quantity_affected: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(1),
        server_default=text("1"),
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    scheduled_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    scheduled_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completion_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    inspection_outcome: Mapped[str | None] = mapped_column(String(25), nullable=True)
    inspection_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    damage_report: Mapped["DamageReport | None"] = relationship(
        back_populates="maintenance_records",
    )
