"""Centralized transactional inventory movement service (Group A / X1, X12, F10)."""

import uuid
from collections.abc import Iterable
from decimal import Context, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Resource
from app.models.inventory import MOVEMENT_TYPES, InventoryMovement
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    InventoryBalanceBoundsError,
    NotFoundError,
    ValidationError,
)
from app.services.inventory_numbers import normalize_inventory_quantity


def format_idempotency_key(operation: str, raw_key: str | None) -> str | None:
    """Prefix idempotency keys by operation type to avoid table-wide collisions."""
    if raw_key is None:
        return None
    cleaned_op = operation.strip()
    cleaned_key = raw_key.strip()
    if not cleaned_op or not cleaned_key:
        raise ValidationError("Idempotency key and operation prefix must be non-empty.")
    if cleaned_key.startswith(f"{cleaned_op}:"):
        return cleaned_key
    return f"{cleaned_op}:{cleaned_key}"


def _is_integer_decimal(value: Decimal) -> bool:
    return value == value.to_integral_value()


def lock_resources(
    session: Session,
    resource_ids: Iterable[uuid.UUID],
    *,
    refresh: bool = False,
    no_key_update: bool = False,
) -> dict[uuid.UUID, Resource]:
    """Lock resources in ascending ID order.

    Callers that update only non-key fields and then lock assets can opt in to
    FOR NO KEY UPDATE to allow asset-first workflows' foreign-key checks.
    """
    ordered_ids = sorted(set(resource_ids))
    if not ordered_ids:
        return {}
    stmt = (
        select(Resource)
        .where(Resource.id.in_(ordered_ids))
        .order_by(Resource.id.asc())
        .with_for_update(key_share=no_key_update)
    )
    if refresh:
        stmt = stmt.execution_options(populate_existing=True)
    rows = session.execute(stmt).scalars().all()
    found = {row.id: row for row in rows}
    missing = [str(rid) for rid in ordered_ids if rid not in found]
    if missing:
        raise NotFoundError(f"Resource(s) not found: {', '.join(missing)}")
    return found


def available_quantity(resource: Resource) -> Decimal:
    """Return currently unreserved, available on-hand quantity for a resource."""
    return resource.on_hand_qty - resource.reserved_qty - resource.unavailable_qty


