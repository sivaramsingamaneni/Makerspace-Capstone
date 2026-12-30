"""Durable PostgreSQL-backed idempotency & canonical Decimal helpers (INV-002, INV-005).

Records are scoped by ``(actor_id, operation, idempotency_key)`` and do not expire
automatically (``expires_at`` stays ``None``). Target mismatches and payload-hash
mismatches raise ``ConflictError`` (HTTP 409).
"""

import hashlib
import json
import sys
import uuid
from decimal import Context, Decimal, DecimalException
from typing import Any
from unicodedata import decimal

from sqlalchemy import String, and_, cast, or_, select
from sqlalchemy.orm import Session

from app.models.inventory import IdempotencyRecord, InventoryMovement
from app.services.errors import (
    ERR_IDEMPOTENCY_KEY_REUSED,
    ERR_LEGACY_RECONCILIATION_REQUIRED,
    ConflictError,
    ValidationError,
)
from app.services.inventory import format_idempotency_key

_THREE_PLACES = Decimal("0.001")
_MAX_REVISION = (1 << 63) - 1

INVENTORY_OPERATION_TARGET_TYPES: dict[str, str] = {
    "stock_receipt": "resource",
    "stock_adjustment": "resource",
    "physical_count": "resource",
    "asset_register": "resource",
    "asset_retire": "resource_asset",
}


def normalize_decimal_3(value: Decimal, *, field: str = "quantity") -> Decimal:
    """Validate finite Decimal with at most 3 decimal places and quantize to exactly 3."""
    if not value.is_finite():
        raise ValidationError(f"{field} must be a finite decimal number.")
    # Hashing preserves the original default Decimal context and its historical
    # canonical outputs. Stricter storage checks belong after durable lookup.
    context = Context(prec=28)
    try:
        exponent = value.normalize(context=context).as_tuple().exponent
        if isinstance(exponent, int) and exponent < -3:
            detail = f"{field} supports at most 3 decimal places"
            if len(value.as_tuple().digits) <= 32:
                detail += f" (got '{value}')"
            raise ValidationError(f"{detail}.")
        return value.quantize(_THREE_PLACES, context=context)
    except DecimalException as exc:
        raise ValidationError(f"{field} is not a valid decimal number.") from exc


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
        # isdigit() also accepts non-decimal digits that int() cannot parse.
        if not cleaned.isdecimal():
            raise ValidationError(f"{field} must be a non-negative integer string.")
        # Retain the previous int() input-length limit, including zero padding.
        limit = sys.get_int_max_str_digits()
        if limit and len(cleaned) > limit:
            raise ValidationError(f"{field} contains too many digits.")
        # Strip Unicode decimal zeros too, and never convert more than 19 digits.
        first_nonzero = next(
            (index for index, digit in enumerate(cleaned) if decimal(digit) != 0),
            len(cleaned),
        )
        if len(cleaned) - first_nonzero > 19:
            raise ValidationError(f"{field} cannot exceed {_MAX_REVISION}.")
        val = int(cleaned[first_nonzero:]) if first_nonzero < len(cleaned) else 0
    else:
        raise ValidationError(f"{field} must be a non-negative integer.")
    if val < 0:
        raise ValidationError(f"{field} cannot be negative.")
    if val > _MAX_REVISION:
        raise ValidationError(f"{field} cannot exceed {_MAX_REVISION}.")
    return val


def normalize_idempotency_key(raw_key: str | None) -> str | None:
    if raw_key is None:
        return None
    if len(raw_key) > 128:
        raise ValidationError("idempotency_key must be at most 128 characters.")
    cleaned = raw_key.strip()
    if not cleaned:
        raise ValidationError("idempotency_key must be non-empty when provided.")
    if "," in cleaned:
        raise ValidationError("Idempotency keys must not contain commas.")
    return cleaned


def resolve_idempotency_key(headers: list[str] | None, body_key: str | None) -> str:
    """Require one unambiguous inventory HTTP key, preserving legacy body clients."""
    if headers and len(headers) != 1:
        raise ValidationError("Supply only one Idempotency-Key header value.")
    header = normalize_idempotency_key(headers[0] if headers else None)
    body = normalize_idempotency_key(body_key)
    if header is not None and body is not None and header != body:
        raise ValidationError("Idempotency-Key and idempotency_key must match.")
    key = header or body
    if key is None:
        raise ValidationError("Idempotency-Key header or idempotency_key body field is required.")
    return key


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
    legacy_zero_request_hash: str | None = None,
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
        or existing.request_hash not in (request_hash, legacy_zero_request_hash)
    ):
        raise ConflictError(
            f"Idempotency key '{idempotency_key}' was already used for a different "
            f"target or payload on operation '{operation}'.",
            code=ERR_IDEMPOTENCY_KEY_REUSED,
        )
    return existing


