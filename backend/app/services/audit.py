"""Hardened centralized audit log helper (Phase 7.3.16 / Group F2: X14a, X14b, N3).

NOTE: Append-only DB privileges on ``audit_logs`` (N1) belong to Group E and are
NOT enforced by PostgreSQL yet.
"""

import copy
import re
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.services.errors import ValidationError
from app.services.references import validate_entity_reference

_SENSITIVE_KEY_TOKENS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "auth_header",
        "authorization",
        "bearer",
        "cookie",
        "credential",
        "credentials",
        "csrf",
        "jwt",
        "passwd",
        "password",
        "password_hash",
        "private_key",
        "pwd",
        "secret",
        "session_id",
        "session_key",
        "set_cookie",
        "ssh_key",
        "token",
    }
)


def _normalize_key(key: Any) -> str:
    """Normalize dict keys (camelCase, hyphens, whitespace, case) for sensitive matching."""
    text = str(key).strip()
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text)
    return text.lower().strip("_")


def _is_sensitive_key(key: Any) -> bool:
    normalized = _normalize_key(key)
    if normalized in _SENSITIVE_KEY_TOKENS:
        return True
    parts = set(normalized.split("_"))
    if parts & {"password", "passwd", "pwd", "token", "secret", "cookie", "credential", "bearer"}:
        return True
    return any(
        token in normalized
        for token in (
            "api_key",
            "apikey",
            "private_key",
            "ssh_key",
            "session_key",
            "session_id",
            "authorization",
            "set_cookie",
            "credentials",
            "password_hash",
        )
    )


def _scan_value(value: Any) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if _is_sensitive_key(k):
                raise ValidationError(
                    "Audit payload contains a disallowed sensitive field."
                )
            _scan_value(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _scan_value(item)


def sanitize_audit_payload(payload: dict[str, object] | None) -> dict[str, object] | None:
    """Validate and deep-copy an audit JSONB payload without mutating caller objects.

    Rejects payloads containing sensitive keys anywhere in nested dicts/lists
    without leaking key values or payload contents in the error message.
    """
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise ValidationError("Audit payload must be a JSON object (dict) or None.")
    _scan_value(payload)
    return copy.deepcopy(payload)


def record_audit_log(
    session: Session,
    *,
    actor_id: uuid.UUID,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    before_data: dict[str, object] | None = None,
    after_data: dict[str, object] | None = None,
    metadata: dict[str, object] | None = None,
    reason: str | None = None,
    correlation_id: str | None = None,
    idempotency_key: str | None = None,
) -> AuditLog:
    """Validate, sanitize, and enqueue an ``AuditLog`` row in the caller's transaction.

    Never commits independently and never swallows database errors.
    """
    if not action or not action.strip():
        raise ValidationError("Audit action must be non-empty.")

    validate_entity_reference(
        session,
        entity_type=entity_type,
        entity_id=entity_id,
        allow_system_without_id=True,
    )

    safe_before = sanitize_audit_payload(before_data)
    safe_after = sanitize_audit_payload(after_data)
    safe_meta = sanitize_audit_payload({} if metadata is None else metadata)

    entry = AuditLog(
        actor_id=actor_id,
        action=action.strip(),
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=safe_before,
        after_data=safe_after,
        metadata_={} if safe_meta is None else safe_meta,
        reason=reason,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
    )
    session.add(entry)
    return entry
