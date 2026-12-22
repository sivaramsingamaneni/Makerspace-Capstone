"""Focused unit tests for Phase 7.4.6 Notifications, Audit & Reporting schemas/permissions."""

import uuid
from datetime import UTC, datetime

from app.core.permissions import REPORTING_PERMISSIONS
from app.schemas.reporting import AuditLogResponse, NotificationResponse


def test_reporting_permissions_dotted_and_unique() -> None:
    assert len(REPORTING_PERMISSIONS) == len(set(REPORTING_PERMISSIONS))
    for code in REPORTING_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()


def test_notification_and_audit_response_exclude_secrets() -> None:
    now = datetime.now(UTC)
    notif = NotificationResponse(
        id=uuid.uuid4(),
        recipient_id=uuid.uuid4(),
        notification_type="system_notice",
        title="Notice",
        message="Hello",
        is_read=False,
        created_at=now,
    )
    audit = AuditLogResponse(
        id=uuid.uuid4(),
        actor_id=uuid.uuid4(),
        action="user.created",
        entity_type="user",
        entity_id=uuid.uuid4(),
        created_at=now,
    )
    for dumped in (notif.model_dump(), audit.model_dump()):
        flat = str(dumped).lower()
        assert "password_hash" not in flat
        assert "token_hash" not in flat
        assert "csrf_token_hash" not in flat
