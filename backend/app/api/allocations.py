"""Allocation checkout/direct issue and return endpoints (Phase 7.4.4)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import PERM_ALLOCATIONS_MANAGE, PERM_RETURNS_RECORD
from app.models.identity import User
from app.models.requests import ResourceAllocation
from app.schemas.workflows import (
    AllocationListResponse,
    AllocationResponse,
    CheckoutRequestItemPayload,
    DirectAllocationPayload,
    RecordReturnPayload,
    ReturnResponse,
)
from app.services.allocations import AllocationService
from app.services.auth import AuthService
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.services.returns import ReturnService

router = APIRouter(prefix="/allocations", tags=["allocations"])


def _has_perm(db: Session, user_id: uuid.UUID, code: str) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return code in perms


def _map_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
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
    "/checkout",
    response_model=AllocationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Check out reserved stock for an approved request item",
)
def checkout_request_item(
    payload: CheckoutRequestItemPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_ALLOCATIONS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AllocationResponse:
    try:
        alloc = AllocationService.checkout_request_item(
            db,
            request_item_id=payload.request_item_id,
            allocated_by=staff.id,
            allocated_qty=payload.allocated_qty,
            asset_id=payload.asset_id,
            due_at=payload.due_at,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
        )
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(alloc)
    return AllocationResponse.model_validate(alloc)


@router.post(
    "/direct",
    response_model=AllocationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Issue stock directly without a prior request",
)
def direct_allocation(
    payload: DirectAllocationPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_ALLOCATIONS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AllocationResponse:
    try:
        alloc = AllocationService.create_direct_allocation(
            db,
            resource_id=payload.resource_id,
            allocated_by=staff.id,
            allocated_to=payload.allocated_to,
            allocated_qty=payload.allocated_qty,
            notes=payload.notes,
            asset_id=payload.asset_id,
            project_id=payload.project_id,
            due_at=payload.due_at,
            idempotency_key=payload.idempotency_key,
        )
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(alloc)
    return AllocationResponse.model_validate(alloc)


@router.get(
    "",
    response_model=AllocationListResponse,
    status_code=status.HTTP_200_OK,
    summary="List allocations (scoped to recipient unless allocations.manage)",
)
def list_allocations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    alloc_status: str | None = Query(default=None, alias="status", max_length=25),
    resource_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AllocationListResponse:
    stmt = select(ResourceAllocation)
    count_stmt = select(func.count(ResourceAllocation.id)).select_from(ResourceAllocation)
    if not _has_perm(db, user.id, PERM_ALLOCATIONS_MANAGE):
        stmt = stmt.where(ResourceAllocation.allocated_to == user.id)
        count_stmt = count_stmt.where(ResourceAllocation.allocated_to == user.id)
    if alloc_status is not None and alloc_status.strip():
        s = alloc_status.strip()
        stmt = stmt.where(ResourceAllocation.status == s)
        count_stmt = count_stmt.where(ResourceAllocation.status == s)
    if resource_id is not None:
        stmt = stmt.where(ResourceAllocation.resource_id == resource_id)
        count_stmt = count_stmt.where(ResourceAllocation.resource_id == resource_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(ResourceAllocation.created_at.desc(), ResourceAllocation.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return AllocationListResponse(
        items=[AllocationResponse.model_validate(a) for a in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{allocation_id}",
    response_model=AllocationResponse,
    status_code=status.HTTP_200_OK,
    summary="View a single allocation record",
)
def get_allocation(
    allocation_id: uuid.UUID,
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AllocationResponse:
    alloc = db.execute(
        select(ResourceAllocation).where(ResourceAllocation.id == allocation_id)
    ).scalar_one_or_none()
    if alloc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Allocation not found.")
    if alloc.allocated_to != user.id and not _has_perm(db, user.id, PERM_ALLOCATIONS_MANAGE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to view this allocation.",
        )
    db.commit()
    return AllocationResponse.model_validate(alloc)


@router.post(
    "/{allocation_id}/returns",
    response_model=ReturnResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record a partial, full, damaged, lost, or unused consumable return",
)
def record_return(
    allocation_id: uuid.UUID,
    payload: RecordReturnPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_RETURNS_RECORD)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ReturnResponse:
    try:
        ret = ReturnService.record_return(
            db,
            allocation_id=allocation_id,
            received_by=staff.id,
            returned_qty=payload.returned_qty,
            return_condition=payload.return_condition,
            asset_id=payload.asset_id,
            verified_unopened=payload.verified_unopened,
            verified_by=staff.id if payload.verified_unopened else None,
            verified_at=payload.verified_at,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
        )
    except (
        NotFoundError,
        ConflictError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(ret)
    return ReturnResponse.model_validate(ret)
