"""Resource request, review, cancellation, and expiry endpoints (Phase 7.4.4)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import (
    PERM_REQUESTS_CREATE,
    PERM_REQUESTS_READ_ALL,
    PERM_REQUESTS_REVIEW,
)
from app.models.identity import User
from app.models.requests import RequestReview, ResourceRequest, ResourceRequestItem
from app.schemas.workflows import (
    ApproveRequestItemPayload,
    CancelRequestPayload,
    CreateRequestPayload,
    ExpireReservationsResponse,
    RejectRequestItemPayload,
    RequestItemResponse,
    RequestReviewResponse,
    ResourceRequestDetailResponse,
    ResourceRequestListResponse,
    ResourceRequestResponse,
)
from app.services.auth import AuthService
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.services.requests import RequestService

router = APIRouter(prefix="/requests", tags=["requests"])


def _has_perm(db: Session, user_id: uuid.UUID, code: str) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return code in perms


def _map_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(
        exc, (ConflictError, InsufficientStockError, DuplicateOperationError)
    ):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


@router.post(
    "",
    response_model=ResourceRequestDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create and submit a new resource request",
)
def create_request(
    payload: CreateRequestPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(require_permission(PERM_REQUESTS_CREATE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ResourceRequestDetailResponse:
    try:
        req = RequestService.create_request(
            db,
            requester_id=user.id,
            items=[(it.resource_id, it.requested_qty) for it in payload.items],
            project_id=payload.project_id,
            purpose=payload.purpose,
            needed_from=payload.needed_from,
            needed_until=payload.needed_until,
        )
    except (
        NotFoundError,
        AuthorizationError,
        ConflictError,
        ValidationError,
    ) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(req)
    items = (
        db.execute(
            select(ResourceRequestItem).where(ResourceRequestItem.request_id == req.id)
        )
        .scalars()
        .all()
    )
    return ResourceRequestDetailResponse(
        **ResourceRequestResponse.model_validate(req).model_dump(),
        items=[RequestItemResponse.model_validate(i) for i in items],
        reviews=[],
    )


@router.get(
    "",
    response_model=ResourceRequestListResponse,
    status_code=status.HTTP_200_OK,
    summary="List resource requests (scoped to caller unless requests.read_all)",
)
def list_requests(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    req_status: str | None = Query(default=None, alias="status", max_length=25),
    project_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ResourceRequestListResponse:
    stmt = select(ResourceRequest)
    count_stmt = select(func.count(ResourceRequest.id)).select_from(ResourceRequest)
    if not _has_perm(db, user.id, PERM_REQUESTS_READ_ALL):
        stmt = stmt.where(ResourceRequest.requester_id == user.id)
        count_stmt = count_stmt.where(ResourceRequest.requester_id == user.id)
    if req_status is not None and req_status.strip():
        s = req_status.strip()
        stmt = stmt.where(ResourceRequest.status == s)
        count_stmt = count_stmt.where(ResourceRequest.status == s)
    if project_id is not None:
        stmt = stmt.where(ResourceRequest.project_id == project_id)
        count_stmt = count_stmt.where(ResourceRequest.project_id == project_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(ResourceRequest.created_at.desc(), ResourceRequest.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return ResourceRequestListResponse(
        items=[ResourceRequestResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{request_id}",
    response_model=ResourceRequestDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="View resource request detail with items and reviews",
)
def get_request(
    request_id: uuid.UUID,
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ResourceRequestDetailResponse:
    req = db.execute(
        select(ResourceRequest).where(ResourceRequest.id == request_id)
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found.")
    if req.requester_id != user.id and not _has_perm(db, user.id, PERM_REQUESTS_READ_ALL):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to view this request.",
        )
    items = (
        db.execute(
            select(ResourceRequestItem).where(ResourceRequestItem.request_id == req.id)
        )
        .scalars()
        .all()
    )
    reviews = (
        db.execute(select(RequestReview).where(RequestReview.request_id == req.id))
        .scalars()
        .all()
    )
    db.commit()
    return ResourceRequestDetailResponse(
        **ResourceRequestResponse.model_validate(req).model_dump(),
        items=[RequestItemResponse.model_validate(i) for i in items],
        reviews=[RequestReviewResponse.model_validate(rv) for rv in reviews],
    )


@router.post(
    "/{request_id}/cancel",
    response_model=ResourceRequestResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel a request and release any uncollected reservations",
)
def cancel_request(
    request_id: uuid.UUID,
    payload: CancelRequestPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ResourceRequestResponse:
    req = db.execute(
        select(ResourceRequest).where(ResourceRequest.id == request_id)
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found.")
    if req.requester_id != user.id and not _has_perm(db, user.id, PERM_REQUESTS_REVIEW):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to cancel this request.",
        )
    try:
        updated = RequestService.cancel_request(
            db, request_id=request_id, actor_id=user.id, reason=payload.reason
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(updated)
    return ResourceRequestResponse.model_validate(updated)


@router.post(
    "/items/{item_id}/approve",
    response_model=RequestReviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve (full or partial) a request item and reserve stock",
)
def approve_request_item(
    item_id: uuid.UUID,
    payload: ApproveRequestItemPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    reviewer: User = Depends(require_permission(PERM_REQUESTS_REVIEW)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RequestReviewResponse:
    try:
        review = RequestService.approve_request_item(
            db,
            request_item_id=item_id,
            reviewer_id=reviewer.id,
            approve_qty=payload.approve_qty,
            reservation_expires_at=payload.reservation_expires_at,
            comment=payload.comment,
            idempotency_key=payload.idempotency_key,
        )
        db.flush()
    except (
        NotFoundError,
        AuthorizationError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(review)
    return RequestReviewResponse.model_validate(review)


@router.post(
    "/items/{item_id}/reject",
    response_model=RequestReviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a pending request item",
)
def reject_request_item(
    item_id: uuid.UUID,
    payload: RejectRequestItemPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    reviewer: User = Depends(require_permission(PERM_REQUESTS_REVIEW)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RequestReviewResponse:
    try:
        review = RequestService.reject_request_item(
            db,
            request_item_id=item_id,
            reviewer_id=reviewer.id,
            comment=payload.comment,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(review)
    return RequestReviewResponse.model_validate(review)


@router.post(
    "/expire-reservations",
    response_model=ExpireReservationsResponse,
    status_code=status.HTTP_200_OK,
    summary="Sweep and release uncollected expired pool reservations",
)
def expire_reservations(
    _csrf: None = Depends(require_csrf),  # noqa: B008
    reviewer: User = Depends(require_permission(PERM_REQUESTS_REVIEW)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ExpireReservationsResponse:
    expired_ids = RequestService.expire_due_reservations(
        db, system_actor_id=reviewer.id
    )
    db.commit()
    return ExpireReservationsResponse(
        expired_item_ids=expired_ids,
        expired_count=len(expired_ids),
    )