class InventoryService:
    """Atomic stock counter mutations paired with append-only ``InventoryMovement`` rows.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def apply_movement(
        session: Session,
        *,
        resource_id: uuid.UUID,
        movement_type: str,
        quantity: Decimal,
        actor_id: uuid.UUID,
        reason: str,
        on_hand_delta: Decimal = Decimal(0),
        reserved_delta: Decimal = Decimal(0),
        allocated_delta: Decimal = Decimal(0),
        unavailable_delta: Decimal = Decimal(0),
        asset_id: uuid.UUID | None = None,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
        locked_resource: Resource | None = None,
    ) -> InventoryMovement:
        """Apply validated counter deltas to a locked resource and enqueue a ledger row."""
        if movement_type not in MOVEMENT_TYPES:
            raise ValidationError(f"Invalid movement_type: '{movement_type}'.")
        quantity = normalize_inventory_quantity(quantity)
        if quantity <= 0:
            raise ValidationError("Movement quantity must be greater than zero.")
        if not reason or not reason.strip():
            raise ValidationError("Movement reason must be non-empty.")
        if (reference_type is None) != (reference_id is None):
            raise ValidationError("reference_type and reference_id must both be set or both None.")
        on_hand_delta = normalize_inventory_quantity(on_hand_delta, field="on_hand_delta")
        reserved_delta = normalize_inventory_quantity(reserved_delta, field="reserved_delta")
        allocated_delta = normalize_inventory_quantity(allocated_delta, field="allocated_delta")
        unavailable_delta = normalize_inventory_quantity(
            unavailable_delta, field="unavailable_delta"
        )
        if (
            on_hand_delta == 0
            and reserved_delta == 0
            and allocated_delta == 0
            and unavailable_delta == 0
        ):
            raise ValidationError("At least one inventory counter delta must be non-zero.")

        scoped_key = format_idempotency_key(movement_type, idempotency_key)
        if scoped_key is not None:
            existing = session.execute(
                select(InventoryMovement.id).where(InventoryMovement.idempotency_key == scoped_key)
            ).scalar_one_or_none()
            if existing is not None:
                raise DuplicateOperationError(
                    f"Inventory movement with idempotency key '{scoped_key}' already exists."
                )

        if locked_resource is not None:
            if locked_resource.id != resource_id:
                raise ValidationError("locked_resource does not match resource_id.")
            resource = locked_resource
        else:
            resource = lock_resources(session, [resource_id])[resource_id]

        if movement_type in ("consumable_issue", "consumable_adjustment") and (
            resource.resource_type != "consumable"
        ):
            raise ValidationError(
                f"Movement type '{movement_type}' is only valid for consumable resources."
            )
        if resource.resource_type == "consumable" and asset_id is not None:
            raise ValidationError("Consumable movements cannot reference a serialized asset_id.")
        if asset_id is not None and quantity != Decimal(1):
            raise ValidationError("Serialized asset movements must have quantity == 1.")
        if resource.resource_type != "consumable":
            for name, val in (
                ("quantity", quantity),
                ("on_hand_delta", on_hand_delta),
                ("reserved_delta", reserved_delta),
                ("allocated_delta", allocated_delta),
                ("unavailable_delta", unavailable_delta),
            ):
                if not _is_integer_decimal(val):
                    raise ValidationError(
                        f"Non-consumable resource requires integer {name}, got {val}."
                    )

        on_hand_before = normalize_inventory_quantity(resource.on_hand_qty, field="on_hand_qty")
        reserved_before = normalize_inventory_quantity(resource.reserved_qty, field="reserved_qty")
        allocated_before = normalize_inventory_quantity(
            resource.allocated_qty, field="allocated_qty"
        )
        unavailable_before = normalize_inventory_quantity(
            resource.unavailable_qty, field="unavailable_qty"
        )

        # Two bounded NUMERIC(14,3) values can sum to 15 significant digits.
        arithmetic = Context(prec=15)
        on_hand_after = arithmetic.add(on_hand_before, on_hand_delta)
        reserved_after = arithmetic.add(reserved_before, reserved_delta)
        allocated_after = arithmetic.add(allocated_before, allocated_delta)
        unavailable_after = arithmetic.add(unavailable_before, unavailable_delta)

        if on_hand_after < 0:
            raise InsufficientStockError("Resulting on_hand_qty cannot be negative.")
        if reserved_after < 0:
            raise ConflictError("Resulting reserved_qty cannot be negative.")
        if allocated_after < 0:
            raise ConflictError("Resulting allocated_qty cannot be negative.")
        if unavailable_after < 0:
            raise ConflictError("Resulting unavailable_qty cannot be negative.")
        for field, value in (
            ("on_hand_qty", on_hand_after),
            ("reserved_qty", reserved_after),
            ("allocated_qty", allocated_after),
            ("unavailable_qty", unavailable_after),
        ):
            try:
                normalize_inventory_quantity(value, field=f"Resulting {field}")
            except ValidationError as exc:
                raise InventoryBalanceBoundsError(str(exc)) from exc
        if arithmetic.add(reserved_after, unavailable_after) > on_hand_after:
            raise InsufficientStockError(
                "Resulting reserved_qty + unavailable_qty exceeds on_hand_qty."
            )

        resource.on_hand_qty = on_hand_after
        resource.reserved_qty = reserved_after
        resource.allocated_qty = allocated_after
        resource.unavailable_qty = unavailable_after
        resource.inventory_revision = int(resource.inventory_revision or 0) + 1

        movement = InventoryMovement(
            resource_id=resource.id,
            resource_type=resource.resource_type,
            asset_id=asset_id,
            movement_type=movement_type,
            quantity=quantity,
            on_hand_before=on_hand_before,
            on_hand_after=on_hand_after,
            reserved_before=reserved_before,
            reserved_after=reserved_after,
            allocated_before=allocated_before,
            allocated_after=allocated_after,
            unavailable_before=unavailable_before,
            unavailable_after=unavailable_after,
            actor_id=actor_id,
            reason=reason.strip(),
            reference_type=reference_type,
            reference_id=reference_id,
            idempotency_key=scoped_key,
        )
        session.add(movement)
        return movement
