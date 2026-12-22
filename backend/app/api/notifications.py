"""Authenticated user notification endpoints (Phase 7.4.6)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.core.database import get_db
from app.models.identity import User
from app.models.notifications import Notification
from app.schemas.reporting import (
    MarkAllReadResponse,
    NotificationListResponse,
    NotificationResponse,
    UnreadCountResponse,
)
from app.services.errors import NotFoundError, ValidationError
from app.services.notifications import NotificationService

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get(
    "",
    response_model=NotificationListResponse,
    status_code=status.HTTP_200_OK,
    summary="List the authenticated user's notifications with pagination and filters",
)
def list_my_notifications(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    is_read: bool | None = Query(default=None),
    notification_type: str | None = Query(default=None, max_length=50),
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> NotificationListResponse:
    stmt = select(Notification).where(Notification.recipient_id == user.id)
    count_stmt = (
        select(func.count(Notification.id))
        .select_from(Notification)
        .where(Notification.recipient_id == user.id)
    )
    if is_read is not None:
        stmt = stmt.where(Notification.is_read.is_(is_read))
        count_stmt = count_stmt.where(Notification.is_read.is_(is_read))
    if notification_type is not None and notification_type.strip():
        nt = notification_type.strip()
        stmt = stmt.where(Notification.notification_type == nt)
        count_stmt = count_stmt.where(Notification.notification_type == nt)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(Notification.created_at.desc(), Notification.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return NotificationListResponse(
        items=[NotificationResponse.model_validate(n) for n in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/unread-count",
    response_model=UnreadCountResponse,
    status_code=status.HTTP_200_OK,
    summary="Return the authenticated user's unread notification count",
)
def get_unread_count(
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> UnreadCountResponse:
    count = int(
        db.execute(
            select(func.count(Notification.id)).where(
                Notification.recipient_id == user.id,
                Notification.is_read.is_(False),
            )
        ).scalar_one()
    )
    db.commit()
    return UnreadCountResponse(unread_count=count)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    status_code=status.HTTP_200_OK,
    summary="Mark one of the authenticated user's notifications as read",
)
def mark_notification_read(
    notification_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> NotificationResponse:
    try:
        notification = NotificationService.mark_as_read(
            db, notification_id=notification_id, recipient_id=user.id
        )
    except NotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    db.commit()
    db.refresh(notification)
    return NotificationResponse.model_validate(notification)


@router.post(
    "/read-all",
    response_model=MarkAllReadResponse,
    status_code=status.HTTP_200_OK,
    summary="Mark all of the authenticated user's unread notifications as read",
)
def mark_all_notifications_read(
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MarkAllReadResponse:
    marked = NotificationService.mark_all_as_read(db, recipient_id=user.id)
    db.commit()
    return MarkAllReadResponse(marked_count=marked)
