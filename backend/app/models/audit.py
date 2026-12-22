"""Append-only operational and security audit log SQLAlchemy 2.x model."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuditLog(Base):
    """Append-only cross-cutting audit log for administrative and domain events.

    ``before_data``, ``after_data``, and ``metadata`` must never contain secrets,
    password hashes, tokens, or unnecessary personal data; future service logic
    must serialize payloads through an explicit allowlist.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint("length(btrim(action)) > 0", name="action_non_empty"),
        CheckConstraint("length(btrim(entity_type)) > 0", name="entity_type_non_empty"),
        CheckConstraint(
            "(before_data IS NULL OR jsonb_typeof(before_data) = 'object') "
            "AND (after_data IS NULL OR jsonb_typeof(after_data) = 'object') "
            "AND jsonb_typeof(metadata) = 'object'",
            name="json_objects_only",
        ),
        Index(
            "ix_audit_logs_entity_created",
            "entity_type",
            "entity_id",
            "created_at",
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        Index("ix_audit_logs_actor_created", "actor_id", "created_at"),
        Index("ix_audit_logs_action_created", "action", "created_at"),
        Index(
            "ix_audit_logs_correlation_id",
            "correlation_id",
            postgresql_where=text("correlation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    before_data: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
    after_data: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
    )
    metadata_: Mapped[dict[str, object]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