def _movement_key_candidates(operation: str, actor_id: uuid.UUID, key: str) -> dict[str, set[str]]:
    short_actor = actor_id.hex[:12]
    full_actor = actor_id.hex
    match operation:
        case "stock_receipt":
            prefixes = {
                "stock_receipt": (
                    "stock_receipt",
                    f"stock_receipt:{short_actor}",
                    f"stock_receipt:{full_actor}",
                )
            }
        case "stock_adjustment":
            prefixes = {
                kind: (kind, f"{kind}:{short_actor}", f"{kind}:{full_actor}")
                for kind in ("consumable_adjustment", "admin_correction", "loss_write_off")
            }
        case "physical_count":
            prefixes = {
                kind: (
                    f"physical_count:{short_actor}",
                    f"{kind}:physical_count:{short_actor}",
                    f"physical_count:{full_actor}",
                    f"{kind}:physical_count:{full_actor}",
                )
                for kind in ("consumable_adjustment", "admin_correction")
            }
        case "asset_register":
            prefixes = {
                "stock_receipt": (
                    "stock_receipt",
                    f"stock_receipt:{short_actor}",
                    f"stock_receipt:{full_actor}",
                    f"stock_receipt:asset_register:{short_actor}",
                    f"stock_receipt:asset_register:{full_actor}",
                ),
            }
        case "asset_retire":
            prefixes = {
                "retirement_disposal": (
                    "retirement_disposal",
                    f"retirement_disposal:{short_actor}",
                    f"retirement_disposal:{full_actor}",
                )
            }
        case _:
            raise ValueError("Unsupported inventory idempotency operation.")
    return {
        kind: {
            formatted
            for prefix in variants
            if (formatted := format_idempotency_key(kind, format_idempotency_key(prefix, key)))
            is not None
            and len(formatted) <= 100
        }
        for kind, variants in prefixes.items()
    }


def _find_legacy_inventory_evidence(
    session: Session,
    *,
    actor_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
) -> list[uuid.UUID]:
    """Return matching unlinked historical movement target IDs for the actor/operation/key."""
    candidates = _movement_key_candidates(operation, actor_id, idempotency_key)
    asset_evidence = (
        InventoryMovement.asset_id.is_not(None)
        if operation in {"asset_register", "asset_retire"}
        else InventoryMovement.asset_id.is_(None)
    )
    # A movement named in a durable snapshot has known ownership and key scope.
    # Exclude it only when a durable record proves it belongs to a different request.
    other_durable_result = (
        select(IdempotencyRecord.id)
        .where(
            IdempotencyRecord.actor_id == actor_id,
            IdempotencyRecord.response_body["movement"]["id"].as_string()
            == cast(InventoryMovement.id, String),
            or_(
                IdempotencyRecord.operation != operation,
                IdempotencyRecord.idempotency_key != idempotency_key,
            ),
        )
        .exists()
    )
    target = (
        InventoryMovement.asset_id if operation == "asset_retire" else InventoryMovement.resource_id
    )
    return list(
        session.execute(
            select(target)
            .where(
                InventoryMovement.actor_id == actor_id,
                asset_evidence,
                or_(
                    *(
                        and_(
                            InventoryMovement.movement_type == kind,
                            InventoryMovement.idempotency_key.in_(keys),
                        )
                        for kind, keys in candidates.items()
                    )
                ),
                ~other_durable_result,
            )
            .limit(2)
        )
        .scalars()
        .all()
    )


def reject_legacy_inventory_duplicate(
    session: Session,
    *,
    actor_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    target_id: uuid.UUID,
) -> None:
    """Refuse ledger-only retries whose original response cannot be proven."""
    matches = _find_legacy_inventory_evidence(
        session,
        actor_id=actor_id,
        operation=operation,
        idempotency_key=idempotency_key,
    )
    if not matches:
        return
    if matches != [target_id]:
        # Multiple candidates and cross-target key reuse also require reconciliation.
        raise ConflictError(
            "Idempotency key has conflicting legacy inventory evidence. Reconcile before retrying.",
            code=ERR_LEGACY_RECONCILIATION_REQUIRED,
        )
    raise ConflictError(
        "Original inventory result is unavailable. Reconcile before retrying.",
        code=ERR_LEGACY_RECONCILIATION_REQUIRED,
    )


def get_operation_outcome(
    session: Session,
    *,
    actor_id: uuid.UUID,
    operation: str,
    idempotency_key: str,
    target_id: uuid.UUID,
) -> dict[str, Any]:
    """Read-only W11 outcome lookup scoped to authenticated actor, operation, key, and target.

    Never mutates records, inventory, revisions, or audit logs, and never fabricates
    ``in_flight`` or ``not_committed`` outcomes.
    """
    expected_target_type = INVENTORY_OPERATION_TARGET_TYPES.get(operation)
    if expected_target_type is None:
        raise ValidationError(f"Unsupported inventory operation '{operation}'.")

    existing = session.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.actor_id == actor_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.target_type != expected_target_type or existing.target_id != target_id:
            raise ConflictError(
                "Idempotency key does not match the requested target.",
                code=ERR_IDEMPOTENCY_KEY_REUSED,
            )
        return {
            "operation": operation,
            "outcome": "committed",
            "target_type": existing.target_type,
            "target_id": existing.target_id,
            "original_status": existing.response_status,
            "original_response": dict(existing.response_body),
        }

    legacy_matches = _find_legacy_inventory_evidence(
        session,
        actor_id=actor_id,
        operation=operation,
        idempotency_key=idempotency_key,
    )
    if legacy_matches:
        return {
            "operation": operation,
            "outcome": "legacy_reconciliation_required",
            "target_type": None,
            "target_id": None,
            "original_status": None,
            "original_response": None,
        }

    return {
        "operation": operation,
        "outcome": "unknown",
        "target_type": None,
        "target_id": None,
        "original_status": None,
        "original_response": None,
    }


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
