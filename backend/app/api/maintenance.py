"""Maintenance scheduling, status update, and inspection-gated completion endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import PERM_MAINTENANCE_MANAGE
from app.models.identity import User
from app.models.maintenance import MaintenanceRecord
from app.schemas.operations import (
    CompleteMaintenancePayload,
    MaintenanceListResponse,
    MaintenanceRecordResponse,
    ScheduleMaintenancePayload,
    UpdateMaintenanceStatusPayload,
)
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.maintenance import MaintenanceService

router = APIRouter(prefix="/maintenance", tags=["maintenance"])


def _map_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


@router.post(
    "",
    response_model=MaintenanceRecordResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule planned maintenance without conflicting with active bookings",
)
def schedule_maintenance(
    payload: ScheduleMaintenancePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_MAINTENANCE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MaintenanceRecordResponse:
    try:
        rec = MaintenanceService.schedule_maintenance(
            db,
            resource_id=payload.resource_id,
            created_by=staff.id,
            maintenance_type=payload.maintenance_type,
            description=payload.description,
            scheduled_start=payload.scheduled_start,
            scheduled_end=payload.scheduled_end,
            asset_id=payload.asset_id,
            damage_report_id=payload.damage_report_id,
            quantity_affected=payload.quantity_affected,
            assigned_to=payload.assigned_to,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(rec)
    return MaintenanceRecordResponse.model_validate(rec)


@router.get(
    "",
    response_model=MaintenanceListResponse,
    status_code=status.HTTP_200_OK,
    summary="List maintenance records with pagination and filters",
)
def list_maintenance(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    maint_status: str | None = Query(default=None, alias="status", max_length=25),
    asset_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    _staff: User = Depends(require_permission(PERM_MAINTENANCE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MaintenanceListResponse:
    stmt = select(MaintenanceRecord)
    count_stmt = select(func.count(MaintenanceRecord.id)).select_from(MaintenanceRecord)
    if maint_status is not None and maint_status.strip():
        s = maint_status.strip()
        stmt = stmt.where(MaintenanceRecord.status == s)
        count_stmt = count_stmt.where(MaintenanceRecord.status == s)
    if asset_id is not None:
        stmt = stmt.where(MaintenanceRecord.asset_id == asset_id)
        count_stmt = count_stmt.where(MaintenanceRecord.asset_id == asset_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(MaintenanceRecord.created_at.desc(), MaintenanceRecord.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return MaintenanceListResponse(
        items=[MaintenanceRecordResponse.model_validate(m) for m in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{maintenance_id}",
    response_model=MaintenanceRecordResponse,
    status_code=status.HTTP_200_OK,
    summary="View a single maintenance record",
)
def get_maintenance(
    maintenance_id: uuid.UUID,
    _staff: User = Depends(require_permission(PERM_MAINTENANCE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MaintenanceRecordResponse:
    rec = db.execute(
        select(MaintenanceRecord).where(MaintenanceRecord.id == maintenance_id)
    ).scalar_one_or_none()
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance record not found."
        )
    db.commit()
    return MaintenanceRecordResponse.model_validate(rec)


@router.patch(
    "/{maintenance_id}/status",
    response_model=MaintenanceRecordResponse,
    status_code=status.HTTP_200_OK,
    summary="Advance planned maintenance to in_progress or cancelled",
)
def update_maintenance_status(
    maintenance_id: uuid.UUID,
    payload: UpdateMaintenanceStatusPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_MAINTENANCE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MaintenanceRecordResponse:
    try:
        rec = MaintenanceService.update_status(
            db,
            maintenance_id=maintenance_id,
            actor_id=staff.id,
            status=payload.status,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(rec)
    return MaintenanceRecordResponse.model_validate(rec)


@router.post(
    "/{maintenance_id}/complete",
    response_model=MaintenanceRecordResponse,
    status_code=status.HTTP_200_OK,
    summary="Complete maintenance (restores asset only when inspection passes and clear)",
)
def complete_maintenance(
    maintenance_id: uuid.UUID,
    payload: CompleteMaintenancePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_MAINTENANCE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MaintenanceRecordResponse:
    try:
        rec = MaintenanceService.complete_maintenance(
            db,
            maintenance_id=maintenance_id,
            actual_start=payload.actual_start,
            actual_end=payload.actual_end,
            completion_notes=payload.completion_notes,
            inspection_outcome=payload.inspection_outcome,
            inspected_by=staff.id,
            inspected_at=payload.inspected_at,
            inspection_notes=payload.inspection_notes,
            restored_condition=payload.restored_condition,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(rec)
    return MaintenanceRecordResponse.model_validate(rec)
