"""Read-only admin audit log listing endpoints (Phase 7.4.6)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.database import get_db
from app.core.permissions import PERM_AUDIT_READ
from app.models.audit import AuditLog
from app.models.identity import User
from app.schemas.reporting import AuditLogListResponse, AuditLogResponse

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get(
    "",
    response_model=AuditLogListResponse,
    status_code=status.HTTP_200_OK,
    summary="Read-only admin listing of append-only audit logs with pagination and filters",
)
def list_audit_logs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    action: str | None = Query(default=None, max_length=100),
    entity_type: str | None = Query(default=None, max_length=50),
    entity_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    from_time: datetime | None = Query(default=None),  # noqa: B008
    to_time: datetime | None = Query(default=None),  # noqa: B008
    _admin: User = Depends(require_permission(PERM_AUDIT_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AuditLogListResponse:
    if from_time is not None and to_time is not None and to_time < from_time:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="to_time cannot precede from_time.",
        )

    stmt = select(AuditLog)
    count_stmt = select(func.count(AuditLog.id)).select_from(AuditLog)

    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
        count_stmt = count_stmt.where(AuditLog.actor_id == actor_id)
    if action is not None and action.strip():
        a = action.strip()
        stmt = stmt.where(AuditLog.action == a)
        count_stmt = count_stmt.where(AuditLog.action == a)
    if entity_type is not None and entity_type.strip():
        et = entity_type.strip()
        stmt = stmt.where(AuditLog.entity_type == et)
        count_stmt = count_stmt.where(AuditLog.entity_type == et)
    if entity_id is not None:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
        count_stmt = count_stmt.where(AuditLog.entity_id == entity_id)
    if from_time is not None:
        stmt = stmt.where(AuditLog.created_at >= from_time)
        count_stmt = count_stmt.where(AuditLog.created_at >= from_time)
    if to_time is not None:
        stmt = stmt.where(AuditLog.created_at <= to_time)
        count_stmt = count_stmt.where(AuditLog.created_at <= to_time)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return AuditLogListResponse(
        items=[AuditLogResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
