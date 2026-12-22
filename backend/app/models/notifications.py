"""In-app notification SQLAlchemy 2.x model."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Notification(Base):
    """In-app notification record (no external email/push delivery in MVP).

    Polymorphic ``(reference_type, reference_id)`` links to the originating
    domain record without sparse multi-FK columns; the future service layer
    validates that referenced records exist.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "length(btrim(notification_type)) > 0",
            name="notification_type_non_empty",
        ),
        CheckConstraint("length(btrim(title)) > 0", name="title_non_empty"),
        CheckConstraint("length(btrim(message)) > 0", name="message_non_empty"),
        CheckConstraint(
            "(reference_type IS NULL) = (reference_id IS NULL)",
            name="reference_pair_consistency",
        ),
        CheckConstraint(
            "(is_read = FALSE AND read_at IS NULL) OR (is_read = TRUE AND read_at IS NOT NULL)",
            name="read_state_consistency",
        ),
        CheckConstraint(
            "read_at IS NULL OR read_at >= created_at",
            name="read_after_created",
        ),
        Index(
            "ix_notifications_recipient_unread_created",
            "recipient_id",
            "created_at",
            postgresql_where=text("is_read = false"),
        ),
        Index("ix_notifications_recipient_created", "recipient_id", "created_at"),
        Index(
            "ix_notifications_reference",
            "reference_type",
            "reference_id",
            postgresql_where=text("reference_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    notification_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(150), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
