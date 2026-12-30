"""Catalog, resource inventory summary, and serialized asset SQLAlchemy 2.x models."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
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

RESOURCE_TYPES = ("asset", "reusable_tool", "consumable")
MAX_BOOKING_DURATION_MINUTES = 2**31 - 1
USAGE_MODES = ("take_away", "onsite_only", "both")
ASSET_STATUSES = (
    "available",
    "reserved",
    "allocated",
    "maintenance",
    "damaged",
    "lost",
    "retired",
)
ASSET_CONDITIONS = ("new", "good", "fair", "damaged", "unusable")


class Category(Base):
    """Hierarchical resource category."""

    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="no_self_parent"),
        Index("ix_categories_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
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

    parent: Mapped["Category | None"] = relationship(
        remote_side=[id],
        back_populates="children",
    )
    children: Mapped[list["Category"]] = relationship(
        back_populates="parent",
        passive_deletes=True,
    )
    resources: Mapped[list["Resource"]] = relationship(
        back_populates="category",
        passive_deletes=True,
    )


class Resource(Base):
    """Resource catalog entry holding authoritative aggregate inventory counters.

    Reservation semantics:
    - Normal take-away request approval reserves quantities at the Resource level
      by incrementing ``reserved_qty`` without requiring a specific ResourceAsset.
    - At checkout (allocation), individual assets may be assigned; checkout
      decreases ``reserved_qty`` and increases ``allocated_qty`` while moving
      assigned serialized assets to ``status = 'allocated'``.
    - ``resource_assets.status = 'reserved'`` is used only for explicitly held
      physical units.
    - Onsite bookings do not modify inventory counters or asset status.
    """

    __tablename__ = "resources"
    __table_args__ = (
        UniqueConstraint("id", "resource_type", name="uq_resources_id_resource_type"),
        UniqueConstraint(
            "id",
            "resource_type",
            "usage_mode",
            name="uq_resources_id_type_usage",
        ),
        CheckConstraint(
            "resource_type IN ('asset', 'reusable_tool', 'consumable')",
            name="valid_resource_type",
        ),
        CheckConstraint(
            "usage_mode IN ('take_away', 'onsite_only', 'both')",
            name="valid_usage_mode",
        ),
        CheckConstraint("on_hand_qty >= 0", name="on_hand_qty_non_negative"),
        CheckConstraint("reserved_qty >= 0", name="reserved_qty_non_negative"),
        CheckConstraint("allocated_qty >= 0", name="allocated_qty_non_negative"),
        CheckConstraint("unavailable_qty >= 0", name="unavailable_qty_non_negative"),
        CheckConstraint("low_stock_threshold >= 0", name="low_stock_threshold_non_negative"),
        CheckConstraint(
            "inventory_revision >= 0",
            name="inventory_revision_non_negative",
        ),
        CheckConstraint(
            "reserved_qty + unavailable_qty <= on_hand_qty",
            name="reserved_plus_unavailable_le_on_hand",
        ),
        CheckConstraint(
            "resource_type <> 'consumable' OR usage_mode = 'take_away'",
            name="consumable_take_away_only",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR ("
            "on_hand_qty = trunc(on_hand_qty) "
            "AND reserved_qty = trunc(reserved_qty) "
            "AND allocated_qty = trunc(allocated_qty) "
            "AND unavailable_qty = trunc(unavailable_qty) "
            "AND low_stock_threshold = trunc(low_stock_threshold)"
            ")",
            name="non_consumable_integer_qty",
        ),
        Index("ix_resources_category_id", "category_id"),
        Index("ix_resources_type_usage_active", "resource_type", "usage_mode", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    usage_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="take_away",
        server_default=text("'take_away'"),
    )
    unit_of_measure: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="unit",
        server_default=text("'unit'"),
    )
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    on_hand_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    reserved_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    allocated_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    unavailable_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    low_stock_threshold: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    inventory_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    requires_approval: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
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

    category: Mapped["Category"] = relationship(back_populates="resources")
    assets: Mapped[list["ResourceAsset"]] = relationship(
        back_populates="resource",
        foreign_keys="ResourceAsset.resource_id",
        primaryjoin="Resource.id == ResourceAsset.resource_id",
        passive_deletes=True,
        overlaps="resource",
    )


class ResourceAsset(Base):
    """Individually tracked physical unit of an asset or serialized reusable tool.

    ``status = 'reserved'`` is only for explicitly held physical units. Onsite
    bookings do not change ``status`` or parent ``resources`` counters.
    """

    __tablename__ = "resource_assets"
    __table_args__ = (
        UniqueConstraint("id", "resource_id", name="uq_resource_assets_id_resource_id"),
        ForeignKeyConstraint(
            ["resource_id", "resource_type", "usage_mode"],
            ["resources.id", "resources.resource_type", "resources.usage_mode"],
            name="fk_resource_assets_resource_id_type_usage_resources",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "resource_type IN ('asset', 'reusable_tool')",
            name="serialized_resource_type_only",
        ),
        CheckConstraint(
            "NOT is_bookable OR usage_mode IN ('onsite_only', 'both')",
            name="bookable_requires_onsite_usage_mode",
        ),
        CheckConstraint(
            "is_bookable OR max_booking_duration_minutes IS NULL",
            name="non_bookable_no_max_duration",
        ),
        CheckConstraint(
            "status IN ("
            "'available', 'reserved', 'allocated', 'maintenance', 'damaged', 'lost', 'retired'"
            ")",
            name="valid_status",
        ),
        CheckConstraint(
            "condition IN ('new', 'good', 'fair', 'damaged', 'unusable')",
            name="valid_condition",
        ),
        CheckConstraint(
            "max_booking_duration_minutes IS NULL OR max_booking_duration_minutes > 0",
            name="positive_max_booking_duration",
        ),
        Index(
            "ix_resource_assets_resource_status_bookable",
            "resource_id",
            "status",
            "is_bookable",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="asset",
        server_default=text("'asset'"),
    )
    usage_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="take_away",
        server_default=text("'take_away'"),
    )
    asset_tag: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    serial_number: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="available",
        server_default=text("'available'"),
    )
    condition: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="good",
        server_default=text("'good'"),
    )
    is_bookable: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    max_booking_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    purchased_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    resource: Mapped["Resource"] = relationship(
        back_populates="assets",
        foreign_keys=[resource_id],
        primaryjoin="ResourceAsset.resource_id == Resource.id",
        overlaps="assets",
    )
