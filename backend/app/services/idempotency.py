"""Durable PostgreSQL-backed idempotency & canonical Decimal helpers (INV-002, INV-005).

Records are scoped by ``(actor_id, operation, idempotency_key)`` and do not expire
automatically (``expires_at`` stays ``None``). Target mismatches and payload-hash
mismatches raise ``ConflictError`` (HTTP 409).
"""

import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inventory import IdempotencyRecord
from app.services.errors import ConflictError, ValidationError

_THREE_PLACES = Decimal("0.001")


def normalize_decimal_3(value: Decimal, *, field: str = "quantity") -> Decimal:
    """Validate finite Decimal with at most 3 decimal places and quantize to exactly 3."""
    if not value.is_finite():
        raise ValidationError(f"{field} must be a finite decimal number.")
    try:
        exponent = value.normalize().as_tuple().exponent
    except InvalidOperation as exc:
        raise ValidationError(f"{field} is not a valid decimal number.") from exc
    if isinstance(exponent, int) and exponent < -3:
        raise ValidationError(
            f"{field} supports at most 3 decimal places (got '{value}')."
        )
    return value.quantize(_THREE_PLACES)


def format_decimal_3(value: Decimal, *, field: str = "quantity") -> str:
    """Return canonical fixed-3-decimal string representation (e.g. ``'10.500'``)."""
    return f"{normalize_decimal_3(value, field=field):.3f}"


def parse_revision(raw: int | str, *, field: str = "expected_revision") -> int:
    """Parse a non-negative integer inventory revision from int or digit string."""
    if isinstance(raw, bool):
        raise ValidationError(f"{field} must be a non-negative integer.")
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or not cleaned.isdigit():
            raise ValidationError(f"{field} must be a non-negative integer string.")
        val = int(cleaned)
    else:
        raise ValidationError(f"{field} must be a non-negative integer.")
    if val < 0:
        raise ValidationError(f"{field} cannot be negative.")
    return val


def normalize_idempotency_key(raw_key: str | None) -> str | None:
    if raw_key is None:
        return None
    cleaned = raw_key.strip()
    if not cleaned:
        raise ValidationError("idempotency_key must be non-empty when provided.")
    if len(cleaned) > 128:
        raise ValidationError("idempotency_key must be at most 128 characters.")
    return cleaned


def compute_request_hash(canonical_payload: dict[str, Any]) -> str:
    """Compute lowercase hex SHA-256 over canonical sorted JSON payload."""
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def lookup_idempotency_record(
    session: Session,
    *,
    actor_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    target_type: str | None,
    target_id: uuid.UUID | None,
    request_hash: str,
) -> IdempotencyRecord | None:
    """Look up an existing durable idempotency record and enforce target/payload match."""
    existing = session.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.actor_id == actor_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if existing is None:
        return None

    if (
        existing.target_type != target_type
        or existing.target_id != target_id
        or existing.request_hash != request_hash
    ):
        raise ConflictError(
            f"Idempotency key '{idempotency_key}' was already used for a different "
            f"target or payload on operation '{operation}'."
        )
    return existing


def store_idempotency_record(
    session: Session,
    *,
    actor_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    target_type: str | None,
    target_id: uuid.UUID | None,
    request_hash: str,
    response_status: int,
    response_body: dict[str, Any],
) -> IdempotencyRecord:
    """Persist a durable idempotency record (no automatic expiration)."""
    record = IdempotencyRecord(
        actor_id=actor_id,
        operation=operation,
        target_type=target_type,
        target_id=target_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        response_status=response_status,
        response_body=response_body,
        expires_at=None,
    )
    session.add(record)
    session.flush()
    return record
