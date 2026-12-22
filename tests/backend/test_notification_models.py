"""Isolated metadata & DDL tests for the Notification model."""

import app.models  # noqa: F401
from app.core.database import Base
from app.models import Notification
from sqlalchemy import Boolean, CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable


def test_notification_registered_in_metadata() -> None:
    """notifications table is registered on Base.metadata."""
    assert "notifications" in Base.metadata.tables


def test_notification_columns_types_and_fk() -> None:
    """Verify UUID PK, UTC timestamps, defaults, and ON DELETE RESTRICT FK."""
    table = Base.metadata.tables["notifications"]
    pk_cols = list(table.primary_key.columns)
    assert len(pk_cols) == 1
    assert isinstance(pk_cols[0].type, PG_UUID)
    assert pk_cols[0].server_default is not None

    assert isinstance(table.c.is_read.type, Boolean)
    assert table.c.is_read.nullable is False
    assert table.c.is_read.server_default is not None

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    assert isinstance(table.c.read_at.type, DateTime)
    assert table.c.read_at.type.timezone is True
    assert table.c.read_at.nullable is True

    fks = list(table.foreign_keys)
    assert len(fks) == 1
    assert fks[0].parent.name == "recipient_id"
    assert fks[0].target_fullname == "users.id"
    assert fks[0].ondelete == "RESTRICT"

    for optional in ("reference_type", "reference_id", "read_at", "dedupe_key"):
        assert table.c[optional].nullable is True


def test_notification_constraints_unique_and_indexes() -> None:
    """Verify CHECK constraints, dedupe_key uniqueness, and partial/regular indexes."""
    table = Base.metadata.tables["notifications"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}

    assert "length(btrim(notification_type)) > 0" in (
        checks["ck_notifications_notification_type_non_empty"]
    )
    assert "length(btrim(title)) > 0" in checks["ck_notifications_title_non_empty"]
    assert "length(btrim(message)) > 0" in checks["ck_notifications_message_non_empty"]
    assert "(reference_type IS NULL) = (reference_id IS NULL)" in (
        checks["ck_notifications_reference_pair_consistency"]
    )
    assert "is_read = FALSE AND read_at IS NULL" in (
        checks["ck_notifications_read_state_consistency"]
    )
    assert "is_read = TRUE AND read_at IS NOT NULL" in (
        checks["ck_notifications_read_state_consistency"]
    )
    assert "read_at IS NULL OR read_at >= created_at" in (
        checks["ck_notifications_read_after_created"]
    )

    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["dedupe_key"] in uqs

    dialect = postgresql.dialect()
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "CREATE TABLE notifications" in ddl

    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_notifications_recipient_unread_created",
        "ix_notifications_recipient_created",
        "ix_notifications_reference",
    }
    unread_ddl = str(CreateIndex(indexes["ix_notifications_recipient_unread_created"]).compile(dialect=dialect))
    assert "is_read = false" in unread_ddl
    ref_ddl = str(CreateIndex(indexes["ix_notifications_reference"]).compile(dialect=dialect))
    assert "reference_id IS NOT NULL" in ref_ddl

    notif = Notification(
        notification_type="booking_approved",
        title="Booking Approved",
        message="Your 3D printer booking has been approved.",
    )
    assert notif.notification_type == "booking_approved"
