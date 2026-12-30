"""Transactional return service handling normal, damaged, and lost returns (Group A)."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.catalog import ResourceAsset
from app.models.requests import RETURN_CONDITIONS, ResourceAllocation, ResourceReturn
from app.services.audit import record_audit_log
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import NON_OPERATIONAL_CONDITIONS, require_active_user
from app.services.inventory import InventoryService, format_idempotency_key, lock_resources
from app.services.notifications import emit_notification


class ReturnService:
    """Safe partial/full returns with strict serialized-asset and lost-item handling.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def record_return(
        session: Session,
        *,
        allocation_id: uuid.UUID,
        received_by: uuid.UUID,
        returned_qty: Decimal,
        return_condition: str,
        asset_id: uuid.UUID | None = None,
        verified_unopened: bool = False,
        verified_by: uuid.UUID | None = None,
        verified_at: datetime | None = None,
        notes: str | None = None,
        idempotency_key: str | None = None,
    ) -> ResourceReturn:
        """Process a physical return, damage/maintenance return, or lost-item report."""
        if returned_qty <= 0:
            raise ValidationError("returned_qty must be greater than zero.")
        if return_condition not in RETURN_CONDITIONS:
            raise ValidationError(f"Invalid return_condition: '{return_condition}'.")
        require_active_user(session, received_by, "Staff")

        scoped_key = format_idempotency_key("return", idempotency_key)
        if scoped_key is not None:
            existing = session.execute(
                select(ResourceReturn.id).where(ResourceReturn.idempotency_key == scoped_key)
            ).scalar_one_or_none()
            if existing is not None:
                raise DuplicateOperationError(
                    f"Return with idempotency key '{scoped_key}' already exists."
                )

        # Serialize returns without blocking the allocation FK check in damage
        # intake that already holds the asset lock. Returns do not change allocation keys.
        allocation = session.execute(
            select(ResourceAllocation)
            .where(ResourceAllocation.id == allocation_id)
            .with_for_update(key_share=asset_id is not None)
        ).scalar_one_or_none()
        if allocation is None:
            raise NotFoundError(f"Allocation '{allocation_id}' not found.")

        # Enforce serialized asset consistency against PostgreSQL MATCH SIMPLE gap (X2a / F2)
        if allocation.asset_id is not None:
            if asset_id is None:
                raise ValidationError(
                    "Asset-less returns are not permitted for serialized allocations."
                )
            if asset_id != allocation.asset_id:
                raise ValidationError("Returned asset_id does not match the allocation's asset_id.")
            if returned_qty != Decimal(1):
                raise ValidationError("Serialized asset returns must have returned_qty == 1.")
        elif asset_id is not None:
            raise ValidationError("Non-serialized allocations cannot specify a returned asset_id.")

        if allocation.resource_type == "consumable":
            if return_condition != "unused_consumable":
                raise ValidationError(
                    "Consumable returns must use return_condition='unused_consumable'."
                )
            if not (verified_unopened and verified_by is not None and verified_at is not None):
                raise ValidationError(
                    "Unused consumable returns require verified_unopened=True, "
                    "verified_by, and verified_at."
                )

        existing_sum = session.execute(
            select(func.coalesce(func.sum(ResourceReturn.returned_qty), 0)).where(
                ResourceReturn.allocation_id == allocation.id
            )
        ).scalar_one()
        remaining_by_counters = (
            allocation.allocated_qty - allocation.returned_qty - allocation.lost_qty
        )
        remaining_by_rows = allocation.allocated_qty - Decimal(existing_sum)
        remaining = min(remaining_by_counters, remaining_by_rows)
        if returned_qty > remaining:
            raise ConflictError(
                f"Return quantity {returned_qty} exceeds remaining returnable quantity {remaining}."
            )

        resource = lock_resources(
            session, [allocation.resource_id], no_key_update=asset_id is not None
        )[allocation.resource_id]
        asset: ResourceAsset | None = None
        if asset_id is not None:
            asset = session.execute(
                select(ResourceAsset).where(ResourceAsset.id == asset_id).with_for_update()
            ).scalar_one_or_none()
            if asset is None or asset.resource_id != resource.id:
                raise NotFoundError(f"Asset '{asset_id}' not found for resource '{resource.id}'.")

        ret = ResourceReturn(
            allocation_id=allocation.id,
            resource_id=allocation.resource_id,
            resource_type=allocation.resource_type,
            asset_id=asset_id,
            received_by=received_by,
            returned_qty=returned_qty,
            return_condition=return_condition,
            verified_unopened=verified_unopened,
            verified_by=verified_by,
            verified_at=verified_at,
            idempotency_key=scoped_key,
            notes=notes,
        )
        session.add(ret)
        session.flush()

        prev_status = allocation.status
        on_hand_delta = Decimal(0)
        allocated_delta = Decimal(0)
        unavailable_delta = Decimal(0)

        if return_condition == "lost":
            # P0 / X11 / F4: route to lost_qty, NEVER returned_qty or on_hand_qty
            allocation.lost_qty = allocation.lost_qty + returned_qty
            allocated_delta = -returned_qty
            movement_type = "loss_write_off"
            if asset is not None:
                asset.status = "lost"
        elif return_condition in ("damaged", "needs_maintenance"):
            allocation.returned_qty = allocation.returned_qty + returned_qty
            on_hand_delta = returned_qty
            unavailable_delta = returned_qty
            allocated_delta = -returned_qty
            movement_type = "damage_mark_unavailable"
            if asset is not None:
                asset.status = "damaged" if return_condition == "damaged" else "maintenance"
                if return_condition == "damaged":
                    asset.condition = "damaged"
        elif return_condition == "unused_consumable":
            allocation.returned_qty = allocation.returned_qty + returned_qty
            on_hand_delta = returned_qty
            movement_type = "consumable_adjustment"
        else:
            # return_condition == "good"
            if asset is not None and asset.condition in NON_OPERATIONAL_CONDITIONS:
                raise ConflictError(
                    f"Asset '{asset.id}' in condition '{asset.condition}' cannot be returned "
                    "as 'good'; use damage or maintenance workflow to clear its condition."
                )
            allocation.returned_qty = allocation.returned_qty + returned_qty
            on_hand_delta = returned_qty
            allocated_delta = -returned_qty
            movement_type = "physical_return"
            if asset is not None:
                asset.status = "available"

        if allocation.returned_qty + allocation.lost_qty == allocation.allocated_qty:
            allocation.status = (
                "lost" if allocation.lost_qty == allocation.allocated_qty else "returned"
            )
        else:
            allocation.status = "partially_returned"

        InventoryService.apply_movement(
            session,
            resource_id=resource.id,
            asset_id=asset_id,
            movement_type=movement_type,
            quantity=returned_qty,
            on_hand_delta=on_hand_delta,
            allocated_delta=allocated_delta,
            unavailable_delta=unavailable_delta,
            actor_id=received_by,
            reason=notes.strip() if notes and notes.strip() else f"Return ({return_condition})",
            reference_type="resource_return",
            reference_id=ret.id,
            idempotency_key=scoped_key,
            locked_resource=resource,
        )

        record_audit_log(
            session,
            actor_id=received_by,
            action=f"allocation.return_{return_condition}",
            entity_type="resource_return",
            entity_id=ret.id,
            before_data={"allocation_status": prev_status},
            after_data={
                "allocation_status": allocation.status,
                "returned_qty": str(allocation.returned_qty),
                "lost_qty": str(allocation.lost_qty),
            },
            reason=notes,
        )
        emit_notification(
            session,
            recipient_id=allocation.allocated_to,
            notification_type="return_recorded",
            title="Return Recorded",
            message=f"{returned_qty} unit(s) recorded with condition '{return_condition}'.",
            reference_type="resource_allocation",
            reference_id=allocation.id,
            dedupe_key=f"return-recorded:{ret.id}",
        )
        return ret
