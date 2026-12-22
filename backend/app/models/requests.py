"""Resource request, review, allocation, and return SQLAlchemy 2.x models."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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

REQUEST_STATUSES = (
    "draft",
    "submitted",
    "under_review",
    "partially_approved",
    "approved",
    "rejected",
    "partially_allocated",
    "allocated",
    "partially_returned",
    "expired",
    "closed",
    "cancelled",
)
REQUEST_ITEM_STATUSES = (
    "pending",
    "approved",
    "partially_approved",
    "rejected",
    "partially_allocated",
    "allocated",
    "expired",
    "cancelled",
)
REVIEW_DECISIONS = ("approved", "partially_approved", "rejected", "changes_requested")
ALLOCATION_SOURCES = ("request", "direct_staff")
ALLOCATION_STATUSES = ("active", "partially_returned", "returned", "consumed", "lost")
RETURN_CONDITIONS = ("good", "damaged", "needs_maintenance", "lost", "unused_consumable")


class ResourceRequest(Base):
    """Take-away resource request header submitted by a user."""

    __tablename__ = "resource_requests"
    __table_args__ = (
        UniqueConstraint("id", "requester_id", name="uq_resource_requests_id_requester_id"),
        CheckConstraint(
            "status IN ("
            "'draft', 'submitted', 'under_review', 'partially_approved', 'approved', "
            "'rejected', 'partially_allocated', 'allocated', 'partially_returned', "
            "'expired', 'closed', 'cancelled'"
            ")",
            name="valid_status",
        ),
        CheckConstraint(
            "needed_until IS NULL OR needed_from IS NULL OR needed_until >= needed_from",
            name="valid_needed_window",
        ),
        Index("ix_resource_requests_requester_status", "requester_id", "status"),
        Index("ix_resource_requests_status_created_at", "status", "created_at"),
        Index("ix_resource_requests_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    request_number: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    requester_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="draft",
        server_default=text("'draft'"),
    )
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    needed_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    needed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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

    items: Mapped[list["ResourceRequestItem"]] = relationship(
        back_populates="request",
        foreign_keys="ResourceRequestItem.request_id",
        primaryjoin="ResourceRequest.id == ResourceRequestItem.request_id",
        passive_deletes=True,
        overlaps="request",
    )
    reviews: Mapped[list["RequestReview"]] = relationship(
        back_populates="request",
        foreign_keys="RequestReview.request_id",
        primaryjoin="ResourceRequest.id == RequestReview.request_id",
        passive_deletes=True,
        overlaps="request",
    )


class ResourceRequestItem(Base):
    """Requested resource line item using pool-level reservation semantics."""

    __tablename__ = "resource_request_items"
    __table_args__ = (
        UniqueConstraint("request_id", "resource_id", name="uq_request_items_request_resource"),
        UniqueConstraint("id", "request_id", name="uq_request_items_id_request_id"),
        UniqueConstraint(
            "id",
            "resource_id",
            "resource_type",
            "requester_id",
            name="uq_request_items_id_res_type_requester",
        ),
        ForeignKeyConstraint(
            ["request_id", "requester_id"],
            ["resource_requests.id", "resource_requests.requester_id"],
            name="fk_request_items_request_requester",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_request_items_resource_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["resource_id", "resource_type", "usage_mode"],
            ["resources.id", "resources.resource_type", "resources.usage_mode"],
            name="fk_request_items_resource_type_usage",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "usage_mode IN ('take_away', 'both')",
            name="take_away_usage_mode_only",
        ),
        CheckConstraint("requested_qty > 0", name="requested_qty_positive"),
        CheckConstraint("approved_qty >= 0", name="approved_qty_non_negative"),
        CheckConstraint("allocated_qty >= 0", name="allocated_qty_non_negative"),
        CheckConstraint("released_qty >= 0", name="released_qty_non_negative"),
        CheckConstraint("approved_qty <= requested_qty", name="approved_le_requested"),
        CheckConstraint(
            "allocated_qty + released_qty <= approved_qty",
            name="allocated_plus_released_le_approved",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR ("
            "requested_qty = trunc(requested_qty) "
            "AND approved_qty = trunc(approved_qty) "
            "AND allocated_qty = trunc(allocated_qty) "
            "AND released_qty = trunc(released_qty)"
            ")",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint(
            "status IN ("
            "'pending', 'approved', 'partially_approved', 'rejected', "
            "'partially_allocated', 'allocated', 'expired', 'cancelled'"
            ")",
            name="valid_status",
        ),
        Index("ix_resource_request_items_resource_status", "resource_id", "status"),
        Index(
            "ix_resource_request_items_active_expiry",
            "reservation_expires_at",
            postgresql_where=text(
                "status IN ('approved', 'partially_approved', 'partially_allocated') "
                "AND reservation_expires_at IS NOT NULL"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    usage_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="take_away",
        server_default=text("'take_away'"),
    )
    requested_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    approved_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(0),
        server_default=text("0"),
    )
    allocated_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(0),
        server_default=text("0"),
    )
    released_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(0),
        server_default=text("0"),
    )
    reservation_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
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

    request: Mapped["ResourceRequest"] = relationship(
        back_populates="items",
        foreign_keys=[request_id],
        primaryjoin="ResourceRequestItem.request_id == ResourceRequest.id",
        overlaps="items",
    )


class RequestReview(Base):
    """Append-only review and approval decision history (self-review disallowed)."""

    __tablename__ = "request_reviews"
    __table_args__ = (
        ForeignKeyConstraint(
            ["request_id", "requester_id"],
            ["resource_requests.id", "resource_requests.requester_id"],
            name="fk_request_reviews_request_requester",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["request_item_id", "request_id"],
            ["resource_request_items.id", "resource_request_items.request_id"],
            name="fk_request_reviews_item_request",
            ondelete="RESTRICT",
        ),
        CheckConstraint("reviewer_id <> requester_id", name="no_self_review"),
        CheckConstraint(
            "decision IN ('approved', 'partially_approved', 'rejected', 'changes_requested')",
            name="valid_decision",
        ),
        CheckConstraint(
            "approved_qty IS NULL OR approved_qty >= 0",
            name="approved_qty_non_negative",
        ),
        Index("ix_request_reviews_request_created", "request_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(25), nullable=False)
    approved_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    request: Mapped["ResourceRequest"] = relationship(
        back_populates="reviews",
        foreign_keys=[request_id],
        primaryjoin="RequestReview.request_id == ResourceRequest.id",
        overlaps="reviews",
    )


class ResourceAllocation(Base):
    """Checkout/issue record supporting request-backed and direct staff allocations.

    Serialized allocations (``asset_id IS NOT NULL``) represent exactly one physical
    unit per row. Take-away allocations cannot reference ``onsite_only`` resources.
    For request-backed allocations, the service layer must ensure
    ``allocation.project_id == resource_request.project_id``; direct staff
    allocations must validate ``project_id`` independently.
    """

    __tablename__ = "resource_allocations"
    __table_args__ = (
        UniqueConstraint("id", "resource_id", "resource_type", name="uq_allocations_id_res_type"),
        UniqueConstraint("id", "asset_id", name="uq_allocations_id_asset_id"),
        ForeignKeyConstraint(
            ["request_item_id", "resource_id", "resource_type", "allocated_to"],
            [
                "resource_request_items.id",
                "resource_request_items.resource_id",
                "resource_request_items.resource_type",
                "resource_request_items.requester_id",
            ],
            name="fk_allocations_request_item_res_type_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["resource_id", "resource_type"],
            ["resources.id", "resources.resource_type"],
            name="fk_allocations_resource_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["resource_id", "resource_type", "usage_mode"],
            ["resources.id", "resources.resource_type", "resources.usage_mode"],
            name="fk_allocations_resource_type_usage",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["asset_id", "resource_id"],
            ["resource_assets.id", "resource_assets.resource_id"],
            name="fk_allocations_asset_resource",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "usage_mode IN ('take_away', 'both')",
            name="take_away_usage_mode_only",
        ),
        CheckConstraint(
            "asset_id IS NULL OR allocated_qty = 1",
            name="serialized_asset_qty_one",
        ),
        CheckConstraint(
            "allocation_source IN ('request', 'direct_staff')",
            name="valid_allocation_source",
        ),
        CheckConstraint(
            "(allocation_source = 'request' AND request_item_id IS NOT NULL) "
            "OR (allocation_source = 'direct_staff' AND request_item_id IS NULL)",
            name="source_matches_request_item",
        ),
        CheckConstraint(
            "allocation_source <> 'direct_staff' "
            "OR (notes IS NOT NULL AND length(btrim(notes)) > 0)",
            name="direct_staff_requires_reason",
        ),
        CheckConstraint("allocated_qty > 0", name="allocated_qty_positive"),
        CheckConstraint("returned_qty >= 0", name="returned_qty_non_negative"),
        CheckConstraint("lost_qty >= 0", name="lost_qty_non_negative"),
        CheckConstraint(
            "returned_qty + lost_qty <= allocated_qty",
            name="returned_plus_lost_le_allocated",
        ),
        CheckConstraint(
            "resource_type <> 'consumable' OR asset_id IS NULL",
            name="consumable_no_serialized_asset",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR ("
            "allocated_qty = trunc(allocated_qty) "
            "AND returned_qty = trunc(returned_qty) "
            "AND lost_qty = trunc(lost_qty)"
            ")",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint(
            "status IN ('active', 'partially_returned', 'returned', 'consumed', 'lost')",
            name="valid_status",
        ),
        Index(
            "uq_active_asset_allocation",
            "asset_id",
            unique=True,
            postgresql_where=text(
                "asset_id IS NOT NULL AND status IN ('active', 'partially_returned')"
            ),
        ),
        Index("ix_resource_allocations_allocated_to_status", "allocated_to", "status"),
        Index("ix_resource_allocations_resource_status", "resource_id", "status"),
        Index("ix_resource_allocations_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    allocation_source: Mapped[str] = mapped_column(String(20), nullable=False)
    request_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True,
    )
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    usage_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="take_away",
        server_default=text("'take_away'"),
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    allocated_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    allocated_to: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    allocated_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    returned_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(0),
        server_default=text("0"),
    )
    lost_qty: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        default=Decimal(0),
        server_default=text("0"),
    )
    status: Mapped[str] = mapped_column(
        String(25),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    allocated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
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

    returns: Mapped[list["ResourceReturn"]] = relationship(
        back_populates="allocation",
        foreign_keys="ResourceReturn.allocation_id",
        primaryjoin="ResourceAllocation.id == ResourceReturn.allocation_id",
        passive_deletes=True,
        overlaps="allocation",
    )


class ResourceReturn(Base):
    """Partial or full return record supporting verified unused consumable returns.

    Notes on service-layer invariants:
    - PostgreSQL ``MATCH SIMPLE`` skips ``fk_returns_allocation_asset`` when
      ``asset_id IS NULL``; the return service must reject asset-less returns
      for serialized allocations.
    - When ``return_condition = 'lost'``, the service layer must increment
      ``resource_allocations.lost_qty`` (not ``returned_qty``) and must not
      restore ``resources.on_hand_qty``.
    """

    __tablename__ = "resource_returns"
    __table_args__ = (
        UniqueConstraint("id", "resource_id", "resource_type", name="uq_returns_id_res_type"),
        ForeignKeyConstraint(
            ["allocation_id", "resource_id", "resource_type"],
            [
                "resource_allocations.id",
                "resource_allocations.resource_id",
                "resource_allocations.resource_type",
            ],
            name="fk_returns_allocation_res_type",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["allocation_id", "asset_id"],
            ["resource_allocations.id", "resource_allocations.asset_id"],
            name="fk_returns_allocation_asset",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["asset_id", "resource_id"],
            ["resource_assets.id", "resource_assets.resource_id"],
            name="fk_returns_asset_resource",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "asset_id IS NULL OR returned_qty = 1",
            name="serialized_asset_qty_one",
        ),
        CheckConstraint("returned_qty > 0", name="returned_qty_positive"),
        CheckConstraint(
            "return_condition IN ("
            "'good', 'damaged', 'needs_maintenance', 'lost', 'unused_consumable'"
            ")",
            name="valid_return_condition",
        ),
        CheckConstraint(
            "resource_type <> 'consumable' OR asset_id IS NULL",
            name="consumable_no_serialized_asset",
        ),
        CheckConstraint(
            "resource_type = 'consumable' OR returned_qty = trunc(returned_qty)",
            name="non_consumable_integer_qty",
        ),
        CheckConstraint(
            "resource_type <> 'consumable' OR return_condition = 'unused_consumable'",
            name="consumable_unused_return_only",
        ),
        CheckConstraint(
            "return_condition <> 'unused_consumable' OR ("
            "resource_type = 'consumable' "
            "AND verified_unopened = TRUE "
            "AND verified_by IS NOT NULL "
            "AND verified_at IS NOT NULL"
            ")",
            name="unused_consumable_requires_verification",
        ),
        Index("ix_resource_returns_allocation_returned_at", "allocation_id", "returned_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    allocation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(20), nullable=False)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    received_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    returned_qty: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    return_condition: Mapped[str] = mapped_column(String(25), nullable=False)
    verified_unopened: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    returned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    allocation: Mapped["ResourceAllocation"] = relationship(
        back_populates="returns",
        foreign_keys=[allocation_id],
        primaryjoin="ResourceReturn.allocation_id == ResourceAllocation.id",
        overlaps="returns",
    )
