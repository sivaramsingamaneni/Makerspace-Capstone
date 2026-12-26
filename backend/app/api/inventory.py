"""Read-only inventory balances and movement ledger endpoints (Phase 7.4.4)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.models.catalog import Resource, ResourceAsset
from app.models.identity import User
from app.models.inventory import MOVEMENT_TYPES, InventoryMovement
from app.schemas.workflows import (
    AssetOperationResponse,
    CategoryListResponse,
    CategoryResponse,
    CreateAssetPayload,
    CreateCategoryPayload,
    CreateResourcePayload,
    InventoryAssetListResponse,
    InventoryAssetResponse,
    InventoryMovementListResponse,
    InventoryMovementResponse,
    InventoryResourceListResponse,
    InventoryResourceResponse,
    RetireAssetPayload,
    SetCategoryParentPayload,
    StockAdjustmentPayload,
    StockOperationResponse,
    StockReceiptPayload,
    UpdateAssetPayload,
    UpdateCategoryPayload,
    UpdateResourcePayload,
)
from app.services.assets import _UNSET as _ASSET_UNSET
from app.services.assets import AssetService
from app.services.categories import _UNSET, CategoryService
from app.services.errors import (
    ConflictError,
    DuplicateOperationError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from app.services.inventory import available_quantity, format_idempotency_key
from app.services.resources import _UNSET as _RES_UNSET
from app.services.resources import ResourceService, _clean_optional_ref, _resolve_idempotency_replay

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _map_cat_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (ConflictError, InsufficientStockError, DuplicateOperationError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


def _to_resource_resp(res: Resource) -> InventoryResourceResponse:
    return InventoryResourceResponse(
        id=res.id,
        category_id=res.category_id,
        name=res.name,
        sku=res.sku,
        description=res.description,
        resource_type=res.resource_type,
        usage_mode=res.usage_mode,
        unit_of_measure=res.unit_of_measure,
        location=res.location,
        on_hand_qty=res.on_hand_qty,
        reserved_qty=res.reserved_qty,
        allocated_qty=res.allocated_qty,
        unavailable_qty=res.unavailable_qty,
        available_qty=available_quantity(res),
        low_stock_threshold=res.low_stock_threshold,
        requires_approval=res.requires_approval,
        is_active=res.is_active,
        created_at=res.created_at,
        updated_at=res.updated_at,
    )


@router.get(
    "/resources",
    response_model=InventoryResourceListResponse,
    status_code=status.HTTP_200_OK,
    summary="List resources with filters, search, sorting, and derived available quantity",
)
def list_inventory_resources(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_type: str | None = Query(default=None, max_length=20),
    is_active: bool | None = Query(default=None),
    category_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    low_stock_only: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=150),
    sort_by: str = Query(default="name", max_length=30),
    sort_order: str = Query(default="asc", max_length=4),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceListResponse:
    try:
        rows, total = ResourceService.list_resources(
            db,
            limit=limit,
            offset=offset,
            resource_type=resource_type,
            is_active=is_active,
            category_id=category_id,
            low_stock_only=low_stock_only,
            q=q,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except ValidationError as exc:
        raise _map_cat_err(db, exc) from exc
    db.commit()
    return InventoryResourceListResponse(
        items=[_to_resource_resp(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/resources",
    response_model=InventoryResourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new resource catalog entry with zero initial stock (inventory.manage)",
)
def create_inventory_resource(
    payload: CreateResourcePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceResponse:
    try:
        res = ResourceService.create_resource(
            db,
            category_id=payload.category_id,
            sku=payload.sku,
            name=payload.name,
            resource_type=payload.resource_type,
            usage_mode=payload.usage_mode,
            unit_of_measure=payload.unit_of_measure,
            description=payload.description,
            location=payload.location,
            low_stock_threshold=payload.low_stock_threshold,
            requires_approval=payload.requires_approval,
            actor_id=admin.id,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resource conflicts with an existing record.",
        ) from exc
    db.refresh(res)
    return _to_resource_resp(res)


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
    try:
        res = ResourceService.get_resource(db, resource_id=resource_id)
    except NotFoundError as exc:
        raise _map_cat_err(db, exc) from exc
    db.commit()
    return _to_resource_resp(res)


@router.patch(
    "/resources/{resource_id}",
    response_model=InventoryResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Update resource metadata without modifying stock balances (inventory.manage)",
)
def update_inventory_resource(
    resource_id: uuid.UUID,
    payload: UpdateResourcePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceResponse:
    desc_val = payload.description if "description" in payload.model_fields_set else _RES_UNSET
    loc_val = payload.location if "location" in payload.model_fields_set else _RES_UNSET
    try:
        res = ResourceService.update_resource(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            category_id=payload.category_id,
            sku=payload.sku,
            name=payload.name,
            description=desc_val,
            unit_of_measure=payload.unit_of_measure,
            location=loc_val,
            low_stock_threshold=payload.low_stock_threshold,
            requires_approval=payload.requires_approval,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resource conflicts with an existing record.",
        ) from exc
    db.refresh(res)
    return _to_resource_resp(res)


@router.post(
    "/resources/{resource_id}/deactivate",
    response_model=InventoryResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-deactivate a resource without cascading to assets or movements",
)
def deactivate_inventory_resource(
    resource_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceResponse:
    try:
        res = ResourceService.deactivate_resource(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    db.refresh(res)
    return _to_resource_resp(res)


@router.post(
    "/resources/{resource_id}/receipts",
    response_model=StockOperationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record a positive stock receipt via InventoryService (inventory.manage)",
)
def record_stock_receipt(
    resource_id: uuid.UUID,
    payload: StockReceiptPayload,
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> StockOperationResponse:
    try:
        res, movement, replayed = ResourceService.record_stock_receipt(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            quantity=payload.quantity,
            reason=payload.reason,
            reference_type=payload.reference_type,
            reference_id=payload.reference_id,
            idempotency_key=payload.idempotency_key,
        )
        if replayed:
            response.status_code = status.HTTP_200_OK
        db.commit()
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Stock receipt conflicts with an existing record.",
            ) from exc
        try:
            scoped_key = format_idempotency_key("stock_receipt", payload.idempotency_key)
            clean_ref = _clean_optional_ref(payload.reference_type, payload.reference_id)
            if scoped_key is None:
                raise ConflictError("Stock receipt conflicts with an existing record.")
            res, movement = _resolve_idempotency_replay(
                db,
                scoped_key=scoped_key,
                resource_id=resource_id,
                movement_type="stock_receipt",
                quantity=payload.quantity,
                on_hand_delta=payload.quantity,
                reason=payload.reason.strip(),
                reference_type=clean_ref,
                reference_id=payload.reference_id,
            )
            response.status_code = status.HTTP_200_OK
            replayed = True
            db.commit()
        except (NotFoundError, ConflictError, ValidationError) as inner_exc:
            raise _map_cat_err(db, inner_exc) from inner_exc
    db.refresh(res)
    db.refresh(movement)
    return StockOperationResponse(
        resource=_to_resource_resp(res),
        movement=InventoryMovementResponse.model_validate(movement),
        replayed=replayed,
    )


@router.post(
    "/resources/{resource_id}/adjustments",
    response_model=StockOperationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record a validated stock adjustment via InventoryService (inventory.manage)",
)
def record_stock_adjustment(
    resource_id: uuid.UUID,
    payload: StockAdjustmentPayload,
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> StockOperationResponse:
    try:
        res, movement, replayed = ResourceService.record_stock_adjustment(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            movement_type=payload.movement_type,
            quantity_delta=payload.quantity_delta,
            reason=payload.reason,
            reference_type=payload.reference_type,
            reference_id=payload.reference_id,
            idempotency_key=payload.idempotency_key,
        )
        if replayed:
            response.status_code = status.HTTP_200_OK
        db.commit()
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Stock adjustment conflicts with an existing record.",
            ) from exc
        try:
            scoped_key = format_idempotency_key(payload.movement_type, payload.idempotency_key)
            clean_ref = _clean_optional_ref(payload.reference_type, payload.reference_id)
            if scoped_key is None:
                raise ConflictError("Stock adjustment conflicts with an existing record.")
            res, movement = _resolve_idempotency_replay(
                db,
                scoped_key=scoped_key,
                resource_id=resource_id,
                movement_type=payload.movement_type,
                quantity=abs(payload.quantity_delta),
                on_hand_delta=payload.quantity_delta,
                reason=payload.reason.strip(),
                reference_type=clean_ref,
                reference_id=payload.reference_id,
            )
            response.status_code = status.HTTP_200_OK
            replayed = True
            db.commit()
        except (NotFoundError, ConflictError, ValidationError) as inner_exc:
            raise _map_cat_err(db, inner_exc) from inner_exc
    db.refresh(res)
    db.refresh(movement)
    return StockOperationResponse(
        resource=_to_resource_resp(res),
        movement=InventoryMovementResponse.model_validate(movement),
        replayed=replayed,
    )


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
    asset_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    movement_type: str | None = Query(default=None, max_length=40),
    actor_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    from_time: datetime | None = Query(default=None),  # noqa: B008
    to_time: datetime | None = Query(default=None),  # noqa: B008
    reference_type: str | None = Query(default=None, max_length=50),
    reference_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryMovementListResponse:
    if from_time is not None and to_time is not None and from_time > to_time:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="from_time cannot be later than to_time.",
        )

    clean_ref_type = (
        reference_type.strip() if reference_type is not None and reference_type.strip() else None
    )
    if (clean_ref_type is None) != (reference_id is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="reference_type and reference_id must both be provided or both omitted.",
        )

    clean_movement_type = (
        movement_type.strip() if movement_type is not None and movement_type.strip() else None
    )
    if clean_movement_type is not None and clean_movement_type not in MOVEMENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid movement_type: '{clean_movement_type}'.",
        )

    stmt = select(InventoryMovement)
    count_stmt = select(func.count(InventoryMovement.id)).select_from(InventoryMovement)

    conditions = []
    if resource_id is not None:
        conditions.append(InventoryMovement.resource_id == resource_id)
    if asset_id is not None:
        conditions.append(InventoryMovement.asset_id == asset_id)
    if clean_movement_type is not None:
        conditions.append(InventoryMovement.movement_type == clean_movement_type)
    if actor_id is not None:
        conditions.append(InventoryMovement.actor_id == actor_id)
    if from_time is not None:
        conditions.append(InventoryMovement.created_at >= from_time)
    if to_time is not None:
        conditions.append(InventoryMovement.created_at <= to_time)
    if clean_ref_type is not None and reference_id is not None:
        conditions.append(InventoryMovement.reference_type == clean_ref_type)
        conditions.append(InventoryMovement.reference_id == reference_id)

    if conditions:
        stmt = stmt.where(*conditions)
        count_stmt = count_stmt.where(*conditions)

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


def _query_assets(
    db: Session,
    *,
    limit: int,
    offset: int,
    resource_id: uuid.UUID | None = None,
    asset_status: str | None = None,
    is_bookable: bool | None = None,
    usage_mode: str | None = None,
) -> InventoryAssetListResponse:
    stmt = select(ResourceAsset)
    count_stmt = select(func.count(ResourceAsset.id)).select_from(ResourceAsset)
    if resource_id is not None:
        stmt = stmt.where(ResourceAsset.resource_id == resource_id)
        count_stmt = count_stmt.where(ResourceAsset.resource_id == resource_id)
    if asset_status is not None and asset_status.strip():
        st = asset_status.strip()
        stmt = stmt.where(ResourceAsset.status == st)
        count_stmt = count_stmt.where(ResourceAsset.status == st)
    if is_bookable is not None:
        stmt = stmt.where(ResourceAsset.is_bookable.is_(is_bookable))
        count_stmt = count_stmt.where(ResourceAsset.is_bookable.is_(is_bookable))
    if usage_mode is not None and usage_mode.strip():
        um = usage_mode.strip()
        stmt = stmt.where(ResourceAsset.usage_mode == um)
        count_stmt = count_stmt.where(ResourceAsset.usage_mode == um)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(ResourceAsset.asset_tag.asc(), ResourceAsset.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return InventoryAssetListResponse(
        items=[InventoryAssetResponse.model_validate(a) for a in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/assets",
    response_model=InventoryAssetListResponse,
    status_code=status.HTTP_200_OK,
    summary="List serialized resource assets with status, bookability, and duration metadata",
)
def list_inventory_assets(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    asset_status: str | None = Query(default=None, alias="status", max_length=25),
    is_bookable: bool | None = Query(default=None),
    usage_mode: str | None = Query(default=None, max_length=20),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetListResponse:
    return _query_assets(
        db,
        limit=limit,
        offset=offset,
        resource_id=resource_id,
        asset_status=asset_status,
        is_bookable=is_bookable,
        usage_mode=usage_mode,
    )


@router.get(
    "/resources/{resource_id}/assets",
    response_model=InventoryAssetListResponse,
    status_code=status.HTTP_200_OK,
    summary="List serialized assets belonging to a specific parent resource",
)
def list_resource_assets(
    resource_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    asset_status: str | None = Query(default=None, alias="status", max_length=25),
    is_bookable: bool | None = Query(default=None),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetListResponse:
    parent = db.execute(
        select(Resource.id).where(Resource.id == resource_id)
    ).scalar_one_or_none()
    if parent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found.")
    return _query_assets(
        db,
        limit=limit,
        offset=offset,
        resource_id=resource_id,
        asset_status=asset_status,
        is_bookable=is_bookable,
    )


@router.post(
    "/resources/{resource_id}/assets",
    response_model=AssetOperationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register one serialized asset (qty=1) with stock_receipt movement (inventory.manage)",
)
def register_resource_asset(
    resource_id: uuid.UUID,
    payload: CreateAssetPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssetOperationResponse:
    try:
        asset, res, movement = AssetService.register_asset(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            asset_tag=payload.asset_tag,
            serial_number=payload.serial_number,
            condition=payload.condition,
            is_bookable=payload.is_bookable,
            max_booking_duration_minutes=payload.max_booking_duration_minutes,
            location=payload.location,
            purchased_at=payload.purchased_at,
            notes=payload.notes,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )
        db.commit()
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Asset conflicts with an existing record.",
        ) from exc
    db.refresh(asset)
    db.refresh(res)
    db.refresh(movement)
    return AssetOperationResponse(
        asset=InventoryAssetResponse.model_validate(asset),
        resource=_to_resource_resp(res),
        movement=InventoryMovementResponse.model_validate(movement),
    )


@router.patch(
    "/assets/{asset_id}",
    response_model=InventoryAssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Update serialized asset metadata without changing lifecycle status (inventory.manage)",
)
def update_asset_metadata(
    asset_id: uuid.UUID,
    payload: UpdateAssetPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetResponse:
    fields = payload.model_fields_set
    try:
        asset = AssetService.update_asset_metadata(
            db,
            asset_id=asset_id,
            actor_id=admin.id,
            asset_tag=payload.asset_tag,
            serial_number=payload.serial_number if "serial_number" in fields else _ASSET_UNSET,
            condition=payload.condition,
            is_bookable=payload.is_bookable,
            max_booking_duration_minutes=(
                payload.max_booking_duration_minutes
                if "max_booking_duration_minutes" in fields
                else _ASSET_UNSET
            ),
            location=payload.location if "location" in fields else _ASSET_UNSET,
            purchased_at=payload.purchased_at if "purchased_at" in fields else _ASSET_UNSET,
            notes=payload.notes if "notes" in fields else _ASSET_UNSET,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Asset conflicts with an existing record.",
        ) from exc
    db.refresh(asset)
    return InventoryAssetResponse.model_validate(asset)


@router.post(
    "/assets/{asset_id}/retire",
    response_model=AssetOperationResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-retire an available asset with retirement_disposal movement (inventory.manage)",
)
def retire_asset(
    asset_id: uuid.UUID,
    payload: RetireAssetPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssetOperationResponse:
    try:
        asset, res, movement = AssetService.retire_asset(
            db,
            asset_id=asset_id,
            actor_id=admin.id,
            reason=payload.reason,
            idempotency_key=payload.idempotency_key,
        )
        db.commit()
    except (
        NotFoundError,
        ConflictError,
        InsufficientStockError,
        DuplicateOperationError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Asset retirement conflicts with an existing record.",
        ) from exc
    db.refresh(asset)
    db.refresh(res)
    db.refresh(movement)
    return AssetOperationResponse(
        asset=InventoryAssetResponse.model_validate(asset),
        resource=_to_resource_resp(res),
        movement=InventoryMovementResponse.model_validate(movement),
    )


@router.get(
    "/categories",
    response_model=CategoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="List resource categories with pagination and hierarchy filters",
)
def list_categories(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    is_active: bool | None = Query(default=None),
    parent_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    root_only: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=100),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryListResponse:
    rows, total = CategoryService.list_categories(
        db,
        limit=limit,
        offset=offset,
        is_active=is_active,
        parent_id=parent_id,
        root_only=root_only,
        q=q,
    )
    db.commit()
    return CategoryListResponse(
        items=[CategoryResponse.model_validate(c) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/categories/{category_id}",
    response_model=CategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a single resource category by ID",
)
def get_category(
    category_id: uuid.UUID,
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    try:
        category = CategoryService.get_category(db, category_id=category_id)
    except NotFoundError as exc:
        raise _map_cat_err(db, exc) from exc
    db.commit()
    return CategoryResponse.model_validate(category)


@router.post(
    "/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new resource category (requires inventory.manage)",
)
def create_category(
    payload: CreateCategoryPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    try:
        category = CategoryService.create_category(
            db,
            name=payload.name,
            slug=payload.slug,
            description=payload.description,
            parent_id=payload.parent_id,
            actor_id=admin.id,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category conflicts with an existing record.",
        ) from exc
    db.refresh(category)
    return CategoryResponse.model_validate(category)


@router.patch(
    "/categories/{category_id}",
    response_model=CategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Update category metadata (requires inventory.manage)",
)
def update_category(
    category_id: uuid.UUID,
    payload: UpdateCategoryPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    desc_val = payload.description if "description" in payload.model_fields_set else _UNSET
    try:
        category = CategoryService.update_category(
            db,
            category_id=category_id,
            actor_id=admin.id,
            name=payload.name,
            slug=payload.slug,
            description=desc_val,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category conflicts with an existing record.",
        ) from exc
    db.refresh(category)
    return CategoryResponse.model_validate(category)


@router.patch(
    "/categories/{category_id}/parent",
    response_model=CategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Change a category's parent with cycle prevention (requires inventory.manage)",
)
def set_category_parent(
    category_id: uuid.UUID,
    payload: SetCategoryParentPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    try:
        category = CategoryService.set_parent(
            db,
            category_id=category_id,
            parent_id=payload.parent_id,
            actor_id=admin.id,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    db.refresh(category)
    return CategoryResponse.model_validate(category)


@router.post(
    "/categories/{category_id}/deactivate",
    response_model=CategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-deactivate a category without cascading to children (requires inventory.manage)",
)
def deactivate_category(
    category_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    try:
        category = CategoryService.deactivate_category(
            db,
            category_id=category_id,
            actor_id=admin.id,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
    db.refresh(category)
    return CategoryResponse.model_validate(category)
