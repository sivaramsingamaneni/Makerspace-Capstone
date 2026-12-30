"""Resource catalog CRUD and soft-deactivation service (Phase 4 Task 3).

Metadata-only management: never mutates stock balances (``on_hand_qty``,
``reserved_qty``, ``allocated_qty``, ``unavailable_qty``) and never changes
``resource_type`` or ``usage_mode`` after creation so composite FKs stay intact.
"""

import uuid
from decimal import Context, Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.catalog import RESOURCE_TYPES, USAGE_MODES, Category, Resource
from app.models.inventory import InventoryMovement
from app.services.audit import record_audit_log
from app.services.category_lock import assert_active_category_ancestors, lock_category_hierarchy
from app.services.errors import (
    ERR_DUPLICATE_IDENTIFIER,
    ERR_IDEMPOTENCY_KEY_REUSED,
    ERR_INACTIVE_RESOURCE,
    ERR_LIFECYCLE_CONFLICT,
    ERR_STALE_INVENTORY_REVISION,
    ERR_UNIT_IMMUTABLE,
    ConflictError,
    DuplicateOperationError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import require_active_user
from app.services.inventory import InventoryService, format_idempotency_key, lock_resources
from app.services.inventory_numbers import normalize_inventory_quantity

_UNSET: Any = object()

ALLOWED_SORT_FIELDS: frozenset[str] = frozenset(
    {"name", "sku", "created_at", "updated_at", "available_qty", "on_hand_qty"}
)

ALLOWED_STOCK_STATUSES: frozenset[str] = frozenset(
    {"in_stock", "low_stock", "out_of_stock"}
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
        raise ConflictError(
            f"Idempotency key '{scoped_key}' is already in use.",
            code=ERR_IDEMPOTENCY_KEY_REUSED,
        )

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
            f"Idempotency key '{scoped_key}' was already used for a different stock operation.",
            code=ERR_IDEMPOTENCY_KEY_REUSED,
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


def _stock_status_condition(status_value: str, avail_expr):
    """Return mutually exclusive stock-status SQL predicate (W16).

    ``low_stock_threshold`` is non-null (>= 0) on ``resources``.
    """
    if status_value == "out_of_stock":
        return avail_expr == 0
    if status_value == "low_stock":
        return and_(avail_expr > 0, avail_expr <= Resource.low_stock_threshold)
    return avail_expr > Resource.low_stock_threshold


def _validate_threshold(resource_type: str, threshold: Decimal) -> Decimal:
    threshold = normalize_inventory_quantity(threshold, field="low_stock_threshold")
    if threshold < 0:
        raise ValidationError("low_stock_threshold cannot be negative.")
    if resource_type != "consumable" and not _is_integer_decimal(threshold):
        raise ValidationError(
            "Non-consumable resources require an integer low_stock_threshold."
        )
    return threshold


def _require_aggregate_consumable(resource: Resource) -> None:
    if resource.resource_type != "consumable":
        raise ValidationError(
            "Aggregate inventory operations are only allowed for consumable resources."
        )


class ResourceService:
    """Safe resource listing, creation, metadata updates, and soft-deactivation."""

    @staticmethod
    def list_resources(
        session: Session,
        *,
        limit: int = 20,
        offset: int = 0,
        resource_type: str | None = None,
        usage_mode: str | None = None,
        requires_approval: bool | None = None,
        is_active: bool | None = None,
        category_id: uuid.UUID | None = None,
        low_stock_only: bool = False,
        out_of_stock_only: bool = False,
        stock_status: str | None = None,
        location: str | None = None,
        min_available_qty: Decimal | None = None,
        max_available_qty: Decimal | None = None,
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
        if (
            min_available_qty is not None
            and max_available_qty is not None
            and min_available_qty > max_available_qty
        ):
            raise ValidationError("min_available_qty cannot exceed max_available_qty.")

        avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
        stmt = select(Resource)
        count_stmt = select(func.count(Resource.id)).select_from(Resource)

        if resource_type is not None and resource_type.strip():
            rt = resource_type.strip()
            stmt = stmt.where(Resource.resource_type == rt)
            count_stmt = count_stmt.where(Resource.resource_type == rt)
        if usage_mode is not None and usage_mode.strip():
            um = usage_mode.strip()
            stmt = stmt.where(Resource.usage_mode == um)
            count_stmt = count_stmt.where(Resource.usage_mode == um)
        if requires_approval is not None:
            stmt = stmt.where(Resource.requires_approval.is_(requires_approval))
            count_stmt = count_stmt.where(Resource.requires_approval.is_(requires_approval))
        if is_active is not None:
            stmt = stmt.where(Resource.is_active.is_(is_active))
            count_stmt = count_stmt.where(Resource.is_active.is_(is_active))
        if category_id is not None:
            stmt = stmt.where(Resource.category_id == category_id)
            count_stmt = count_stmt.where(Resource.category_id == category_id)
        if low_stock_only:
            low_cond = _stock_status_condition("low_stock", avail_expr)
            stmt = stmt.where(low_cond)
            count_stmt = count_stmt.where(low_cond)
        if out_of_stock_only:
            oos_cond = _stock_status_condition("out_of_stock", avail_expr)
            stmt = stmt.where(oos_cond)
            count_stmt = count_stmt.where(oos_cond)
        if stock_status is not None and stock_status.strip():
            ss = stock_status.strip()
            if ss not in ALLOWED_STOCK_STATUSES:
                raise ValidationError(
                    f"Unsupported stock_status '{ss}'. "
                    f"Allowed: {', '.join(sorted(ALLOWED_STOCK_STATUSES))}."
                )
            ss_cond = _stock_status_condition(ss, avail_expr)
            stmt = stmt.where(ss_cond)
            count_stmt = count_stmt.where(ss_cond)
        if location is not None and location.strip():
            loc_pattern = f"%{_escape_like(location.strip())}%"
            loc_cond = Resource.location.ilike(loc_pattern, escape="\\")
            stmt = stmt.where(loc_cond)
            count_stmt = count_stmt.where(loc_cond)
        if min_available_qty is not None:
            stmt = stmt.where(avail_expr >= min_available_qty)
            count_stmt = count_stmt.where(avail_expr >= min_available_qty)
        if max_available_qty is not None:
            stmt = stmt.where(avail_expr <= max_available_qty)
            count_stmt = count_stmt.where(avail_expr <= max_available_qty)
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
        lock_category_hierarchy(session)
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
            select(Category.id, Category.parent_id, Category.is_active).where(
                Category.id == category_id
            )
        ).one_or_none()
        if cat is None:
            raise NotFoundError(f"Category '{category_id}' not found.")
        if not cat.is_active:
            raise ConflictError(
                f"Category '{category_id}' is inactive and cannot accept new resources.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        assert_active_category_ancestors(
            session,
            cat.parent_id,
            inactive_code=ERR_LIFECYCLE_CONFLICT,
            visited={cat.id},
        )

        dup = session.execute(
            select(Resource.id).where(Resource.sku == clean_sku)
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(
                f"Resource with SKU '{clean_sku}' already exists.",
                code=ERR_DUPLICATE_IDENTIFIER,
            )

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
        if category_id is not None:
            lock_category_hierarchy(session)
        require_active_user(session, actor_id, "Actor")
        stmt = select(Resource).where(Resource.id == resource_id).with_for_update()
        if category_id is not None:
            stmt = stmt.execution_options(populate_existing=True)
        res = session.execute(stmt).scalar_one_or_none()
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        if category_id is not None and category_id != res.category_id:
            cat = session.execute(
                select(Category.id, Category.parent_id, Category.is_active).where(
                    Category.id == category_id
                )
            ).one_or_none()
            if cat is None:
                raise NotFoundError(f"Category '{category_id}' not found.")
            if not cat.is_active:
                raise ConflictError(
                    f"Category '{category_id}' is inactive and cannot accept resources.",
                    code=ERR_LIFECYCLE_CONFLICT,
                )
            assert_active_category_ancestors(
                session,
                cat.parent_id,
                inactive_code=ERR_LIFECYCLE_CONFLICT,
                visited={cat.id},
            )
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
                    raise ConflictError(
                        f"Resource with SKU '{clean_sku}' already exists.",
                        code=ERR_DUPLICATE_IDENTIFIER,
                    )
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
                # INV-016: checked while holding the Resource row lock (shared with apply_movement).
                has_movement = session.execute(
                    select(InventoryMovement.id)
                    .where(InventoryMovement.resource_id == res.id)
                    .limit(1)
                ).scalar_one_or_none()
                if has_movement is not None:
                    raise ConflictError(
                        "unit_of_measure cannot be changed after inventory movements "
                        "have been recorded for this resource.",
                        code=ERR_UNIT_IMMUTABLE,
                    )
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
    def reactivate_resource(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str,
    ) -> Resource:
        """Reactivate a soft-deactivated resource without auto-reactivating related records."""
        lock_category_hierarchy(session)
        require_active_user(session, actor_id, "Actor")
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 2000:
            raise ValidationError("reason must be between 1 and 2000 characters.")

        res = session.execute(
            select(Resource)
            .where(Resource.id == resource_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if res is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        if res.is_active:
            return res

        cat = session.execute(
            select(Category.id, Category.parent_id, Category.is_active).where(
                Category.id == res.category_id
            )
        ).one_or_none()
        if cat is None or not cat.is_active:
            raise ConflictError(
                f"Cannot reactivate resource '{res.id}' while its category is inactive.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        assert_active_category_ancestors(
            session,
            cat.parent_id,
            inactive_code=ERR_LIFECYCLE_CONFLICT,
            visited={cat.id},
        )

        res.is_active = True
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="resource.reactivated",
            entity_type="resource",
            entity_id=res.id,
            before_data={"is_active": False},
            after_data={"is_active": True},
            reason=clean_reason,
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
        expected_revision: int | None = None,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement, bool]:
        require_active_user(session, actor_id, "Actor")

        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("Movement reason must be non-empty.")
        clean_ref_type = _clean_optional_ref(reference_type, reference_id)

        norm_delta = normalize_inventory_quantity(quantity_delta, field="quantity")
        if norm_delta == 0:
            raise ValidationError("quantity_delta must be non-zero.")

        scoped_key = (
            format_idempotency_key(f"{movement_type}:{actor_id.hex}", idempotency_key)
            if idempotency_key is not None
            else None
        )
        if scoped_key is not None and len(scoped_key) > 100:
            scoped_key = None  # Durable idempotency_records stores full key up to 128 chars.

        abs_qty = norm_delta.copy_abs()
        res = lock_resources(session, [resource_id], refresh=True)[resource_id]
        if not res.is_active and movement_type in ("stock_receipt", "consumable_adjustment"):
            raise ConflictError(
                f"Resource '{res.id}' is inactive; '{movement_type}' is blocked. "
                "Use physical counts, admin_correction, or loss_write_off for reconciliation.",
                code=ERR_INACTIVE_RESOURCE,
            )
        if expected_revision is not None and int(res.inventory_revision or 0) != expected_revision:
            raise ConflictError(
                f"Stale inventory_revision: expected {expected_revision}, "
                f"current {int(res.inventory_revision or 0)}.",
                code=ERR_STALE_INVENTORY_REVISION,
            )

        _require_aggregate_consumable(res)

        try:
            movement = InventoryService.apply_movement(
                session,
                resource_id=resource_id,
                movement_type=movement_type,
                quantity=abs_qty,
                actor_id=actor_id,
                reason=clean_reason,
                on_hand_delta=norm_delta,
                reference_type=clean_ref_type,
                reference_id=reference_id,
                idempotency_key=scoped_key,
                locked_resource=res,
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
                on_hand_delta=norm_delta,
                reason=clean_reason,
                reference_type=clean_ref_type,
                reference_id=reference_id,
            )
            return res, existing, True

        session.flush()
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
                "on_hand_delta": str(norm_delta),
                "on_hand_qty": str(movement.on_hand_after),
                "reserved_qty": str(movement.reserved_after),
                "allocated_qty": str(movement.allocated_after),
                "unavailable_qty": str(movement.unavailable_after),
                "inventory_revision": str(int(res.inventory_revision or 0)),
                "reason": clean_reason,
            },
            reason=clean_reason,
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
        expected_revision: int | None = None,
        reference_type: str | None = None,
        reference_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement, bool]:
        """Record a positive ``stock_receipt`` movement via ``InventoryService.apply_movement``."""
        norm_qty = normalize_inventory_quantity(quantity, field="quantity")
        if norm_qty <= 0:
            raise ValidationError("Stock receipt quantity must be greater than zero.")
        return ResourceService._apply_stock_operation(
            session,
            resource_id=resource_id,
            actor_id=actor_id,
            movement_type="stock_receipt",
            quantity_delta=norm_qty,
            reason=reason,
            audit_action="inventory.stock_receipt_recorded",
            expected_revision=expected_revision,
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
        expected_revision: int | None = None,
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
        norm_delta = normalize_inventory_quantity(quantity_delta, field="quantity_delta")
        if norm_delta == 0:
            raise ValidationError("quantity_delta must be non-zero.")
        if movement_type == "loss_write_off" and norm_delta > 0:
            raise ValidationError("loss_write_off requires a negative quantity_delta.")
        return ResourceService._apply_stock_operation(
            session,
            resource_id=resource_id,
            actor_id=actor_id,
            movement_type=movement_type,
            quantity_delta=norm_delta,
            reason=reason,
            audit_action="inventory.stock_adjusted",
            expected_revision=expected_revision,
            reference_type=reference_type,
            reference_id=reference_id,
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def record_physical_count(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        counted_quantity: Decimal,
        expected_revision: int,
        reason: str,
        idempotency_key: str | None = None,
    ) -> tuple[Resource, InventoryMovement | None, bool]:
        """Verify physical count under mandatory ``expected_revision`` (INV-002).

        Zero-difference counts emit an audit event with NO movement row and NO
        ``inventory_revision`` increment.
        """
        require_active_user(session, actor_id, "Actor")
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValidationError("Physical count reason must be non-empty.")

        norm_counted = normalize_inventory_quantity(counted_quantity, field="counted_quantity")
        if norm_counted < 0:
            raise ValidationError("counted_quantity cannot be negative.")

        res = lock_resources(session, [resource_id], refresh=True)[resource_id]
        if res.resource_type != "consumable" and norm_counted != norm_counted.to_integral_value():
            raise ValidationError(
                "Non-consumable resources require an integer counted_quantity."
            )
        if int(res.inventory_revision or 0) != expected_revision:
            raise ConflictError(
                f"Stale inventory_revision: expected {expected_revision}, "
                f"current {int(res.inventory_revision or 0)}.",
                code=ERR_STALE_INVENTORY_REVISION,
            )

        _require_aggregate_consumable(res)

        on_hand = normalize_inventory_quantity(res.on_hand_qty, field="on_hand_qty")
        delta = Context(prec=15).subtract(norm_counted, on_hand)
        if delta == 0:
            record_audit_log(
                session,
                actor_id=actor_id,
                action="inventory.physical_count_verified",
                entity_type="resource",
                entity_id=res.id,
                after_data={
                    "counted_quantity": f"{norm_counted:.3f}",
                    "on_hand_qty": f"{res.on_hand_qty:.3f}",
                    "inventory_revision": str(int(res.inventory_revision or 0)),
                    "no_change": True,
                    "reason": clean_reason,
                },
                reason=clean_reason,
            )
            return res, None, True

        movement_type = (
            "consumable_adjustment" if res.resource_type == "consumable" else "admin_correction"
        )
        scoped_key = (
            format_idempotency_key(
                f"{movement_type}:physical_count:{actor_id.hex}", idempotency_key
            )
            if idempotency_key is not None
            else None
        )
        if scoped_key is not None and len(scoped_key) > 100:
            scoped_key = None

        movement = InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type=movement_type,
            quantity=delta.copy_abs(),
            actor_id=actor_id,
            reason=clean_reason,
            on_hand_delta=delta,
            idempotency_key=scoped_key,
            locked_resource=res,
        )
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="inventory.physical_count_adjusted",
            entity_type="resource",
            entity_id=res.id,
            before_data={"on_hand_qty": str(movement.on_hand_before)},
            after_data={
                "movement_id": str(movement.id),
                "movement_type": movement.movement_type,
                "counted_quantity": f"{norm_counted:.3f}",
                "on_hand_delta": f"{delta:.3f}",
                "on_hand_qty": str(movement.on_hand_after),
                "inventory_revision": str(int(res.inventory_revision or 0)),
                "reason": clean_reason,
            },
            reason=clean_reason,
        )
        return res, movement, False
