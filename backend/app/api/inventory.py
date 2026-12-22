"""Read-only inventory balances and movement ledger endpoints (Phase 7.4.4)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_READ
from app.models.catalog import Resource
from app.models.identity import User
from app.models.inventory import InventoryMovement
from app.schemas.workflows import (
    InventoryMovementListResponse,
    InventoryMovementResponse,
    InventoryResourceListResponse,
    InventoryResourceResponse,
)
from app.services.inventory import available_quantity

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _to_resource_resp(res: Resource) -> InventoryResourceResponse:
    return InventoryResourceResponse(
        id=res.id,
        category_id=res.category_id,
        name=res.name,
        sku=res.sku,
        resource_type=res.resource_type,
        usage_mode=res.usage_mode,
        unit_of_measure=res.unit_of_measure,
        on_hand_qty=res.on_hand_qty,
        reserved_qty=res.reserved_qty,
        allocated_qty=res.allocated_qty,
        unavailable_qty=res.unavailable_qty,
        available_qty=available_quantity(res),
        low_stock_threshold=res.low_stock_threshold,
        is_active=res.is_active,
    )


@router.get(
    "/resources",
    response_model=InventoryResourceListResponse,
    status_code=status.HTTP_200_OK,
    summary="List resources with separate on-hand, reserved, allocated, and available quantities",
)
def list_inventory_resources(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_type: str | None = Query(default=None, max_length=20),
    is_active: bool | None = Query(default=None),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceListResponse:
    stmt = select(Resource)
    count_stmt = select(func.count(Resource.id)).select_from(Resource)
    if resource_type is not None and resource_type.strip():
        rt = resource_type.strip()
        stmt = stmt.where(Resource.resource_type == rt)
        count_stmt = count_stmt.where(Resource.resource_type == rt)
    if is_active is not None:
        stmt = stmt.where(Resource.is_active.is_(is_active))
        count_stmt = count_stmt.where(Resource.is_active.is_(is_active))

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(Resource.name.asc(), Resource.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return InventoryResourceListResponse(
        items=[_to_resource_resp(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/resources/{resource_id}",
    response_model=InventoryResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a single resource balance summary",
)
def get_inventory_resource(
    resource_id: uuid.UUID,
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceResponse:
    res = db.execute(select(Resource).where(Resource.id == resource_id)).scalar_one_or_none()
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found.")
    db.commit()
    return _to_resource_resp(res)


@router.get(
    "/movements",
    response_model=InventoryMovementListResponse,
    status_code=status.HTTP_200_OK,
    summary="List append-only inventory movement ledger entries",
)
def list_inventory_movements(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    movement_type: str | None = Query(default=None, max_length=40),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryMovementListResponse:
    stmt = select(InventoryMovement)
    count_stmt = select(func.count(InventoryMovement.id)).select_from(InventoryMovement)
    if resource_id is not None:
        stmt = stmt.where(InventoryMovement.resource_id == resource_id)
        count_stmt = count_stmt.where(InventoryMovement.resource_id == resource_id)
    if movement_type is not None and movement_type.strip():
        mt = movement_type.strip()
        stmt = stmt.where(InventoryMovement.movement_type == mt)
        count_stmt = count_stmt.where(InventoryMovement.movement_type == mt)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(InventoryMovement.created_at.desc(), InventoryMovement.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return InventoryMovementListResponse(
        items=[InventoryMovementResponse.model_validate(m) for m in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
