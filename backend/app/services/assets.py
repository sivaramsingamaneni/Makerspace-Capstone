"""Serialized ResourceAsset registration, metadata update, and retirement service.

Phase 4, Task 5: preserves hybrid tracking (consumables remain quantity-based;
serialized assets always have ``quantity = 1``), reuses
``InventoryService.apply_movement()``, ``lock_resources()``, and ``lock_assets()``.
Never hard-deletes assets and never bypasses allocation/booking/damage/maintenance
lifecycle workflows.
"""

import uuid
from datetime import date
from decimal import Context, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bookings import MachineBooking
from app.models.catalog import MAX_BOOKING_DURATION_MINUTES, Resource, ResourceAsset
from app.models.inventory import InventoryMovement
from app.models.maintenance import DamageReport, MaintenanceRecord
from app.models.requests import ResourceAllocation
from app.services.audit import record_audit_log
from app.services.errors import (
    ERR_DUPLICATE_IDENTIFIER,
    ERR_LIFECYCLE_CONFLICT,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import (
    BOOKABLE_USAGE_MODES,
    NON_OPERATIONAL_CONDITIONS,
    lock_assets,
    require_active_resource,
    require_active_user,
)
from app.services.inventory import InventoryService, format_idempotency_key, lock_resources
from app.services.inventory_numbers import normalize_inventory_quantity

_UNSET: Any = object()

SERIALIZED_RESOURCE_TYPES: frozenset[str] = frozenset({"asset", "reusable_tool"})
REGISTRATION_CONDITIONS: frozenset[str] = frozenset({"new", "good", "fair"})
VALID_CONDITIONS: frozenset[str] = frozenset({"new", "good", "fair", "damaged", "unusable"})
TERMINAL_ASSET_STATUSES: frozenset[str] = frozenset({"retired", "lost"})

ACTIVE_ALLOCATION_STATUSES = ("active", "partially_returned")
ACTIVE_BOOKING_STATUSES = ("pending", "approved", "checked_in")
ACTIVE_MAINTENANCE_STATUSES = ("planned", "in_progress")
UNRESOLVED_DAMAGE_STATUSES = ("open", "investigating", "repairing")


def _clean_required(raw: str, field: str, max_len: int) -> str:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > max_len:
        raise ValidationError(f"{field} must be between 1 and {max_len} characters.")
    return cleaned


def _clean_optional(raw: str | None, field: str, max_len: int) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValidationError(f"{field} must be at most {max_len} characters.")
    return cleaned


def _validate_bookability(
    *,
    usage_mode: str,
    is_bookable: bool,
    max_booking_duration_minutes: int | None,
) -> None:
    if is_bookable and usage_mode not in BOOKABLE_USAGE_MODES:
        raise ValidationError(
            f"Asset with usage_mode '{usage_mode}' cannot be marked bookable."
        )
    if not is_bookable and max_booking_duration_minutes is not None:
        raise ValidationError(
            "max_booking_duration_minutes must be null when is_bookable is false."
        )
    if max_booking_duration_minutes is not None and max_booking_duration_minutes <= 0:
        raise ValidationError("max_booking_duration_minutes must be greater than zero.")
    if max_booking_duration_minutes is not None and (
        max_booking_duration_minutes > MAX_BOOKING_DURATION_MINUTES
    ):
        raise ValidationError(
            f"max_booking_duration_minutes cannot exceed {MAX_BOOKING_DURATION_MINUTES}."
        )


class AssetService:
    """Transactional registration, metadata update, and retirement for ``ResourceAsset``."""

    @staticmethod
    def register_asset(
        session: Session,
        *,
        resource_id: uuid.UUID,
        actor_id: uuid.UUID,
        asset_tag: str,
        serial_number: str | None = None,
        condition: str = "good",
        is_bookable: bool = False,
        max_booking_duration_minutes: int | None = None,
        location: str | None = None,
        purchased_at: date | None = None,
        notes: str | None = None,
        reason: str = "Initial serialized asset registration",
        idempotency_key: str | None = None,
    ) -> tuple[ResourceAsset, Resource, InventoryMovement]:
        """Register one serialized asset (``qty = 1``) with a ``stock_receipt`` ledger entry."""
        require_active_user(session, actor_id, "Actor")

        clean_tag = _clean_required(asset_tag, "asset_tag", 64)
        clean_serial = _clean_optional(serial_number, "serial_number", 100)
        clean_loc = _clean_optional(location, "location", 150)
        clean_notes = _clean_optional(notes, "notes", 2000)
        clean_reason = _clean_required(reason, "reason", 2000)

        if condition not in REGISTRATION_CONDITIONS:
            raise ValidationError(
                f"Initial condition must be one of {sorted(REGISTRATION_CONDITIONS)} "
                "for newly registered available assets."
            )

        scoped_key = (
            format_idempotency_key(
                f"stock_receipt:asset_register:{actor_id.hex}", idempotency_key
            )
            if idempotency_key is not None
            else None
        )
        if scoped_key is not None and len(scoped_key) > 100:
            scoped_key = None  # Durable idempotency_records stores full key up to 128 chars.

        res = lock_resources(session, [resource_id], refresh=True)[resource_id]
        require_active_resource(res)
        if res.resource_type not in SERIALIZED_RESOURCE_TYPES:
            raise ValidationError(
                "Serialized assets can only be registered under 'asset' or 'reusable_tool' "
                "resources, not 'consumable'."
            )

        _validate_bookability(
            usage_mode=res.usage_mode,
            is_bookable=is_bookable,
            max_booking_duration_minutes=max_booking_duration_minutes,
        )

        dup_tag = session.execute(
            select(ResourceAsset.id).where(ResourceAsset.asset_tag == clean_tag)
        ).scalar_one_or_none()
        if dup_tag is not None:
            raise ConflictError(
                f"Asset with asset_tag '{clean_tag}' already exists.",
                code=ERR_DUPLICATE_IDENTIFIER,
            )

        if clean_serial is not None:
            dup_serial = session.execute(
                select(ResourceAsset.id).where(ResourceAsset.serial_number == clean_serial)
            ).scalar_one_or_none()
            if dup_serial is not None:
                raise ConflictError(
                    f"Asset with serial_number '{clean_serial}' already exists.",
                    code=ERR_DUPLICATE_IDENTIFIER,
                )

        # The asset needs an ID before its ledger row can be built. Reject overflow
        # on the locked resource before inserting the asset.
        on_hand = normalize_inventory_quantity(res.on_hand_qty, field="on_hand_qty")
        normalize_inventory_quantity(
            Context(prec=15).add(on_hand, Decimal(1)), field="Resulting on_hand_qty"
        )
        asset = ResourceAsset(
            resource_id=res.id,
            resource_type=res.resource_type,
            usage_mode=res.usage_mode,
            asset_tag=clean_tag,
            serial_number=clean_serial,
            status="available",
            condition=condition,
            is_bookable=is_bookable,
            max_booking_duration_minutes=max_booking_duration_minutes,
            location=clean_loc,
            purchased_at=purchased_at,
            notes=clean_notes,
        )
        session.add(asset)
        session.flush()

        movement = InventoryService.apply_movement(
            session,
            resource_id=res.id,
            asset_id=asset.id,
            movement_type="stock_receipt",
            quantity=Decimal(1),
            on_hand_delta=Decimal(1),
            actor_id=actor_id,
            reason=clean_reason,
            idempotency_key=scoped_key,
            locked_resource=res,
        )
        session.flush()

        record_audit_log(
            session,
            actor_id=actor_id,
            action="asset.registered",
            entity_type="resource_asset",
            entity_id=asset.id,
            after_data={
                "resource_id": str(res.id),
                "asset_tag": asset.asset_tag,
                "serial_number": asset.serial_number,
                "status": asset.status,
                "condition": asset.condition,
                "is_bookable": asset.is_bookable,
                "max_booking_duration_minutes": asset.max_booking_duration_minutes,
                "movement_id": str(movement.id),
                "on_hand_qty": str(res.on_hand_qty),
            },
        )
        return asset, res, movement

    @staticmethod
    def update_asset_metadata(
        session: Session,
        *,
        asset_id: uuid.UUID,
        actor_id: uuid.UUID,
        asset_tag: str | None = None,
        serial_number: Any = _UNSET,
        condition: str | None = None,
        is_bookable: bool | None = None,
        max_booking_duration_minutes: Any = _UNSET,
        location: Any = _UNSET,
        purchased_at: Any = _UNSET,
        notes: Any = _UNSET,
    ) -> ResourceAsset:
        """Update non-lifecycle metadata on a locked ``ResourceAsset`` (never changes status)."""
        require_active_user(session, actor_id, "Actor")
        asset = lock_assets(session, [asset_id], refresh=True)[asset_id]

        if asset.status in TERMINAL_ASSET_STATUSES:
            raise ConflictError(
                f"Asset '{asset.id}' in terminal status '{asset.status}' cannot be modified.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        new_is_bookable = asset.is_bookable if is_bookable is None else is_bookable
        new_condition = asset.condition if condition is None else condition
        if condition is not None and condition not in VALID_CONDITIONS:
            raise ValidationError(f"Invalid condition: '{condition}'.")
        if (
            asset.condition in NON_OPERATIONAL_CONDITIONS
            and new_condition not in NON_OPERATIONAL_CONDITIONS
        ):
            raise ConflictError(
                f"Cannot restore an asset from '{asset.condition}' to '{new_condition}' "
                "via metadata update. Use the authorized restoration workflow.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        if new_condition in NON_OPERATIONAL_CONDITIONS and asset.status == "available":
            raise ConflictError(
                "Cannot mark an 'available' asset as damaged or unusable via metadata update; "
                "use the damage or maintenance workflow.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        if new_condition in NON_OPERATIONAL_CONDITIONS and new_is_bookable:
            raise ConflictError(
                f"Assets in condition '{new_condition}' cannot be marked bookable.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        new_max_dur = (
            asset.max_booking_duration_minutes
            if max_booking_duration_minutes is _UNSET
            else max_booking_duration_minutes
        )
        _validate_bookability(
            usage_mode=asset.usage_mode,
            is_bookable=new_is_bookable,
            max_booking_duration_minutes=new_max_dur,
        )

        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        if asset_tag is not None:
            clean_tag = _clean_required(asset_tag, "asset_tag", 64)
            if clean_tag != asset.asset_tag:
                dup = session.execute(
                    select(ResourceAsset.id).where(
                        ResourceAsset.asset_tag == clean_tag,
                        ResourceAsset.id != asset.id,
                    )
                ).scalar_one_or_none()
                if dup is not None:
                    raise ConflictError(
                        f"Asset with asset_tag '{clean_tag}' already exists.",
                        code=ERR_DUPLICATE_IDENTIFIER,
                    )
                before["asset_tag"] = asset.asset_tag
                asset.asset_tag = clean_tag
                after["asset_tag"] = clean_tag

        if serial_number is not _UNSET:
            clean_serial = _clean_optional(serial_number, "serial_number", 100)
            if clean_serial != asset.serial_number:
                if clean_serial is not None:
                    dup = session.execute(
                        select(ResourceAsset.id).where(
                            ResourceAsset.serial_number == clean_serial,
                            ResourceAsset.id != asset.id,
                        )
                    ).scalar_one_or_none()
                    if dup is not None:
                        raise ConflictError(
                            f"Asset with serial_number '{clean_serial}' already exists.",
                            code=ERR_DUPLICATE_IDENTIFIER,
                        )
                before["serial_number"] = asset.serial_number
                asset.serial_number = clean_serial
                after["serial_number"] = clean_serial

        if condition is not None:
            if condition not in VALID_CONDITIONS:
                raise ValidationError(f"Invalid condition: '{condition}'.")
            if condition != asset.condition:
                before["condition"] = asset.condition
                asset.condition = condition
                after["condition"] = condition

        if is_bookable is not None and is_bookable != asset.is_bookable:
            before["is_bookable"] = asset.is_bookable
            asset.is_bookable = is_bookable
            after["is_bookable"] = is_bookable

        if (
            max_booking_duration_minutes is not _UNSET
            and max_booking_duration_minutes != asset.max_booking_duration_minutes
        ):
            before["max_booking_duration_minutes"] = asset.max_booking_duration_minutes
            asset.max_booking_duration_minutes = max_booking_duration_minutes
            after["max_booking_duration_minutes"] = max_booking_duration_minutes

        if location is not _UNSET:
            clean_loc = _clean_optional(location, "location", 150)
            if clean_loc != asset.location:
                before["location"] = asset.location
                asset.location = clean_loc
                after["location"] = clean_loc

        if purchased_at is not _UNSET and purchased_at != asset.purchased_at:
            before["purchased_at"] = (
                asset.purchased_at.isoformat() if asset.purchased_at is not None else None
            )
            asset.purchased_at = purchased_at
            after["purchased_at"] = purchased_at.isoformat() if purchased_at is not None else None

        if notes is not _UNSET:
            clean_notes = _clean_optional(notes, "notes", 2000)
            if clean_notes != asset.notes:
                before["notes_updated"] = True
                asset.notes = clean_notes
                after["notes_updated"] = True

        if after:
            session.flush()
            record_audit_log(
                session,
                actor_id=actor_id,
                action="asset.updated",
                entity_type="resource_asset",
                entity_id=asset.id,
                before_data=before,
                after_data=after,
            )
        return asset

    @staticmethod
    def retire_asset(
        session: Session,
        *,
        asset_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str,
        idempotency_key: str | None = None,
    ) -> tuple[ResourceAsset, Resource, InventoryMovement]:
        """Soft-retire an available asset and append a ``retirement_disposal`` movement."""
        require_active_user(session, actor_id, "Actor")
        clean_reason = _clean_required(reason, "reason", 2000)

        scoped_key = (
            format_idempotency_key(f"retirement_disposal:{actor_id.hex}", idempotency_key)
            if idempotency_key is not None
            else None
        )
        if scoped_key is not None and len(scoped_key) > 100:
            scoped_key = None  # Durable idempotency_records stores full key up to 128 chars.

        # Match global lock ordering: lock parent resource first, then asset.
        owner_res_id = session.execute(
            select(ResourceAsset.resource_id).where(ResourceAsset.id == asset_id)
        ).scalar_one_or_none()
        if owner_res_id is None:
            raise NotFoundError(f"Asset '{asset_id}' not found.")

        res = lock_resources(session, [owner_res_id], refresh=True, no_key_update=True)[
            owner_res_id
        ]
        asset = lock_assets(session, [asset_id], refresh=True)[asset_id]

        if asset.status == "retired":
            raise ConflictError(
                f"Asset '{asset.id}' is already retired.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        if asset.status != "available":
            raise ConflictError(
                f"Asset '{asset.id}' in status '{asset.status}' cannot be retired. "
                "Only 'available' assets may be retired.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        active_alloc = session.execute(
            select(ResourceAllocation.id).where(
                ResourceAllocation.asset_id == asset.id,
                ResourceAllocation.status.in_(ACTIVE_ALLOCATION_STATUSES),
            )
        ).scalar_one_or_none()
        if active_alloc is not None:
            raise ConflictError(
                f"Asset '{asset.id}' cannot be retired while it has an active allocation.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        active_booking = session.execute(
            select(MachineBooking.id).where(
                MachineBooking.asset_id == asset.id,
                MachineBooking.status.in_(ACTIVE_BOOKING_STATUSES),
            )
        ).scalar_one_or_none()
        if active_booking is not None:
            raise ConflictError(
                f"Asset '{asset.id}' cannot be retired while it has an active or pending booking.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        active_maint = session.execute(
            select(MaintenanceRecord.id).where(
                MaintenanceRecord.asset_id == asset.id,
                MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
            )
        ).scalar_one_or_none()
        if active_maint is not None:
            raise ConflictError(
                f"Asset '{asset.id}' cannot be retired while maintenance is "
                "planned or in progress.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        open_damage = session.execute(
            select(DamageReport.id).where(
                DamageReport.asset_id == asset.id,
                DamageReport.status.in_(UNRESOLVED_DAMAGE_STATUSES),
            )
        ).scalar_one_or_none()
        if open_damage is not None:
            raise ConflictError(
                f"Asset '{asset.id}' cannot be retired while damage reports remain unresolved.",
                code=ERR_LIFECYCLE_CONFLICT,
            )

        prev_status = asset.status
        prev_bookable = asset.is_bookable

        movement = InventoryService.apply_movement(
            session,
            resource_id=res.id,
            asset_id=asset.id,
            movement_type="retirement_disposal",
            quantity=Decimal(1),
            on_hand_delta=Decimal(-1),
            actor_id=actor_id,
            reason=clean_reason,
            idempotency_key=scoped_key,
            locked_resource=res,
        )
        asset.status = "retired"
        asset.is_bookable = False
        asset.max_booking_duration_minutes = None
        session.flush()

        record_audit_log(
            session,
            actor_id=actor_id,
            action="asset.retired",
            entity_type="resource_asset",
            entity_id=asset.id,
            before_data={"status": prev_status, "is_bookable": prev_bookable},
            after_data={
                "status": "retired",
                "is_bookable": False,
                "reason": clean_reason,
                "movement_id": str(movement.id),
                "on_hand_qty": str(res.on_hand_qty),
            },
        )
        return asset, res, movement
