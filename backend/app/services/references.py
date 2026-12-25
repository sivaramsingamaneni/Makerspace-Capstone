"""Explicit canonical entity and notification type registries (Group F2 / X14b, N3, N6).

NOTE: Service-level validation via this registry does NOT provide PostgreSQL
foreign-key enforcement for polymorphic ``(entity_type, entity_id)`` or
``(reference_type, reference_id)`` columns.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bookings import MachineBooking
from app.models.catalog import Category, Resource, ResourceAsset
from app.models.documents import RagDocument
from app.models.identity import Permission, Role, User, UserSession
from app.models.inventory import InventoryMovement
from app.models.maintenance import DamageReport, MaintenanceRecord
from app.models.projects import Project
from app.models.requests import (
    ResourceAllocation,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
)
from app.services.errors import NotFoundError, ValidationError

ENTITY_MODEL_REGISTRY: dict[str, type[Any]] = {
    "category": Category,
    "damage_report": DamageReport,
    "inventory_movement": InventoryMovement,
    "machine_booking": MachineBooking,
    "maintenance_record": MaintenanceRecord,
    "permission": Permission,
    "project": Project,
    "rag_document": RagDocument,
    "resource": Resource,
    "resource_allocation": ResourceAllocation,
    "resource_asset": ResourceAsset,
    "resource_request": ResourceRequest,
    "resource_request_item": ResourceRequestItem,
    "resource_return": ResourceReturn,
    "role": Role,
    "user": User,
    "user_session": UserSession,
}

# Non-table entity types allowed for global/system-generated audit events with entity_id=None
SYSTEM_ENTITY_TYPES: frozenset[str] = frozenset({"session", "system"})

CANONICAL_ENTITY_TYPES: frozenset[str] = (
    frozenset(ENTITY_MODEL_REGISTRY.keys()) | SYSTEM_ENTITY_TYPES
)
CANONICAL_REFERENCE_TYPES: frozenset[str] = frozenset(ENTITY_MODEL_REGISTRY.keys())

CANONICAL_NOTIFICATION_TYPES: frozenset[str] = frozenset(
    {
        "allocation_created",
        "booking_approved",
        "booking_cancelled",
        "booking_no_show",
        "booking_rejected",
        "damage_report_resolved",
        "damage_report_written_off",
        "project_completed",
        "project_lead_assigned",
        "request_item_approved",
        "request_item_partially_approved",
        "request_item_rejected",
        "reservation_expired",
        "return_recorded",
        "system_notice",
    }
)


def validate_entity_reference(
    session: Session,
    *,
    entity_type: str,
    entity_id: uuid.UUID | None,
    allow_system_without_id: bool = False,
) -> None:
    """Validate canonical entity/reference type and confirm referenced row exists.

    Raises ``ValidationError`` for unknown types or invalid combinations, and
    ``NotFoundError`` when ``entity_id`` does not exist in the corresponding table.
    """
    allowed_types = CANONICAL_ENTITY_TYPES if allow_system_without_id else CANONICAL_REFERENCE_TYPES
    if entity_type not in allowed_types:
        raise ValidationError(f"Unknown canonical entity/reference type: '{entity_type}'.")

    if entity_id is None:
        if not allow_system_without_id:
            raise ValidationError(
                f"entity_id is required when referencing '{entity_type}'."
            )
        return

    model = ENTITY_MODEL_REGISTRY.get(entity_type)
    if model is None:
        raise ValidationError(
            f"System entity type '{entity_type}' cannot carry a database entity_id."
        )

    exists = session.execute(select(model.id).where(model.id == entity_id)).scalar_one_or_none()
    if exists is None:
        raise NotFoundError(f"Referenced {entity_type} '{entity_id}' does not exist.")
