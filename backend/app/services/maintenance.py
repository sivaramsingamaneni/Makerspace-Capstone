"""Transactional maintenance scheduling and completion service (Groups B & C)."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bookings import MachineBooking
from app.models.catalog import Resource
from app.models.maintenance import (
    INSPECTION_OUTCOMES,
    MAINTENANCE_TYPES,
    DamageReport,
    MaintenanceRecord,
)
from app.services.audit import record_audit_log
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.guards import (
    NON_OPERATIONAL_CONDITIONS,
    RESTORABLE_CONDITIONS,
    lock_assets,
    require_active_user,
)
from app.services.inventory import InventoryService, lock_resources

ACTIVE_BOOKING_STATUSES = ("approved", "checked_in")
ACTIVE_MAINTENANCE_STATUSES = ("planned", "in_progress")
UNRESOLVED_DAMAGE_STATUSES = ("open", "investigating", "repairing")


class MaintenanceService:
    """Asset-locked maintenance scheduling and inspection-gated completion.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def schedule_maintenance(
        session: Session,
        *,
        resource_id: uuid.UUID,
        created_by: uuid.UUID,
        maintenance_type: str,
        description: str,
        scheduled_start: datetime | None = None,
        scheduled_end: datetime | None = None,
        asset_id: uuid.UUID | None = None,
        damage_report_id: uuid.UUID | None = None,
        quantity_affected: Decimal = Decimal(1),
        assigned_to: uuid.UUID | None = None,
        status: str = "planned",
    ) -> MaintenanceRecord:
        """Create a planned or in-progress maintenance record without schedule conflicts."""
        if maintenance_type not in MAINTENANCE_TYPES:
            raise ValidationError(f"Invalid maintenance_type: '{maintenance_type}'.")
        if status not in ACTIVE_MAINTENANCE_STATUSES:
            raise ValidationError(
                f"schedule_maintenance only supports statuses {ACTIVE_MAINTENANCE_STATUSES}."
            )
        if not description or not description.strip():
            raise ValidationError("Maintenance description must be non-empty.")
        if quantity_affected <= 0:
            raise ValidationError("quantity_affected must be greater than zero.")
        if (scheduled_start is None) != (scheduled_end is None):
            raise ValidationError(
                "scheduled_start and scheduled_end must both be provided or both omitted."
            )
        if (
            scheduled_start is not None
            and scheduled_end is not None
            and scheduled_end <= scheduled_start
        ):
            raise ValidationError("scheduled_end must be after scheduled_start.")

        require_active_user(session, created_by, "Creator")
        if assigned_to is not None:
            require_active_user(session, assigned_to, "Assignee")

        resource = session.execute(
            select(Resource).where(Resource.id == resource_id)
        ).scalar_one_or_none()
        if resource is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        if damage_report_id is not None:
            report = session.execute(
                select(DamageReport).where(DamageReport.id == damage_report_id)
            ).scalar_one_or_none()
            if report is None:
                raise NotFoundError(f"Damage report '{damage_report_id}' not found.")
            if report.resource_id != resource.id or report.resource_type != resource.resource_type:
                raise ValidationError(
                    "Linked damage report does not match the specified resource."
                )
            if report.asset_id != asset_id:
                raise ValidationError(
                    "Linked damage report asset_id does not match maintenance asset_id."
                )

        if asset_id is not None:
            if resource.resource_type == "consumable":
                raise ValidationError("Consumable resources cannot reference a serialized asset.")
            if quantity_affected != Decimal(1):
                raise ValidationError("Serialized asset maintenance must have quantity == 1.")
            if scheduled_start is None or scheduled_end is None:
                raise ValidationError(
                    "Active asset maintenance requires scheduled_start and scheduled_end."
                )

            # Common serialization lock shared with BookingService & DamageReportService
            asset = lock_assets(session, [asset_id])[asset_id]
            if asset.resource_id != resource.id:
                raise ValidationError("Asset does not belong to the specified resource.")

            maint_overlap = session.execute(
                select(MaintenanceRecord.id).where(
                    MaintenanceRecord.asset_id == asset.id,
                    MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
                    MaintenanceRecord.scheduled_start.is_not(None),
                    MaintenanceRecord.scheduled_end.is_not(None),
                    MaintenanceRecord.scheduled_start < scheduled_end,
                    MaintenanceRecord.scheduled_end > scheduled_start,
                )
            ).first()
            if maint_overlap is not None:
                raise ConflictError(
                    f"Asset '{asset.id}' already has overlapping active maintenance."
                )

            booking_overlap = session.execute(
                select(MachineBooking.id).where(
                    MachineBooking.asset_id == asset.id,
                    MachineBooking.status.in_(ACTIVE_BOOKING_STATUSES),
                    MachineBooking.start_time < scheduled_end,
                    MachineBooking.end_time > scheduled_start,
                )
            ).first()
            if booking_overlap is not None:
                raise ConflictError(
                    f"Asset '{asset.id}' has an overlapping approved or checked-in booking."
                )

        record = MaintenanceRecord(
            resource_id=resource.id,
            resource_type=resource.resource_type,
            asset_id=asset_id,
            damage_report_id=damage_report_id,
            created_by=created_by,
            assigned_to=assigned_to,
            maintenance_type=maintenance_type,
            status=status,
            quantity_affected=quantity_affected,
            description=description.strip(),
            scheduled_start=scheduled_start,
            scheduled_end=scheduled_end,
        )
        session.add(record)
        session.flush()

        record_audit_log(
            session,
            actor_id=created_by,
            action="maintenance.scheduled",
            entity_type="maintenance_record",
            entity_id=record.id,
            after_data={
                "resource_id": str(resource.id),
                "asset_id": str(asset_id) if asset_id else None,
                "damage_report_id": str(damage_report_id) if damage_report_id else None,
                "status": status,
                "scheduled_start": scheduled_start.isoformat() if scheduled_start else None,
                "scheduled_end": scheduled_end.isoformat() if scheduled_end else None,
            },
        )
        return record

    @staticmethod
    def complete_maintenance(
        session: Session,
        *,
        maintenance_id: uuid.UUID,
        actual_start: datetime,
        actual_end: datetime,
        completion_notes: str,
        inspection_outcome: str,
        inspected_by: uuid.UUID,
        inspected_at: datetime,
        inspection_notes: str | None = None,
        restored_condition: str | None = None,
    ) -> MaintenanceRecord:
        """Complete maintenance and restore asset ONLY if inspection passed and clear (X5)."""
        if actual_end < actual_start:
            raise ValidationError("actual_end cannot precede actual_start.")
        if not completion_notes or not completion_notes.strip():
            raise ValidationError("completion_notes must be non-empty.")
        if inspection_outcome not in INSPECTION_OUTCOMES:
            raise ValidationError(f"Invalid inspection_outcome: '{inspection_outcome}'.")
        if inspected_at < actual_end:
            raise ValidationError("inspected_at cannot precede actual_end.")
        if restored_condition is not None and restored_condition not in RESTORABLE_CONDITIONS:
            raise ValidationError(
                f"restored_condition must be one of {sorted(RESTORABLE_CONDITIONS)}."
            )

        require_active_user(session, inspected_by, "Inspector")

        maint_ref = session.execute(
            select(MaintenanceRecord.id, MaintenanceRecord.asset_id).where(
                MaintenanceRecord.id == maintenance_id
            )
        ).one_or_none()
        if maint_ref is None:
            raise NotFoundError(f"Maintenance record '{maintenance_id}' not found.")

        asset = None
        if maint_ref.asset_id is not None:
            asset = lock_assets(session, [maint_ref.asset_id])[maint_ref.asset_id]

        record = session.execute(
            select(MaintenanceRecord)
            .where(MaintenanceRecord.id == maintenance_id)
            .with_for_update()
        ).scalar_one()

        if record.status not in ACTIVE_MAINTENANCE_STATUSES:
            raise ConflictError(
                f"Maintenance record in status '{record.status}' cannot be completed."
            )

        prev_status = record.status
        record.status = "completed"
        record.actual_start = actual_start
        record.actual_end = actual_end
        record.completion_notes = completion_notes.strip()
        record.inspection_outcome = inspection_outcome
        record.inspected_by = inspected_by
        record.inspected_at = inspected_at
        record.inspection_notes = inspection_notes
        session.flush()

        restored = False
        if asset is not None:
            if inspection_outcome == "passed":
                other_damage = session.execute(
                    select(DamageReport.id).where(
                        DamageReport.asset_id == asset.id,
                        DamageReport.status.in_(UNRESOLVED_DAMAGE_STATUSES),
                    )
                ).first()
                other_maint = session.execute(
                    select(MaintenanceRecord.id).where(
                        MaintenanceRecord.asset_id == asset.id,
                        MaintenanceRecord.id != record.id,
                        MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
                    )
                ).first()
                if (
                    other_damage is None
                    and other_maint is None
                    and asset.status not in ("available", "retired", "lost")
                ):
                    if (
                        asset.condition in NON_OPERATIONAL_CONDITIONS
                        and restored_condition is None
                    ):
                        # INV-003: keep damaged/unusable asset unavailable without condition reset.
                        pass
                    else:
                        resource = lock_resources(session, [asset.resource_id])[asset.resource_id]
                        if restored_condition is not None:
                            asset.condition = restored_condition
                        asset.status = "available"
                        if resource.unavailable_qty >= Decimal(1):
                            InventoryService.apply_movement(
                                session,
                                resource_id=resource.id,
                                asset_id=asset.id,
                                movement_type="maintenance_complete",
                                quantity=Decimal(1),
                                unavailable_delta=Decimal(-1),
                                actor_id=inspected_by,
                                reason=f"Passed inspection for maintenance {record.id}",
                                reference_type="maintenance_record",
                                reference_id=record.id,
                                locked_resource=resource,
                            )
                        restored = True
            else:
                # failed or conditional_hold: asset must remain unavailable
                if asset.status == "available":
                    asset.status = "maintenance"

        record_audit_log(
            session,
            actor_id=inspected_by,
            action="maintenance.completed",
            entity_type="maintenance_record",
            entity_id=record.id,
            before_data={"status": prev_status},
            after_data={
                "status": "completed",
                "inspection_outcome": inspection_outcome,
                "asset_restored": restored,
            },
            reason=completion_notes.strip(),
        )
        return record

    @staticmethod
    def update_status(
        session: Session,
        *,
        maintenance_id: uuid.UUID,
        actor_id: uuid.UUID,
        status: str,
    ) -> MaintenanceRecord:
        """Advance a planned maintenance record to in_progress or cancelled."""
        require_active_user(session, actor_id, "Actor")
        record = session.execute(
            select(MaintenanceRecord)
            .where(MaintenanceRecord.id == maintenance_id)
            .with_for_update()
        ).scalar_one_or_none()
        if record is None:
            raise NotFoundError(f"Maintenance record '{maintenance_id}' not found.")
        if record.status != "planned" or status not in ("in_progress", "cancelled"):
            raise ConflictError(
                f"Invalid maintenance status transition: '{record.status}' -> '{status}'."
            )
        prev = record.status
        record.status = status
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="maintenance.status_updated",
            entity_type="maintenance_record",
            entity_id=record.id,
            before_data={"status": prev},
            after_data={"status": status},
        )
        return record
