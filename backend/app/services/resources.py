"""Resource catalog CRUD and soft-deactivation service (Phase 4 Task 3).

Metadata-only management: never mutates stock balances (``on_hand_qty``,
``reserved_qty``, ``allocated_qty``, ``unavailable_qty``) and never changes
``resource_type`` or ``usage_mode`` after creation so composite FKs stay intact.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.catalog import RESOURCE_TYPES, USAGE_MODES, Category, Resource
from app.models.inventory import InventoryMovement
from app.services.audit import record_audit_log
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import require_active_user
from app.services.inventory import InventoryService, format_idempotency_key

_UNSET: Any = object()

ALLOWED_SORT_FIELDS: frozenset[str] = frozenset(
    {"name", "sku", "created_at", "updated_at", "available_qty", "on_hand_qty"}
)

ADJUSTMENT_MOVEMENT_TYPES: frozenset[str] = frozenset(
    {"consumable_adjustment", "admin_correction", "loss_write_off"}
)


def _clean_optional_ref(reference_type: str | None, reference_id: uuid.UUID | None) -> str | None:
    clean_ref_type = reference_type.strip() if reference_type and reference_type.strip() else None
    if (clean_ref_type is None) != (reference_id is None):
        raise ValidationError("reference_type and reference_id must both be set or both None.")
    if clean_ref_type is not None and len(clean_ref_type) > 50:
        raise ValidationError("reference_type must be at most 50 characters.")
    return clean_ref_type


def _resolve_idempotency_replay(
    session: Session,
    *,
    scoped_key: str,
    resource_id: uuid.UUID,
    movement_type: str,
    quantity: Decimal,
    on_hand_delta: Decimal,
    reason: str,
    reference_type: str | None,
    reference_id: uuid.UUID | None,
) -> tuple[Resource, InventoryMovement]:
    existing = session.execute(
        select(InventoryMovement).where(InventoryMovement.idempotency_key == scoped_key)
    ).scalar_one_or_none()
    if existing is None:
        raise ConflictError(f"Idempotency key '{scoped_key}' is already in use.")

    existing_delta = existing.on_hand_after - existing.on_hand_before
    matches = (
        existing.resource_id == resource_id
        and existing.movement_type == movement_type
        and existing.quantity == quantity
        and existing_delta == on_hand_delta
        and existing.reason == reason
        and existing.reference_type == reference_type
        and existing.reference_id == reference_id
    )
    if not matches:
        raise ConflictError(
            f"Idempotency key '{scoped_key}' was already used for a different stock operation."
        )

    resource = session.execute(
        select(Resource).where(Resource.id == resource_id)
    ).scalar_one_or_none()
    if resource is None:
        raise NotFoundError(f"Resource '{resource_id}' not found.")
    return resource, existing


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_integer_decimal(value: Decimal) -> bool:
    return value == value.to_integral_value()


def _normalize_required(raw: str, field: str, max_len: int) -> str:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > max_len:
        raise ValidationError(f"{field} must be between 1 and {max_len} characters.")
    return cleaned


def _validate_threshold(resource_type: str, threshold: Decimal) -> Decimal:
    if threshold < 0:
        raise ValidationError("low_stock_threshold cannot be negative.")
    if resource_type != "consumable" and not _is_integer_decimal(threshold):
        raise ValidationError(
            "Non-consumable resources require an integer low_stock_threshold."
        )
    return threshold


class ResourceService:
    """Safe resource listing, creation, metadata updates, and soft-deactivation."""

    @staticmethod
    def list_resources(
        session: Session,
        *,
        limit: int = 20,
        offset: int = 0,
        resource_type: str | None = None,
        is_active: bool | None = None,
        category_id: uuid.UUID | None = None,
        low_stock_only: bool = False,
        q: str | None = None,
        sort_by: str = "name",
        sort_order: str = "asc",
    ) -> tuple[list[Resource], int]:
        if sort_by not in ALLOWED_SORT_FIELDS:
            raise ValidationError(
                f"Unsupported sort_by field '{sort_by}'. "
                f"Allowed: {', '.join(sorted(ALLOWED_SORT_FIELDS))}."
            )
        if sort_order not in ("asc", "desc"):
            raise ValidationError("sort_order must be 'asc' or 'desc'.")

        avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
        stmt = select(Resource)
        count_stmt = select(func.count(Resource.id)).select_from(Resource)

        if resource_type is not None and resource_type.strip():
            rt = resource_type.strip()
            stmt = stmt.where(Resource.resource_type == rt)
            count_stmt = count_stmt.where(Resource.resource_type == rt)
        if is_active is not None:
            stmt = stmt.where(Resource.is_active.is_(is_active))
            count_stmt = count_stmt.where(Resource.is_active.is_(is_active))
        if category_id is not None:
            stmt = stmt.where(Resource.category_id == category_id)
            count_stmt = count_stmt.where(Resource.category_id == category_id)
        if low_stock_only:
            low_cond = avail_expr <= Resource.low_stock_threshold
            stmt = stmt.where(low_cond)
            count_stmt = count_stmt.where(low_cond)
        if q is not None and q.strip():
            pattern = f"%{_escape_like(q.strip())}%"
            search_cond = or_(
                Resource.name.ilike(pattern, escape="\\"),
                Resource.sku.ilike(pattern, escape="\\"),
                Resource.location.ilike(pattern, escape="\\"),
            )
            stmt = stmt.where(search_cond)
            count_stmt = count_stmt.where(search_cond)

        sort_map = {
            "name": Resource.name,
            "sku": Resource.sku,
            "created_at": Resource.created_at,
            "updated_at": Resource.updated_at,
            "available_qty": avail_expr,
            "on_hand_qty": Resource.on_hand_qty,
        }
        sort_col = sort_map[sort_by]
        primary_order = sort_col.desc() if sort_order == "desc" else sort_col.asc()

        total = int(session.execute(count_stmt).scalar_one())
        rows = (
            session.execute(
                stmt.order_by(primary_order, Resource.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total

    @staticmethod
    def get_resource(session: Session, *, resource_id: uuid.UUID) -> Resource:
        res = session.execute(
            select(Resource).where(Resource.id == resource_id)
        ).scalar_one_or_none()
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")
        return res

    @staticmethod
    def create_resource(
        session: Session,
        *,
        category_id: uuid.UUID,
        sku: str,
        name: str,
        resource_type: str,
        actor_id: uuid.UUID,
        usage_mode: str = "take_away",
        unit_of_measure: str = "unit",
        description: str | None = None,
        location: str | None = None,
        low_stock_threshold: Decimal = Decimal(0),
        requires_approval: bool = True,
    ) -> Resource:
        require_active_user(session, actor_id, "Actor")

        clean_sku = _normalize_required(sku, "sku", 64)
        clean_name = _normalize_required(name, "name", 150)
        clean_uom = _normalize_required(unit_of_measure, "unit_of_measure", 30)
        clean_type = resource_type.strip()
        clean_mode = usage_mode.strip()

        if clean_type not in RESOURCE_TYPES:
            raise ValidationError(f"Invalid resource_type: '{clean_type}'.")
        if clean_mode not in USAGE_MODES:
            raise ValidationError(f"Invalid usage_mode: '{clean_mode}'.")
        if clean_type == "consumable" and clean_mode != "take_away":
            raise ValidationError("Consumable resources must use usage_mode='take_away'.")
        threshold = _validate_threshold(clean_type, low_stock_threshold)

        cat = session.execute(
            select(Category.id).where(Category.id == category_id)
        ).scalar_one_or_none()
        if cat is None:
            raise NotFoundError(f"Category '{category_id}' not found.")

        dup = session.execute(
            select(Resource.id).where(Resource.sku == clean_sku)
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(f"Resource with SKU '{clean_sku}' already exists.")

        clean_desc = description.strip() if description and description.strip() else None
        clean_loc = location.strip() if location and location.strip() else None
        if clean_loc is not None and len(clean_loc) > 150:
            raise ValidationError("location must be at most 150 characters.")

        res = Resource(
            category_id=category_id,
            sku=clean_sku,
            name=clean_name,
            description=clean_desc,
            resource_type=clean_type,
            usage_mode=clean_mode,
            unit_of_measure=clean_uom,
            location=clean_loc,
            on_hand_qty=Decimal(0),
            reserved_qty=Decimal(0),
            allocated_qty=Decimal(0),
            unavailable_qty=Decimal(0),
            low_stock_threshold=threshold,
            requires_approval=requires_approval,
            is_active=True,
        )
        session.add(res)
        session.flush()

        record_audit_log(
            session,
            actor_id=actor_id,
            action="resource.created",
            entity_type="resource",
            entity_id=res.id,
            after_data={
                "category_id": str(res.category_id),
                "sku": res.sku,
                "name": res.name,
                "resource_type": res.resource_type,
                "usage_mode": res.usage_mode,
                "low_stock_threshold": str(res.low_stock_threshold),
                "requires_approval": res.requires_approval,
                "is_active": res.is_active,
            },
        )
        return res

    @staticmethod
    def update_resource(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        category_id: uuid.UUID | None = None,
        sku: str | None = None,
        name: str | None = None,
        description: Any = _UNSET,
        unit_of_measure: str | None = None,
        location: Any = _UNSET,
        low_stock_threshold: Decimal | None = None,
        requires_approval: bool | None = None,
    ) -> Resource:
        require_active_user(session, actor_id, "Actor")
        res = session.execute(
            select(Resource).where(Resource.id == resource_id).with_for_update()
        ).scalar_one_or_none()
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        if category_id is not None and category_id != res.category_id:
            cat = session.execute(
                select(Category.id).where(Category.id == category_id)
            ).scalar_one_or_none()
            if cat is None:
                raise NotFoundError(f"Category '{category_id}' not found.")
            before["category_id"] = str(res.category_id)
            res.category_id = category_id
            after["category_id"] = str(category_id)

        if sku is not None:
            clean_sku = _normalize_required(sku, "sku", 64)
            if clean_sku != res.sku:
                dup = session.execute(
                    select(Resource.id).where(Resource.sku == clean_sku, Resource.id != res.id)
                ).scalar_one_or_none()
                if dup is not None:
                    raise ConflictError(f"Resource with SKU '{clean_sku}' already exists.")
                before["sku"] = res.sku
                res.sku = clean_sku
                after["sku"] = clean_sku

        if name is not None:
            clean_name = _normalize_required(name, "name", 150)
            if clean_name != res.name:
                before["name"] = res.name
                res.name = clean_name
                after["name"] = clean_name

        if description is not _UNSET:
            clean_desc = description.strip() if description and description.strip() else None
            if clean_desc != res.description:
                before["description"] = res.description
                res.description = clean_desc
                after["description"] = clean_desc

        if unit_of_measure is not None:
            clean_uom = _normalize_required(unit_of_measure, "unit_of_measure", 30)
            if clean_uom != res.unit_of_measure:
                before["unit_of_measure"] = res.unit_of_measure
                res.unit_of_measure = clean_uom
                after["unit_of_measure"] = clean_uom

        if location is not _UNSET:
            clean_loc = location.strip() if location and location.strip() else None
            if clean_loc is not None and len(clean_loc) > 150:
                raise ValidationError("location must be at most 150 characters.")
            if clean_loc != res.location:
                before["location"] = res.location
                res.location = clean_loc
                after["location"] = clean_loc

        if low_stock_threshold is not None:
            threshold = _validate_threshold(res.resource_type, low_stock_threshold)
            if threshold != res.low_stock_threshold:
                before["low_stock_threshold"] = str(res.low_stock_threshold)
                res.low_stock_threshold = threshold
                after["low_stock_threshold"] = str(threshold)

        if requires_approval is not None and requires_approval != res.requires_approval:
            before["requires_approval"] = res.requires_approval
            res.requires_approval = requires_approval
            after["requires_approval"] = requires_approval

        if after:
            session.flush()
            record_audit_log(
                session,
                actor_id=actor_id,
                action="resource.updated",
                entity_type="resource",
                entity_id=res.id,
                before_data=before,
                after_data=after,
            )
        return res

    @staticmethod
    def deactivate_resource(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> Resource:
        """Soft-deactivate a resource (never hard-deletes or cascades to assets/movements)."""
        require_active_user(session, actor_id, "Actor")
        res = session.execute(
            select(Resource).where(Resource.id == resource_id).with_for_update()
        ).scalar_one_or_none()
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        if not res.is_active:
            return res

        res.is_active = False
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="resource.deactivated",
            entity_type="resource",
            entity_id=res.id,
            before_data={"is_active": True},
            after_data={"is_active": False},
        )
        return res

    @staticmethod
    def _apply_stock_operation(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        movement_type: str,
        quantity_delta: Decimal,
        reason: str,
        audit_action: str,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement, bool]:
        require_active_user(session, actor_id, "Actor")

        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("Movement reason must be non-empty.")
        clean_ref_type = _clean_optional_ref(reference_type, reference_id)

        if quantity_delta == 0:
            raise ValidationError("quantity_delta must be non-zero.")

        scoped_key = format_idempotency_key(movement_type, idempotency_key)
        if scoped_key is not None and len(scoped_key) > 100:
            raise ValidationError(
                "Scoped idempotency_key exceeds maximum length of 100 characters."
            )

        abs_qty = abs(quantity_delta)
        try:
            movement = InventoryService.apply_movement(
                session,
                resource_id=resource_id,
                movement_type=movement_type,
                quantity=abs_qty,
                actor_id=actor_id,
                reason=clean_reason,
                on_hand_delta=quantity_delta,
                reference_type=clean_ref_type,
                reference_id=reference_id,
                idempotency_key=scoped_key,
            )
        except DuplicateOperationError:
            if scoped_key is None:
                raise
            res, existing = _resolve_idempotency_replay(
                session,
                scoped_key=scoped_key,
                resource_id=resource_id,
                movement_type=movement_type,
                quantity=abs_qty,
                on_hand_delta=quantity_delta,
                reason=clean_reason,
                reference_type=clean_ref_type,
                reference_id=reference_id,
            )
            return res, existing, True

        session.flush()
        res = session.execute(
            select(Resource).where(Resource.id == resource_id)
        ).scalar_one()
        record_audit_log(
            session,
            actor_id=actor_id,
            action=audit_action,
            entity_type="resource",
            entity_id=res.id,
            before_data={
                "on_hand_qty": str(movement.on_hand_before),
                "reserved_qty": str(movement.reserved_before),
                "allocated_qty": str(movement.allocated_before),
                "unavailable_qty": str(movement.unavailable_before),
            },
            after_data={
                "movement_id": str(movement.id),
                "movement_type": movement.movement_type,
                "quantity": str(movement.quantity),
                "on_hand_delta": str(quantity_delta),
                "on_hand_qty": str(movement.on_hand_after),
                "reserved_qty": str(movement.reserved_after),
                "allocated_qty": str(movement.allocated_after),
                "unavailable_qty": str(movement.unavailable_after),
                "reason": clean_reason,
            },
        )
        return res, movement, False

    @staticmethod
    def record_stock_receipt(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        quantity: Decimal,
        reason: str,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement, bool]:
        """Record a positive ``stock_receipt`` movement via ``InventoryService.apply_movement``."""
        if quantity <= 0:
            raise ValidationError("Stock receipt quantity must be greater than zero.")
        return ResourceService._apply_stock_operation(
            session,
            resource_id=resource_id,
            actor_id=actor_id,
            movement_type="stock_receipt",
            quantity_delta=quantity,
            reason=reason,
            audit_action="inventory.stock_receipt_recorded",
            reference_type=reference_type,
            reference_id=reference_id,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def record_stock_adjustment(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        movement_type: str,
        quantity_delta: Decimal,
        reason: str,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement, bool]:
        """Record a validated stock adjustment via ``InventoryService.apply_movement``."""
        if movement_type not in ADJUSTMENT_MOVEMENT_TYPES:
            raise ValidationError(
                f"Unsupported adjustment movement_type '{movement_type}'. "
                f"Allowed: {', '.join(sorted(ADJUSTMENT_MOVEMENT_TYPES))}."
            )
        if quantity_delta == 0:
            raise ValidationError("quantity_delta must be non-zero.")
        if movement_type == "loss_write_off" and quantity_delta > 0:
            raise ValidationError("loss_write_off requires a negative quantity_delta.")
        return ResourceService._apply_stock_operation(
            session,
            resource_id=resource_id,
            actor_id=actor_id,
            movement_type=movement_type,
            quantity_delta=quantity_delta,
            reason=reason,
            audit_action="inventory.stock_adjusted",
            reference_type=reference_type,
            reference_id=reference_id,
            idempotency_key=idempotency_key,
        )
