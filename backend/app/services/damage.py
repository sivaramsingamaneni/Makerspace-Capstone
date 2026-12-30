"""Transactional damage report service with reference and resolution guards (Group C)."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.catalog import Resource, ResourceAsset
from app.models.inventory import InventoryMovement
from app.models.maintenance import (
    DAMAGE_SEVERITIES,
    DamageReport,
    MaintenanceRecord,
)
from app.models.requests import ResourceAllocation, ResourceReturn
from app.services.assets import ACTIVE_ALLOCATION_STATUSES
from app.services.audit import record_audit_log
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.guards import (
    RESTORABLE_CONDITIONS,
    lock_asset_restoration_target,
    lock_assets,
    require_active_user,
)
from app.services.inventory import InventoryService
from app.services.notifications import emit_notification

UNRESOLVED_DAMAGE_STATUSES = ("open", "investigating", "repairing")
TERMINAL_DAMAGE_STATUSES = ("resolved", "written_off")
ACTIVE_MAINTENANCE_STATUSES = ("planned", "in_progress")


def _is_integer_decimal(value: Decimal) -> bool:
    return value == value.to_integral_value()


def restore_asset_if_eligible(
    session: Session,
    *,
    resource: Resource,
    asset: ResourceAsset,
    restored_condition: str | None,
    actor_id: uuid.UUID,
    reason: str,
    reference_type: str,
    reference_id: uuid.UUID,
) -> bool:
    """Restore a locked target after the caller has flushed its terminal workflow status."""
    condition = asset.condition if restored_condition is None else restored_condition
    if asset.status not in ("damaged", "maintenance") or condition not in RESTORABLE_CONDITIONS:
        return False

    if (
        session.execute(
            select(ResourceAllocation.id).where(
                ResourceAllocation.asset_id == asset.id,
                ResourceAllocation.status.in_(ACTIVE_ALLOCATION_STATUSES),
            )
        ).first()
        is not None
    ):
        return False
    if (
        session.execute(
            select(DamageReport.id).where(
                DamageReport.asset_id == asset.id,
                DamageReport.status.in_(UNRESOLVED_DAMAGE_STATUSES),
            )
        ).first()
        is not None
    ):
        return False
    if (
        session.execute(
            select(MaintenanceRecord.id).where(
                MaintenanceRecord.asset_id == asset.id,
                MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
            )
        ).first()
        is not None
    ):
        return False

    # Intake and scheduling do not take stock out of availability. Release only
    # the outstanding hold recorded for this unit, regardless of which job clears it.
    held = session.execute(
        select(
            func.coalesce(
                func.sum(
                    InventoryMovement.unavailable_after - InventoryMovement.unavailable_before
                ),
                0,
            )
        ).where(
            InventoryMovement.resource_id == resource.id,
            InventoryMovement.asset_id == asset.id,
        )
    ).scalar_one()
    if held not in (0, 1) or held > resource.unavailable_qty:
        return False
    if held == 1:
        # NULL linkage is pooled or unattributed at the resource level, never a
        # hold owned by this asset. GROUP BY keeps that bucket separate, and HAVING
        # prevents a deficit in any bucket from offsetting another bucket's hold.
        net_units = func.sum(
            InventoryMovement.unavailable_after - InventoryMovement.unavailable_before
        )
        outstanding = (
            select(net_units.label("outstanding_units"))
            .where(InventoryMovement.resource_id == resource.id)
            .group_by(InventoryMovement.asset_id)
            .having(net_units > 0)
            .subquery()
        )
        total_held = session.execute(
            select(func.coalesce(func.sum(outstanding.c.outstanding_units), 0))
        ).scalar_one()
        if total_held > resource.unavailable_qty:
            return False
        InventoryService.apply_movement(
            session,
            resource_id=resource.id,
            asset_id=asset.id,
            movement_type="maintenance_complete",
            quantity=Decimal(1),
            unavailable_delta=Decimal(-1),
            actor_id=actor_id,
            reason=reason,
            reference_type=reference_type,
            reference_id=reference_id,
            locked_resource=resource,
        )
    asset.condition = condition
    asset.status = "available"
    return True


class DamageReportService:
    """Safe damage report intake and resolution protecting asset availability.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def create_damage_report(
        session: Session,
        *,
        resource_id: uuid.UUID,
        reported_by: uuid.UUID,
        severity: str,
        description: str,
        quantity_affected: Decimal = Decimal(1),
        asset_id: uuid.UUID | None = None,
        allocation_id: uuid.UUID | None = None,
        return_id: uuid.UUID | None = None,
    ) -> DamageReport:
        """Create a damage report after validating allocation, return, and asset links (X6)."""
        if severity not in DAMAGE_SEVERITIES:
            raise ValidationError(f"Invalid damage severity: '{severity}'.")
        if not description or not description.strip():
            raise ValidationError("Damage description must be non-empty.")
        if quantity_affected <= 0:
            raise ValidationError("quantity_affected must be greater than zero.")

        require_active_user(session, reported_by, "Reporter")

        resource = session.execute(
            select(Resource).where(Resource.id == resource_id)
        ).scalar_one_or_none()
        if resource is None:
            raise NotFoundError(f"Resource '{resource_id}' not found.")

        if resource.resource_type == "consumable" and asset_id is not None:
            raise ValidationError("Consumable damage reports cannot reference a serialized asset.")
        if resource.resource_type != "consumable" and not _is_integer_decimal(quantity_affected):
            raise ValidationError("Non-consumable quantity_affected must be an integer.")
        if asset_id is not None and quantity_affected != Decimal(1):
            raise ValidationError("Serialized asset damage reports must have quantity == 1.")

        asset = None
        if asset_id is not None:
            asset = lock_assets(session, [asset_id])[asset_id]
            if asset.resource_id != resource.id:
                raise ValidationError("Asset does not belong to the specified resource.")

        allocation: ResourceAllocation | None = None
        if allocation_id is not None:
            allocation = session.execute(
                select(ResourceAllocation).where(ResourceAllocation.id == allocation_id)
            ).scalar_one_or_none()
            if allocation is None:
                raise NotFoundError(f"Allocation '{allocation_id}' not found.")
            if (
                allocation.resource_id != resource.id
                or allocation.resource_type != resource.resource_type
            ):
                raise ValidationError("Allocation does not match the reported resource.")
            if allocation.asset_id != asset_id:
                raise ValidationError("Allocation asset_id does not match the reported asset_id.")

        if return_id is not None:
            ret = session.execute(
                select(ResourceReturn).where(ResourceReturn.id == return_id)
            ).scalar_one_or_none()
            if ret is None:
                raise NotFoundError(f"Return '{return_id}' not found.")
            if ret.resource_id != resource.id or ret.resource_type != resource.resource_type:
                raise ValidationError("Return does not match the reported resource.")
            if ret.asset_id != asset_id:
                raise ValidationError("Return asset_id does not match the reported asset_id.")
            if allocation is not None and ret.allocation_id != allocation.id:
                raise ValidationError(
                    "Return does not belong to the specified allocation_id."
                )

        report = DamageReport(
            resource_id=resource.id,
            resource_type=resource.resource_type,
            asset_id=asset_id,
            allocation_id=allocation_id,
            return_id=return_id,
            reported_by=reported_by,
            quantity_affected=quantity_affected,
            severity=severity,
            status="open",
            description=description.strip(),
        )
        session.add(report)
        session.flush()

        record_audit_log(
            session,
            actor_id=reported_by,
            action="damage_report.created",
            entity_type="damage_report",
            entity_id=report.id,
            after_data={
                "resource_id": str(resource.id),
                "asset_id": str(asset_id) if asset_id else None,
                "severity": severity,
                "status": "open",
            },
        )
        return report

    @staticmethod
    def resolve_damage_report(
        session: Session,
        *,
        damage_report_id: uuid.UUID,
        resolved_by: uuid.UUID,
        status: str,
        resolution_notes: str,
        resolved_at: datetime | None = None,
        restore_asset_if_clear: bool = False,
        restored_condition: str | None = None,
    ) -> DamageReport:
        """Resolve or write off a damage report without premature asset restoration (M6)."""
        if status not in TERMINAL_DAMAGE_STATUSES:
            raise ValidationError(
                f"Resolution status must be one of {TERMINAL_DAMAGE_STATUSES}."
            )
        if not resolution_notes or not resolution_notes.strip():
            raise ValidationError("resolution_notes must be non-empty.")
        if restored_condition is not None and restored_condition not in RESTORABLE_CONDITIONS:
            raise ValidationError(
                f"restored_condition must be one of {sorted(RESTORABLE_CONDITIONS)}."
            )

        require_active_user(session, resolved_by, "Resolver")

        report_ref = session.execute(
            select(DamageReport.id, DamageReport.asset_id, DamageReport.resource_id).where(
                DamageReport.id == damage_report_id
            )
        ).one_or_none()
        if report_ref is None:
            raise NotFoundError(f"Damage report '{damage_report_id}' not found.")

        resource = asset = None
        if report_ref.asset_id is not None:
            resource, asset = lock_asset_restoration_target(
                session, report_ref.resource_id, report_ref.asset_id
            )

        report = session.execute(
            select(DamageReport)
            .where(DamageReport.id == damage_report_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one()
        if (report.resource_id, report.asset_id) != (report_ref.resource_id, report_ref.asset_id):
            raise ConflictError("Damage report target changed while acquiring locks.")

        if report.status in TERMINAL_DAMAGE_STATUSES:
            raise ConflictError(f"Damage report is already in terminal status '{report.status}'.")

        effective_resolved_at = resolved_at or datetime.now(UTC)
        if effective_resolved_at < report.reported_at:
            raise ValidationError("resolved_at cannot precede reported_at.")

        prev_status = report.status
        report.status = status
        report.resolved_by = resolved_by
        report.resolved_at = effective_resolved_at
        report.resolution_notes = resolution_notes.strip()
        session.flush()

        restored = False
        if (
            restore_asset_if_clear
            and status == "resolved"
            and resource is not None
            and asset is not None
        ):
            restored = restore_asset_if_eligible(
                session,
                resource=resource,
                asset=asset,
                restored_condition=restored_condition,
                actor_id=resolved_by,
                reason=f"Asset cleared after resolving damage report {report.id}",
                reference_type="damage_report",
                reference_id=report.id,
            )

        record_audit_log(
            session,
            actor_id=resolved_by,
            action=f"damage_report.{status}",
            entity_type="damage_report",
            entity_id=report.id,
            before_data={"status": prev_status},
            after_data={"status": status, "asset_restored": restored},
            reason=resolution_notes.strip(),
        )
        emit_notification(
            session,
            recipient_id=report.reported_by,
            notification_type=f"damage_report_{status}",
            title="Damage Report Updated",
            message=f"Damage report status updated to '{status}'.",
            reference_type="damage_report",
            reference_id=report.id,
            dedupe_key=f"damage-report-{status}:{report.id}",
        )
        return report

    @staticmethod
    def update_status(
        session: Session,
        *,
        damage_report_id: uuid.UUID,
        actor_id: uuid.UUID,
        status: str,
    ) -> DamageReport:
        """Advance an unresolved damage report across non-terminal states."""
        require_active_user(session, actor_id, "Actor")
        report = session.execute(
            select(DamageReport).where(DamageReport.id == damage_report_id).with_for_update()
        ).scalar_one_or_none()
        if report is None:
            raise NotFoundError(f"Damage report '{damage_report_id}' not found.")
        allowed = {
            "open": ("investigating", "repairing"),
            "investigating": ("repairing",),
        }
        if status not in allowed.get(report.status, ()):
            raise ConflictError(
                f"Invalid damage report status transition: '{report.status}' -> '{status}'."
            )
        prev = report.status
        report.status = status
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="damage_report.status_updated",
            entity_type="damage_report",
            entity_id=report.id,
            before_data={"status": prev},
            after_data={"status": status},
        )
        return report
