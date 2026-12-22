"""Append-only inventory movement ledger SQLAlchemy 2.x model."""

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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

MOVEMENT_TYPES = (
    "stock_receipt",
    "pool_reservation",
    "reservation_release",
    "checkout_allocation",
    "physical_return",
    "consumable_issue",
    "consumable_adjustment",
    "damage_mark_unavailable",
    "maintenance_start",
    "maintenance_complete",
    "loss_write_off",
    "retirement_disposal",
    "admin_correction",
)


class InventoryMovement(Base):
    """Append-only audit ledger recording every inventory counter change.

    ``resources`` remains the single source of truth for current operational
    quantities. Each row captures the movement magnitude, exact before/after
    counter snapshots, actor, non-empty reason, optional originating reference,
    and optional idempotency key. Onsite bookings do not write ledger entries.
    """

    __tablename__ = "inventory_movements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_inventory_movements_resource_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["asset_id", "resource_id"],
            ["resource_assets.id", "resource_assets.resource_id"],
            name="fk_inventory_movements_asset_resource",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "movement_type IN ("
            "'stock_receipt', 'pool_reservation', 'reservation_release', "
            "'checkout_allocation', 'physical_return', 'consumable_issue', "
            "'consumable_adjustment', 'damage_mark_unavailable', 'maintenance_start', "
            "'maintenance_complete', 'loss_write_off', 'retirement_disposal', "
            "'admin_correction'"
            ")",
            name="valid_movement_type",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "movement_type NOT IN ('consumable_issue', 'consumable_adjustment') "
            "OR resource_type = 'consumable'",
            name="consumable_movement_requires_consumable_type",
        ),
        CheckConstraint(
            "resource_type <> 'consumable' OR asset_id IS NULL",
            name="consumable_no_serialized_asset",
        ),
        CheckConstraint(
            "asset_id IS NULL OR quantity = 1",
            name="serialized_asset_qty_one",
        ),
        CheckConstraint("on_hand_before >= 0 AND on_hand_after >= 0", name="on_hand_non_negative"),
        CheckConstraint(
            "reserved_before >= 0 AND reserved_after >= 0",
            name="reserved_non_negative",
        ),
        CheckConstraint(
            "allocated_before >= 0 AND allocated_after >= 0",
            name="allocated_non_negative",
        ),
        CheckConstraint(
            "unavailable_before >= 0 AND unavailable_after >= 0",
            name="unavailable_non_negative",
        ),
        CheckConstraint(
            "reserved_before + unavailable_before <= on_hand_before "
            "AND reserved_after + unavailable_after <= on_hand_after",
            name="snapshot_reserved_plus_unavailable_le_on_hand",
        ),
        CheckConstraint(
            "on_hand_after <> on_hand_before "
            "OR reserved_after <> reserved_before "
            "OR allocated_after <> allocated_before "
            "OR unavailable_after <> unavailable_before",
            name="at_least_one_counter_changed",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR ("
            "quantity = trunc(quantity) "
            "AND on_hand_before = trunc(on_hand_before) "
            "AND on_hand_after = trunc(on_hand_after) "
            "AND reserved_before = trunc(reserved_before) "
            "AND reserved_after = trunc(reserved_after) "
            "AND allocated_before = trunc(allocated_before) "
            "AND allocated_after = trunc(allocated_after) "
            "AND unavailable_before = trunc(unavailable_before) "
            "AND unavailable_after = trunc(unavailable_after)"
            ")",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint("length(btrim(reason)) > 0", name="reason_non_empty"),
        CheckConstraint(
            "(reference_type IS NULL) = (reference_id IS NULL)",
            name="reference_pair_consistency",
        ),
        Index("ix_inventory_movements_resource_created_at", "resource_id", "created_at"),
        Index(
            "ix_inventory_movements_asset_created_at",
            "asset_id",
            "created_at",
            postgresql_where=text("asset_id IS NOT NULL"),
        ),
        Index(
            "ix_inventory_movements_reference",
            "reference_type",
            "reference_id",
            postgresql_where=text("reference_id IS NOT NULL"),
        ),
        Index("ix_inventory_movements_movement_type", "movement_type"),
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
    movement_type: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)

    on_hand_before: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    on_hand_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    reserved_before: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    reserved_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    allocated_before: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    allocated_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unavailable_before: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    unavailable_after: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)

    actor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
