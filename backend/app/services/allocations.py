"""Transactional resource checkout/allocation service (Group A / X1, X10, X17, F10)."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import ResourceAsset
from app.models.requests import ResourceAllocation, ResourceRequest, ResourceRequestItem
from app.services.audit import record_audit_log
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import (
    NON_OPERATIONAL_CONDITIONS,
    require_active_resource,
    require_active_user,
    require_open_project,
)
from app.services.inventory import (
    InventoryService,
    available_quantity,
    format_idempotency_key,
    lock_resources,
)
from app.services.notifications import emit_notification


def _check_allocation_idempotency(session: Session, scoped_key: str | None) -> None:
    if scoped_key is None:
        return
    existing = session.execute(
        select(ResourceAllocation.id).where(ResourceAllocation.idempotency_key == scoped_key)
    ).scalar_one_or_none()
    if existing is not None:
        raise DuplicateOperationError(
            f"Allocation with idempotency key '{scoped_key}' already exists."
        )


def _lock_and_claim_asset(
    session: Session,
    *,
    asset_id: uuid.UUID,
    resource_id: uuid.UUID,
    resource_type: str,
    allocated_qty: Decimal,
    allowed_statuses: tuple[str, ...],
) -> ResourceAsset:
    if resource_type == "consumable":
        raise ValidationError("Consumable allocations cannot specify an asset_id.")
    if allocated_qty != Decimal(1):
        raise ValidationError("Serialized asset allocations must have allocated_qty == 1.")

    asset = session.execute(
        select(ResourceAsset)
        .where(ResourceAsset.id == asset_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if asset is None:
        raise NotFoundError(f"Asset '{asset_id}' not found.")
    if asset.resource_id != resource_id:
        raise ValidationError("Asset does not belong to the requested resource.")
    if asset.status not in allowed_statuses:
        raise ConflictError(
            f"Asset '{asset.id}' in status '{asset.status}' is not eligible for allocation."
        )

    active_alloc = session.execute(
        select(ResourceAllocation.id).where(
            ResourceAllocation.asset_id == asset.id,
            ResourceAllocation.status.in_(("active", "partially_returned")),
        )
    ).scalar_one_or_none()
    if active_alloc is not None:
        raise ConflictError(f"Asset '{asset.id}' already has an active allocation.")

    if asset.condition in NON_OPERATIONAL_CONDITIONS:
        raise ConflictError(
            f"Asset '{asset.id}' in condition '{asset.condition}' is not eligible for allocation."
        )

    asset.status = "allocated"
    return asset


class AllocationService:
    """Safe request-backed and direct staff checkout operations.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def checkout_request_item(
        session: Session,
        *,
        request_item_id: uuid.UUID,
        allocated_by: uuid.UUID,
        allocated_qty: Decimal,
        asset_id: uuid.UUID | None = None,
        due_at: datetime | None = None,
        notes: str | None = None,
        idempotency_key: str | None = None,
    ) -> ResourceAllocation:
        """Convert reserved pool quantity into a request-backed ``ResourceAllocation``."""
        if allocated_qty <= 0:
            raise ValidationError("allocated_qty must be greater than zero.")
        require_active_user(session, allocated_by, "Staff")

        scoped_key = format_idempotency_key("checkout_request", idempotency_key)
        _check_allocation_idempotency(session, scoped_key)

        item = session.execute(
            select(ResourceRequestItem)
            .where(ResourceRequestItem.id == request_item_id)
            .with_for_update()
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError(f"Request item '{request_item_id}' not found.")

        request = session.execute(
            select(ResourceRequest).where(ResourceRequest.id == item.request_id)
        ).scalar_one()
        require_active_user(session, request.requester_id, "Requester")
        if request.project_id is not None:
            require_open_project(session, request.project_id)

        if item.status not in ("approved", "partially_approved", "partially_allocated"):
            raise ConflictError(f"Request item in status '{item.status}' cannot be allocated.")
        if item.usage_mode not in ("take_away", "both"):
            raise ValidationError("onsite_only resources cannot be checked out.")

        remaining_reserved = item.approved_qty - item.allocated_qty - item.released_qty
        if allocated_qty > remaining_reserved:
            raise ConflictError(
                f"Requested checkout {allocated_qty} exceeds remaining reserved "
                f"quantity {remaining_reserved}."
            )

        resource = lock_resources(
            session, [item.resource_id], refresh=True, no_key_update=asset_id is not None
        )[item.resource_id]
        if asset_id is not None:
            _lock_and_claim_asset(
                session,
                asset_id=asset_id,
                resource_id=resource.id,
                resource_type=resource.resource_type,
                allocated_qty=allocated_qty,
                allowed_statuses=("available", "reserved"),
            )

        item.allocated_qty = item.allocated_qty + allocated_qty
        if item.allocated_qty + item.released_qty == item.approved_qty:
            item.status = "allocated"
        else:
            item.status = "partially_allocated"

        # Copy request.project_id unconditionally (X10 / F6)
        allocation = ResourceAllocation(
            allocation_source="request",
            request_item_id=item.id,
            project_id=request.project_id,
            resource_id=resource.id,
            resource_type=resource.resource_type,
            usage_mode=resource.usage_mode,
            asset_id=asset_id,
            allocated_by=allocated_by,
            allocated_to=request.requester_id,
            allocated_qty=allocated_qty,
            status="consumed" if resource.resource_type == "consumable" else "active",
            idempotency_key=scoped_key,
            due_at=due_at,
            notes=notes,
        )
        session.add(allocation)
        session.flush()

        is_consumable = resource.resource_type == "consumable"
        InventoryService.apply_movement(
            session,
            resource_id=resource.id,
            asset_id=asset_id,
            movement_type="consumable_issue" if is_consumable else "checkout_allocation",
            quantity=allocated_qty,
            on_hand_delta=-allocated_qty,
            reserved_delta=-allocated_qty,
            allocated_delta=Decimal(0) if is_consumable else allocated_qty,
            actor_id=allocated_by,
            reason=f"Checkout for request item {item.id}",
            reference_type="resource_allocation",
            reference_id=allocation.id,
            idempotency_key=scoped_key,
            locked_resource=resource,
        )

        record_audit_log(
            session,
            actor_id=allocated_by,
            action="allocation.request_checkout",
            entity_type="resource_allocation",
            entity_id=allocation.id,
            after_data={
                "resource_id": str(resource.id),
                "allocated_qty": str(allocated_qty),
                "project_id": str(request.project_id) if request.project_id else None,
            },
            reason=notes,
        )
        emit_notification(
            session,
            recipient_id=request.requester_id,
            notification_type="allocation_created",
            title="Resource Checked Out",
            message=f"{allocated_qty} unit(s) have been allocated to you.",
            reference_type="resource_allocation",
            reference_id=allocation.id,
            dedupe_key=f"alloc-created:{allocation.id}",
        )
        return allocation

    @staticmethod
    def create_direct_allocation(
        session: Session,
        *,
        resource_id: uuid.UUID,
        allocated_by: uuid.UUID,
        allocated_to: uuid.UUID,
        allocated_qty: Decimal,
        notes: str,
        asset_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        due_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> ResourceAllocation:
        """Issue stock directly without a prior student request."""
        if allocated_qty <= 0:
            raise ValidationError("allocated_qty must be greater than zero.")
        if not notes or not notes.strip():
            raise ValidationError("Direct staff allocations require a non-empty reason in notes.")
        require_active_user(session, allocated_by, "Staff")
        require_active_user(session, allocated_to, "Recipient")
        if project_id is not None:
            require_open_project(session, project_id)

        scoped_key = format_idempotency_key("checkout_direct", idempotency_key)
        _check_allocation_idempotency(session, scoped_key)

        resource = lock_resources(
            session, [resource_id], refresh=True, no_key_update=asset_id is not None
        )[resource_id]
        require_active_resource(resource)
        if resource.usage_mode not in ("take_away", "both"):
            raise ValidationError("onsite_only resources cannot be allocated for take-away.")
        if available_quantity(resource) < allocated_qty:
            raise InsufficientStockError(
                f"Insufficient stock for resource '{resource.id}': "
                f"available={available_quantity(resource)}, requested={allocated_qty}."
            )

        if asset_id is not None:
            _lock_and_claim_asset(
                session,
                asset_id=asset_id,
                resource_id=resource.id,
                resource_type=resource.resource_type,
                allocated_qty=allocated_qty,
                allowed_statuses=("available",),
            )

        allocation = ResourceAllocation(
            allocation_source="direct_staff",
            request_item_id=None,
            project_id=project_id,
            resource_id=resource.id,
            resource_type=resource.resource_type,
            usage_mode=resource.usage_mode,
            asset_id=asset_id,
            allocated_by=allocated_by,
            allocated_to=allocated_to,
            allocated_qty=allocated_qty,
            status="consumed" if resource.resource_type == "consumable" else "active",
            idempotency_key=scoped_key,
            due_at=due_at,
            notes=notes.strip(),
        )
        session.add(allocation)
        session.flush()

        is_consumable = resource.resource_type == "consumable"
        InventoryService.apply_movement(
            session,
            resource_id=resource.id,
            asset_id=asset_id,
            movement_type="consumable_issue" if is_consumable else "checkout_allocation",
            quantity=allocated_qty,
            on_hand_delta=-allocated_qty,
            allocated_delta=Decimal(0) if is_consumable else allocated_qty,
            actor_id=allocated_by,
            reason=notes.strip(),
            reference_type="resource_allocation",
            reference_id=allocation.id,
            idempotency_key=scoped_key,
            locked_resource=resource,
        )

        record_audit_log(
            session,
            actor_id=allocated_by,
            action="allocation.direct_staff",
            entity_type="resource_allocation",
            entity_id=allocation.id,
            after_data={
                "resource_id": str(resource.id),
                "allocated_to": str(allocated_to),
                "allocated_qty": str(allocated_qty),
            },
            reason=notes.strip(),
        )
        emit_notification(
            session,
            recipient_id=allocated_to,
            notification_type="allocation_created",
            title="Resource Allocated",
            message=f"{allocated_qty} unit(s) were directly allocated to you by staff.",
            reference_type="resource_allocation",
            reference_id=allocation.id,
            dedupe_key=f"alloc-created:{allocation.id}",
        )
        return allocation
