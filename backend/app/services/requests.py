"""Transactional resource request reservation and expiry service (Group A / X1)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Resource
from app.models.projects import ProjectMember
from app.models.requests import RequestReview, ResourceRequest, ResourceRequestItem
from app.services.audit import record_audit_log
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import (
    require_active_resource,
    require_active_user,
    require_open_project,
)
from app.services.inventory import InventoryService, available_quantity, lock_resources
from app.services.notifications import emit_notification

DEFAULT_RESERVATION_EXPIRY_HOURS = 48


def _is_integer_decimal(value: Decimal) -> bool:
    return value == value.to_integral_value()


class RequestService:
    """Pool-level reservation approval and 48-hour expiry sweep.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def approve_request_item(
        session: Session,
        *,
        request_item_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        approve_qty: Decimal,
        reservation_expires_at: datetime | None = None,
        comment: str | None = None,
        idempotency_key: str | None = None,
    ) -> RequestReview:
        """Approve (fully or partially) a request item and reserve pool stock atomically."""
        if approve_qty <= 0:
            raise ValidationError("approve_qty must be greater than zero.")
        require_active_user(session, reviewer_id, "Reviewer")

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

        if request.project_id is not None:
            require_open_project(session, request.project_id)

        if reviewer_id == request.requester_id:
            raise ValidationError("Requesters cannot approve or review their own requests.")
        if item.status not in ("pending", "partially_approved"):
            raise ConflictError(f"Request item in status '{item.status}' cannot be approved.")
        if item.usage_mode not in ("take_away", "both"):
            raise ValidationError("Only take_away or both resources can be reserved via requests.")

        new_approved_qty = item.approved_qty + approve_qty
        if new_approved_qty > item.requested_qty:
            raise ValidationError("Approved quantity cannot exceed requested quantity.")

        resource = lock_resources(session, [item.resource_id])[item.resource_id]
        require_active_resource(resource)
        avail = available_quantity(resource)
        if avail < approve_qty:
            raise InsufficientStockError(
                f"Insufficient stock for resource '{resource.id}': "
                f"available={avail}, requested={approve_qty}."
            )

        now = datetime.now(UTC)
        expiry = reservation_expires_at or (
            now + timedelta(hours=DEFAULT_RESERVATION_EXPIRY_HOURS)
        )
        decision = "approved" if new_approved_qty == item.requested_qty else "partially_approved"
        prev_status = item.status
        prev_approved = item.approved_qty

        item.approved_qty = new_approved_qty
        item.status = decision
        item.reservation_expires_at = expiry

        InventoryService.apply_movement(
            session,
            resource_id=resource.id,
            movement_type="pool_reservation",
            quantity=approve_qty,
            reserved_delta=approve_qty,
            actor_id=reviewer_id,
            reason=f"Pool reservation for request item {item.id}",
            reference_type="resource_request_item",
            reference_id=item.id,
            idempotency_key=idempotency_key,
            locked_resource=resource,
        )

        review = RequestReview(
            request_id=request.id,
            requester_id=request.requester_id,
            request_item_id=item.id,
            reviewer_id=reviewer_id,
            decision=decision,
            approved_qty=approve_qty,
            comment=comment,
        )
        session.add(review)

        record_audit_log(
            session,
            actor_id=reviewer_id,
            action=f"request_item.{decision}",
            entity_type="resource_request_item",
            entity_id=item.id,
            before_data={"status": prev_status, "approved_qty": str(prev_approved)},
            after_data={"status": decision, "approved_qty": str(new_approved_qty)},
            reason=comment,
        )
        emit_notification(
            session,
            recipient_id=request.requester_id,
            notification_type=f"request_item_{decision}",
            title="Resource Request Approved",
            message=f"{approve_qty} unit(s) approved and reserved for your request.",
            reference_type="resource_request",
            reference_id=request.id,
            dedupe_key=f"req-approve:{item.id}:{new_approved_qty}",
        )
        return review

    @staticmethod
    def expire_due_reservations(
        session: Session,
        *,
        system_actor_id: uuid.UUID,
        now: datetime | None = None,
        limit: int = 100,
    ) -> list[uuid.UUID]:
        """Release uncollected pool reservations past ``reservation_expires_at``."""
        cutoff = now or datetime.now(UTC)
        due_items = (
            session.execute(
                select(ResourceRequestItem)
                .where(
                    ResourceRequestItem.status.in_(
                        ("approved", "partially_approved", "partially_allocated")
                    ),
                    ResourceRequestItem.reservation_expires_at.is_not(None),
                    ResourceRequestItem.reservation_expires_at <= cutoff,
                )
                .order_by(ResourceRequestItem.id.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            .scalars()
            .all()
        )
        if not due_items:
            return []

        locked_resources = lock_resources(session, [item.resource_id for item in due_items])
        expired_ids: list[uuid.UUID] = []

        for item in due_items:
            uncollected = item.approved_qty - item.allocated_qty - item.released_qty
            if uncollected <= 0:
                continue
            resource = locked_resources[item.resource_id]
            prev_status = item.status
            item.released_qty = item.released_qty + uncollected
            item.expired_at = cutoff
            item.status = "expired" if item.allocated_qty == 0 else "partially_allocated"

            InventoryService.apply_movement(
                session,
                resource_id=resource.id,
                movement_type="reservation_release",
                quantity=uncollected,
                reserved_delta=-uncollected,
                actor_id=system_actor_id,
                reason=f"Reservation expired for request item {item.id}",
                reference_type="resource_request_item",
                reference_id=item.id,
                idempotency_key=f"expire:{item.id}:{item.released_qty}",
                locked_resource=resource,
            )
            record_audit_log(
                session,
                actor_id=system_actor_id,
                action="request_item.reservation_expired",
                entity_type="resource_request_item",
                entity_id=item.id,
                before_data={"status": prev_status},
                after_data={"status": item.status, "released_qty": str(item.released_qty)},
                reason="Automatic reservation expiry sweep",
            )
            emit_notification(
                session,
                recipient_id=item.requester_id,
                notification_type="reservation_expired",
                title="Reservation Expired",
                message=f"Uncollected reservation of {uncollected} unit(s) has expired.",
                reference_type="resource_request",
                reference_id=item.request_id,
                dedupe_key=f"req-expire:{item.id}",
            )
            expired_ids.append(item.id)

        return expired_ids

    @staticmethod
    def create_request(
        session: Session,
        *,
        requester_id: uuid.UUID,
        items: list[tuple[uuid.UUID, Decimal]],
        project_id: uuid.UUID | None = None,
        purpose: str | None = None,
        needed_from: datetime | None = None,
        needed_until: datetime | None = None,
    ) -> ResourceRequest:
        """Create a submitted ``ResourceRequest`` with validated line items."""
        if not items:
            raise ValidationError("At least one request item is required.")
        if needed_from is not None and needed_until is not None and needed_until < needed_from:
            raise ValidationError("needed_until cannot precede needed_from.")

        require_active_user(session, requester_id, "Requester")

        if project_id is not None:
            project = require_open_project(session, project_id)
            if project.lead_id != requester_id:
                is_member = session.execute(
                    select(ProjectMember.id).where(
                        ProjectMember.project_id == project.id,
                        ProjectMember.user_id == requester_id,
                        ProjectMember.is_active.is_(True),
                    )
                ).scalar_one_or_none()
                if is_member is None:
                    raise AuthorizationError(
                        "You must be an active member or lead of the project to request resources."
                    )

        seen_resource_ids: set[uuid.UUID] = set()
        for res_id, qty in items:
            if res_id in seen_resource_ids:
                raise ValidationError(f"Duplicate resource_id in request: '{res_id}'.")
            if qty <= 0:
                raise ValidationError("requested_qty must be greater than zero.")
            seen_resource_ids.add(res_id)

        resources = {
            r.id: r
            for r in session.execute(
                select(Resource).where(Resource.id.in_(list(seen_resource_ids)))
            )
            .scalars()
            .all()
        }
        for res_id, qty in items:
            resource = resources.get(res_id)
            if resource is None:
                raise NotFoundError(f"Resource '{res_id}' not found.")
            if not resource.is_active:
                raise ConflictError(f"Resource '{res_id}' is inactive.")
            if resource.usage_mode not in ("take_away", "both"):
                raise ValidationError(
                    f"Resource '{res_id}' is onsite_only and cannot be requested for take-away."
                )
            if resource.resource_type != "consumable" and not _is_integer_decimal(qty):
                raise ValidationError(
                    f"Non-consumable resource '{res_id}' requires an integer requested_qty."
                )

        now = datetime.now(UTC)
        request = ResourceRequest(
            request_number=f"REQ-{uuid.uuid4().hex[:12].upper()}",
            requester_id=requester_id,
            project_id=project_id,
            status="submitted",
            purpose=purpose.strip() if purpose and purpose.strip() else None,
            needed_from=needed_from,
            needed_until=needed_until,
            submitted_at=now,
        )
        session.add(request)
        session.flush()

        for res_id, qty in items:
            resource = resources[res_id]
            session.add(
                ResourceRequestItem(
                    request_id=request.id,
                    requester_id=requester_id,
                    resource_id=resource.id,
                    resource_type=resource.resource_type,
                    usage_mode=resource.usage_mode,
                    requested_qty=qty,
                    status="pending",
                )
            )
        session.flush()

        record_audit_log(
            session,
            actor_id=requester_id,
            action="request.created",
            entity_type="resource_request",
            entity_id=request.id,
            after_data={
                "request_number": request.request_number,
                "item_count": len(items),
                "project_id": str(project_id) if project_id else None,
            },
        )
        return request

    @staticmethod
    def reject_request_item(
        session: Session,
        *,
        request_item_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        comment: str | None = None,
    ) -> RequestReview:
        """Reject a pending request item; blocks self-review."""
        require_active_user(session, reviewer_id, "Reviewer")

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

        if reviewer_id == request.requester_id:
            raise AuthorizationError("Requesters cannot reject or review their own requests.")
        if item.status != "pending":
            raise ConflictError(f"Request item in status '{item.status}' cannot be rejected.")

        item.status = "rejected"
        review = RequestReview(
            request_id=request.id,
            requester_id=request.requester_id,
            request_item_id=item.id,
            reviewer_id=reviewer_id,
            decision="rejected",
            approved_qty=Decimal(0),
            comment=comment,
        )
        session.add(review)
        session.flush()

        record_audit_log(
            session,
            actor_id=reviewer_id,
            action="request_item.rejected",
            entity_type="resource_request_item",
            entity_id=item.id,
            before_data={"status": "pending"},
            after_data={"status": "rejected"},
            reason=comment,
        )
        emit_notification(
            session,
            recipient_id=request.requester_id,
            notification_type="request_item_rejected",
            title="Resource Request Rejected",
            message="A requested resource line item has been rejected.",
            reference_type="resource_request",
            reference_id=request.id,
            dedupe_key=f"req-reject:{item.id}",
        )
        return review

    @staticmethod
    def cancel_request(
        session: Session,
        *,
        request_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str | None = None,
    ) -> ResourceRequest:
        """Cancel a request and release any uncollected pool reservations atomically."""
        require_active_user(session, actor_id, "Actor")
        request = session.execute(
            select(ResourceRequest).where(ResourceRequest.id == request_id).with_for_update()
        ).scalar_one_or_none()
        if request is None:
            raise NotFoundError(f"Request '{request_id}' not found.")
        if request.status in ("cancelled", "closed", "allocated", "expired"):
            raise ConflictError(f"Request in status '{request.status}' cannot be cancelled.")

        items = (
            session.execute(
                select(ResourceRequestItem)
                .where(ResourceRequestItem.request_id == request.id)
                .order_by(ResourceRequestItem.id.asc())
                .with_for_update()
            )
            .scalars()
            .all()
        )
        if any(item.allocated_qty > 0 for item in items):
            raise ConflictError(
                "Cannot cancel a request after one or more items have been allocated."
            )

        res_ids_to_lock = [
            item.resource_id
            for item in items
            if item.approved_qty - item.allocated_qty - item.released_qty > 0
        ]
        locked_resources = lock_resources(session, res_ids_to_lock) if res_ids_to_lock else {}

        for item in items:
            uncollected = item.approved_qty - item.allocated_qty - item.released_qty
            if uncollected > 0:
                resource = locked_resources[item.resource_id]
                item.released_qty = item.released_qty + uncollected
                InventoryService.apply_movement(
                    session,
                    resource_id=resource.id,
                    movement_type="reservation_release",
                    quantity=uncollected,
                    reserved_delta=-uncollected,
                    actor_id=actor_id,
                    reason=reason or f"Request {request.request_number} cancelled",
                    reference_type="resource_request_item",
                    reference_id=item.id,
                    idempotency_key=f"cancel:{item.id}:{item.released_qty}",
                    locked_resource=resource,
                )
            if item.status in ("pending", "approved", "partially_approved"):
                item.status = "cancelled"

        prev_status = request.status
        request.status = "cancelled"
        session.flush()

        record_audit_log(
            session,
            actor_id=actor_id,
            action="request.cancelled",
            entity_type="resource_request",
            entity_id=request.id,
            before_data={"status": prev_status},
            after_data={"status": "cancelled"},
            reason=reason,
        )
        return request
