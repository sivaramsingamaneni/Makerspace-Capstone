"""Damage reporting, review, and resolution endpoints (Phase 7.4.5)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import PERM_DAMAGE_MANAGE, PERM_DAMAGE_REPORT
from app.models.identity import User
from app.models.maintenance import DamageReport
from app.schemas.operations import (
    CreateDamageReportPayload,
    DamageReportListResponse,
    DamageReportResponse,
    ResolveDamagePayload,
    UpdateDamageStatusPayload,
)
from app.services.auth import AuthService
from app.services.damage import DamageReportService
from app.services.errors import ConflictError, NotFoundError, ValidationError

router = APIRouter(prefix="/damage-reports", tags=["damage"])


def _has_perm(db: Session, user_id: uuid.UUID, code: str) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return code in perms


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
    response_model=DamageReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a damage report",
)
def create_damage_report(
    payload: CreateDamageReportPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(require_permission(PERM_DAMAGE_REPORT)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DamageReportResponse:
    try:
        report = DamageReportService.create_damage_report(
            db,
            resource_id=payload.resource_id,
            reported_by=user.id,
            severity=payload.severity,
            description=payload.description,
            quantity_affected=payload.quantity_affected,
            asset_id=payload.asset_id,
            allocation_id=payload.allocation_id,
            return_id=payload.return_id,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(report)
    return DamageReportResponse.model_validate(report)


@router.get(
    "",
    response_model=DamageReportListResponse,
    status_code=status.HTTP_200_OK,
    summary="List damage reports (scoped to reporter unless damage.manage)",
)
def list_damage_reports(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    report_status: str | None = Query(default=None, alias="status", max_length=25),
    resource_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DamageReportListResponse:
    stmt = select(DamageReport)
    count_stmt = select(func.count(DamageReport.id)).select_from(DamageReport)
    if not _has_perm(db, user.id, PERM_DAMAGE_MANAGE):
        stmt = stmt.where(DamageReport.reported_by == user.id)
        count_stmt = count_stmt.where(DamageReport.reported_by == user.id)
    if report_status is not None and report_status.strip():
        s = report_status.strip()
        stmt = stmt.where(DamageReport.status == s)
        count_stmt = count_stmt.where(DamageReport.status == s)
    if resource_id is not None:
        stmt = stmt.where(DamageReport.resource_id == resource_id)
        count_stmt = count_stmt.where(DamageReport.resource_id == resource_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(DamageReport.reported_at.desc(), DamageReport.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return DamageReportListResponse(
        items=[DamageReportResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{report_id}",
    response_model=DamageReportResponse,
    status_code=status.HTTP_200_OK,
    summary="View a single damage report",
)
def get_damage_report(
    report_id: uuid.UUID,
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DamageReportResponse:
    report = db.execute(
        select(DamageReport).where(DamageReport.id == report_id)
    ).scalar_one_or_none()
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Damage report not found."
        )
    if report.reported_by != user.id and not _has_perm(db, user.id, PERM_DAMAGE_MANAGE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to view this damage report.",
        )
    db.commit()
    return DamageReportResponse.model_validate(report)


@router.patch(
    "/{report_id}/status",
    response_model=DamageReportResponse,
    status_code=status.HTTP_200_OK,
    summary="Advance an unresolved damage report status",
)
def update_damage_status(
    report_id: uuid.UUID,
    payload: UpdateDamageStatusPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_DAMAGE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DamageReportResponse:
    try:
        report = DamageReportService.update_status(
            db,
            damage_report_id=report_id,
            actor_id=staff.id,
            status=payload.status,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(report)
    return DamageReportResponse.model_validate(report)


@router.post(
    "/{report_id}/resolve",
    response_model=DamageReportResponse,
    status_code=status.HTTP_200_OK,
    summary="Resolve or write off a damage report (gates asset restoration)",
)
def resolve_damage_report(
    report_id: uuid.UUID,
    payload: ResolveDamagePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_DAMAGE_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DamageReportResponse:
    try:
        report = DamageReportService.resolve_damage_report(
            db,
            damage_report_id=report_id,
            resolved_by=staff.id,
            status=payload.status,
            resolution_notes=payload.resolution_notes,
            restore_asset_if_clear=payload.restore_asset_if_clear,
            restored_condition=payload.restored_condition,
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(report)
    return DamageReportResponse.model_validate(report)
