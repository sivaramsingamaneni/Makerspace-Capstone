"""Focused unit tests for Group F2 audit sanitization and notification hardening."""

import uuid
from unittest.mock import MagicMock

import pytest
from app.services import (
    ValidationError,
    emit_notification,
    record_audit_log,
    sanitize_audit_payload,
)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"password": "secret"},
        {"password_hash": "hash"},
        {"userPasswordHash": "hash"},
        {"X-API-Key": "abc"},
        {"access_token": "tok"},
        {"Authorization": "Bearer xyz"},
        {"set-cookie": "sid=1"},
        {"credentials": {"user": "a"}},
        {"private_key": "pem"},
        {"nested": {"deep": {"clientSecret": "s"}}},
        {"items": [{"name": "ok"}, {"sessionToken": "t"}]},
    ],
)
def test_sanitize_audit_payload_rejects_sensitive_keys(bad_payload: dict[str, object]) -> None:
    """Sensitive keys rejected at top level, nested dicts, and inside lists without leaking."""
    with pytest.raises(ValidationError) as exc_info:
        sanitize_audit_payload(bad_payload)
    msg = str(exc_info.value).lower()
    assert "secret" not in msg
    assert "bearer" not in msg
    assert "pem" not in msg
    assert "password_hash" not in msg


def test_sanitize_audit_payload_accepts_safe_data_and_does_not_mutate_caller() -> None:
    original: dict[str, object] = {"status": "approved", "nested": {"count": 2}, "tags": ["a"]}
    sanitized = sanitize_audit_payload(original)
    assert sanitized == original
    assert sanitized is not original
    assert sanitized["nested"] is not original["nested"]  # type: ignore[index]
    assert sanitized["tags"] is not original["tags"]  # type: ignore[index]
    sanitized["tags"].append("b")  # type: ignore[union-attr]
    assert original["tags"] == ["a"]


def test_record_audit_log_rejects_unknown_entity_type() -> None:
    session = MagicMock()
    with pytest.raises(ValidationError):
        record_audit_log(
            session,
            actor_id=uuid.uuid4(),
            action="test.bad_entity",
            entity_type="nonexistent_table",
        )


def test_emit_notification_rejects_unknown_type_bad_pair_and_blank_dedupe() -> None:
    session = MagicMock()
    uid = uuid.uuid4()

    with pytest.raises(ValidationError):
        emit_notification(
            session,
            recipient_id=uid,
            notification_type="bogus_type",
            title="Title",
            message="Message",
        )

    with pytest.raises(ValidationError):
        emit_notification(
            session,
            recipient_id=uid,
            notification_type="system_notice",
            title="Title",
            message="Message",
            reference_type="project",
            reference_id=None,
        )

    with pytest.raises(ValidationError):
        emit_notification(
            session,
            recipient_id=uid,
            notification_type="system_notice",
            title="Title",
            message="Message",
            dedupe_key="   ",
        )
