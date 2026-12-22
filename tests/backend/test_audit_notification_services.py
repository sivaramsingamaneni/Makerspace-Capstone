"""Unit tests for the minimal F1 audit log and notification helpers."""

import uuid
from unittest.mock import MagicMock

import pytest
from app.models.audit import AuditLog
from app.models.notifications import Notification
from app.services import emit_notification, record_audit_log
from sqlalchemy.exc import OperationalError


def test_audit_log_nullable_jsonb_uses_none_as_null() -> None:
    """AuditLog.before_data and after_data serialize Python None as SQL NULL."""
    table = AuditLog.__table__
    assert table.c.before_data.type.none_as_null is True
    assert table.c.after_data.type.none_as_null is True
    assert table.c.metadata.type.none_as_null is False


def test_record_audit_log_constructs_and_adds_without_commit() -> None:
    """record_audit_log adds AuditLog to session and never commits independently."""
    session = MagicMock()
    actor_id = uuid.uuid4()
    entity_id = uuid.uuid4()

    entry = record_audit_log(
        session,
        actor_id=actor_id,
        action="request.approved",
        entity_type="resource_request",
        entity_id=entity_id,
        before_data={"status": "submitted"},
        after_data={"status": "approved"},
        metadata={"source": "unit_test"},
        reason="Approved for build",
        correlation_id="corr-123",
        idempotency_key="idem-123",
    )

    assert isinstance(entry, AuditLog)
    assert entry.actor_id == actor_id
    assert entry.action == "request.approved"
    assert entry.entity_type == "resource_request"
    assert entry.entity_id == entity_id
    assert entry.before_data == {"status": "submitted"}
    assert entry.after_data == {"status": "approved"}
    assert entry.metadata_ == {"source": "unit_test"}
    assert entry.reason == "Approved for build"
    assert entry.correlation_id == "corr-123"
    assert entry.idempotency_key == "idem-123"
    session.add.assert_called_once_with(entry)
    session.commit.assert_not_called()
    session.flush.assert_not_called()


def test_record_audit_log_defaults_optional_fields() -> None:
    """record_audit_log leaves optional fields None and defaults metadata_ to {}."""
    session = MagicMock()
    actor_id = uuid.uuid4()

    entry = record_audit_log(
        session,
        actor_id=actor_id,
        action="auth.login",
        entity_type="session",
    )

    assert entry.entity_id is None
    assert entry.before_data is None
    assert entry.after_data is None
    assert entry.metadata_ == {}
    assert entry.reason is None
    assert entry.correlation_id is None
    assert entry.idempotency_key is None
    session.add.assert_called_once_with(entry)
    session.commit.assert_not_called()


def test_record_audit_log_propagates_session_errors() -> None:
    """Database/session exceptions from record_audit_log are never swallowed."""
    session = MagicMock()
    session.add.side_effect = OperationalError("stmt", {}, Exception("db down"))

    with pytest.raises(OperationalError):
        record_audit_log(
            session,
            actor_id=uuid.uuid4(),
            action="test.fail",
            entity_type="resource",
        )


def test_emit_notification_constructs_and_adds_without_commit() -> None:
    """emit_notification adds Notification to session and never commits independently."""
    session = MagicMock()
    recipient_id = uuid.uuid4()
    ref_id = uuid.uuid4()

    notif = emit_notification(
        session,
        recipient_id=recipient_id,
        notification_type="booking_approved",
        title="Booking Approved",
        message="Your laser cutter booking is approved.",
        reference_type="machine_booking",
        reference_id=ref_id,
        dedupe_key="bk-approved-1",
    )

    assert isinstance(notif, Notification)
    assert notif.recipient_id == recipient_id
    assert notif.notification_type == "booking_approved"
    assert notif.title == "Booking Approved"
    assert notif.message == "Your laser cutter booking is approved."
    assert notif.reference_type == "machine_booking"
    assert notif.reference_id == ref_id
    assert notif.dedupe_key == "bk-approved-1"
    session.add.assert_called_once_with(notif)
    session.commit.assert_not_called()
    # Non-null dedupe_key intentionally flushes inside a SAVEPOINT (Phase 7.3.16)
    session.begin_nested.assert_called_once()


def test_emit_notification_defaults_optional_fields() -> None:
    """emit_notification leaves reference fields and dedupe_key None by default."""
    session = MagicMock()
    recipient_id = uuid.uuid4()

    notif = emit_notification(
        session,
        recipient_id=recipient_id,
        notification_type="system_notice",
        title="Maintenance Window",
        message="Lab closes at 6pm.",
    )

    assert notif.reference_type is None
    assert notif.reference_id is None
    assert notif.dedupe_key is None
    session.add.assert_called_once_with(notif)
    session.commit.assert_not_called()


def test_emit_notification_propagates_session_errors() -> None:
    """Database/session exceptions from emit_notification are never swallowed."""
    session = MagicMock()
    session.add.side_effect = OperationalError("stmt", {}, Exception("db down"))

    with pytest.raises(OperationalError):
        emit_notification(
            session,
            recipient_id=uuid.uuid4(),
            notification_type="system_notice",
            title="Fail",
            message="Should propagate.",
        )
