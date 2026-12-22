"""Onsite machine booking, extension, and audit event SQLAlchemy 2.x models."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

BOOKING_STATUSES = (
    "pending",
    "approved",
    "rejected",
    "checked_in",
    "completed",
    "no_show",
    "cancelled",
)
EXTENSION_STATUSES = ("pending", "approved", "rejected", "cancelled")
BOOKING_EVENT_TYPES = (
    "submitted",
    "approved",
    "rejected",
    "checked_in",
    "completed",
    "no_show",
    "cancelled",
    "extension_requested",
    "extension_approved",
    "extension_rejected",
)


class MachineBooking(Base):
    """Onsite time-slot booking for an individual bookable ResourceAsset.

    Bookings are strictly separate from take-away allocations and never modify
    ``resources`` inventory counters or ``resource_assets.status``.
    Requires PostgreSQL extension ``btree_gist`` for the exclusion constraint.
    """

    __tablename__ = "machine_bookings"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_machine_bookings_id_user_id"),
        CheckConstraint("end_time > start_time", name="valid_time_range"),
        CheckConstraint(
            "status IN ("
            "'pending', 'approved', 'rejected', 'checked_in', "
            "'completed', 'no_show', 'cancelled'"
            ")",
            name="valid_status",
        ),
        CheckConstraint(
            "reviewed_by IS NULL OR reviewed_by <> user_id",
            name="no_self_approval",
        ),
        CheckConstraint(
            "status <> 'checked_in' OR (checked_in_at IS NOT NULL AND checked_in_by IS NOT NULL)",
            name="checked_in_requires_actor_and_timestamp",
        ),
        ExcludeConstraint(
            ("asset_id", "="),
            (text("tstzrange(start_time, end_time, '[)')"), "&&"),
            name="excl_no_overlapping_active_bookings",
            using="gist",
            where=text("status IN ('approved', 'checked_in')"),
        ),
        Index(
            "uq_pending_user_asset_slot",
            "user_id",
            "asset_id",
            "start_time",
            "end_time",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_machine_bookings_asset_status_start", "asset_id", "status", "start_time"),
        Index("ix_machine_bookings_user_status", "user_id", "status"),
        Index("ix_machine_bookings_project_id", "project_id"),
        Index(
            "ix_machine_bookings_approved_start",
            "start_time",
            postgresql_where=text("status = 'approved'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    booking_number: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("resource_assets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True,
    )
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_in_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    no_show_marked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    extensions: Mapped[list["BookingExtension"]] = relationship(
        back_populates="booking",
        foreign_keys="BookingExtension.booking_id",
        primaryjoin="MachineBooking.id == BookingExtension.booking_id",
        passive_deletes=True,
        overlaps="booking",
    )
    events: Mapped[list["BookingEvent"]] = relationship(
        back_populates="booking",
        passive_deletes=True,
    )


class BookingExtension(Base):
    """Owner-submitted request to extend an existing machine booking."""

    __tablename__ = "booking_extensions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["booking_id", "requested_by"],
            ["machine_bookings.id", "machine_bookings.user_id"],
            name="fk_booking_extensions_booking_requester",
            ondelete="RESTRICT",
        ),
        CheckConstraint("requested_end_time > current_end_time", name="valid_extension_range"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "reviewed_by IS NULL OR reviewed_by <> requested_by",
            name="no_self_approval",
        ),
        Index(
            "uq_pending_booking_extension",
            "booking_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_booking_extensions_booking_status", "booking_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    booking_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    current_end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    booking: Mapped["MachineBooking"] = relationship(
        back_populates="extensions",
        foreign_keys=[booking_id],
        primaryjoin="BookingExtension.booking_id == MachineBooking.id",
        overlaps="extensions",
    )


class BookingEvent(Base):
    """Append-only booking audit trail including check-in and no-show events."""

    __tablename__ = "booking_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'submitted', 'approved', 'rejected', 'checked_in', 'completed', "
            "'no_show', 'cancelled', 'extension_requested', 'extension_approved', "
            "'extension_rejected'"
            ")",
            name="valid_event_type",
        ),
        Index("ix_booking_events_booking_created_at", "booking_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    booking_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("machine_bookings.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(25), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(25), nullable=True)
    metadata_: Mapped[dict[str, object]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    booking: Mapped["MachineBooking"] = relationship(back_populates="events")
