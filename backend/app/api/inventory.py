"""Read-only inventory balances and movement ledger endpoints (Phase 7.4.4)."""

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import (
    PERM_INVENTORY_BROWSE,
    PERM_INVENTORY_MANAGE,
    PERM_INVENTORY_READ,
)
from app.models.catalog import Resource, ResourceAsset
from app.models.identity import User
from app.models.inventory import MOVEMENT_TYPES, InventoryMovement
from app.schemas.workflows import (
    AssetOperationResponse,
    CatalogCategoryListResponse,
    CatalogCategoryResponse,
    CatalogResourceListResponse,
    CatalogResourceResponse,
    CategoryListResponse,
    CategoryResponse,
    CreateAssetPayload,
    CreateCategoryPayload,
    CreateResourcePayload,
    InventoryAssetAdminDetailResponse,
    InventoryAssetListResponse,
    InventoryAssetResponse,
    InventoryMovementListResponse,
    InventoryMovementResponse,
    InventoryResourceListResponse,
    InventoryResourceResponse,
    PhysicalCountPayload,
    PhysicalCountResponse,
    ReactivatePayload,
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
from app.services.idempotency import (
    compute_request_hash,
    format_decimal_3,
    lookup_idempotency_record,
    normalize_idempotency_key,
    parse_revision,
    store_idempotency_record,
)
from app.services.inventory import available_quantity
from app.services.resources import _UNSET as _RES_UNSET
from app.services.resources import ResourceService, _clean_optional_ref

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
        inventory_revision=str(int(res.inventory_revision or 0)),
        requires_approval=res.requires_approval,
        is_active=res.is_active,
        created_at=res.created_at,
        updated_at=res.updated_at,
    )


def _to_catalog_resource_resp(res: Resource) -> CatalogResourceResponse:
    avail = available_quantity(res)
    return CatalogResourceResponse(
        id=res.id,
        category_id=res.category_id,
        name=res.name,
        description=res.description,
        resource_type=res.resource_type,
        usage_mode=res.usage_mode,
        unit_of_measure=res.unit_of_measure,
        requires_approval=res.requires_approval,
        in_stock=avail > Decimal(0),
        available_qty=avail,
    )


@router.get(
    "/catalog/resources",
    response_model=CatalogResourceListResponse,
    status_code=status.HTTP_200_OK,
    summary="Browse active catalog resources (student-safe allowlist; inventory.browse)",
)
def browse_catalog_resources(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_type: str | None = Query(default=None, max_length=20),
    category_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    in_stock_only: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=150),
    _user: User = Depends(require_permission(PERM_INVENTORY_BROWSE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CatalogResourceListResponse:
    avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
    conditions = [Resource.is_active.is_(True)]
    if resource_type is not None and resource_type.strip():
        conditions.append(Resource.resource_type == resource_type.strip())
    if category_id is not None:
        conditions.append(Resource.category_id == category_id)
    if in_stock_only:
        conditions.append(avail_expr > Decimal(0))
    if q is not None and q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(Resource.name.ilike(f"%{escaped}%", escape="\\"))

    total = int(
        db.execute(select(func.count(Resource.id)).where(*conditions)).scalar_one()
    )
    rows = (
        db.execute(
            select(Resource)
            .where(*conditions)
            .order_by(Resource.name.asc(), Resource.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return CatalogResourceListResponse(
        items=[_to_catalog_resource_resp(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/catalog/resources/{resource_id}",
    response_model=CatalogResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve one active catalog resource (student-safe allowlist; inventory.browse)",
)
def get_catalog_resource(
    resource_id: uuid.UUID,
    _user: User = Depends(require_permission(PERM_INVENTORY_BROWSE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CatalogResourceResponse:
    res = db.execute(
        select(Resource).where(Resource.id == resource_id, Resource.is_active.is_(True))
    ).scalar_one_or_none()
    if res is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Catalog resource '{resource_id}' not found.",
        )
    db.commit()
    return _to_catalog_resource_resp(res)


@router.get(
    "/catalog/categories",
    response_model=CatalogCategoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="Browse active catalog categories (student-safe allowlist; inventory.browse)",
)
def browse_catalog_categories(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    parent_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    root_only: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=100),
    _user: User = Depends(require_permission(PERM_INVENTORY_BROWSE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CatalogCategoryListResponse:
    rows, total = CategoryService.list_categories(
        db,
        limit=limit,
        offset=offset,
        is_active=True,
        parent_id=parent_id,
        root_only=root_only,
        q=q,
    )
    db.commit()
    return CatalogCategoryListResponse(
        items=[CatalogCategoryResponse.model_validate(c) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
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
    usage_mode: str | None = Query(default=None, max_length=20),
    requires_approval: bool | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    category_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    low_stock_only: bool = Query(default=False),
    out_of_stock_only: bool = Query(default=False),
    stock_status: str | None = Query(default=None, max_length=20),
    location: str | None = Query(default=None, max_length=150),
    min_available_qty: Decimal | None = Query(default=None),  # noqa: B008
    max_available_qty: Decimal | None = Query(default=None),  # noqa: B008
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
            usage_mode=usage_mode,
            requires_approval=requires_approval,
            is_active=is_active,
            category_id=category_id,
            low_stock_only=low_stock_only,
            out_of_stock_only=out_of_stock_only,
            stock_status=stock_status,
            location=location,
            min_available_qty=min_available_qty,
            max_available_qty=max_available_qty,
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    "/resources/{resource_id}/reactivate",
    response_model=InventoryResourceResponse,
    status_code=status.HTTP_200_OK,
    summary="Reactivate a resource without cascading (inventory.read + inventory.manage)",
)
def reactivate_inventory_resource(
    resource_id: uuid.UUID,
    payload: ReactivatePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryResourceResponse:
    try:
        res = ResourceService.reactivate_resource(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            reason=payload.reason,
        )
        db.commit()
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_cat_err(db, exc) from exc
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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


def _replay_model(
    model_cls: (
        type[StockOperationResponse] | type[PhysicalCountResponse] | type[AssetOperationResponse]
    ),
    stored_body: dict,
    response: Response,
):
    response.status_code = status.HTTP_200_OK
    replayed_body = dict(stored_body)
    replayed_body["replayed"] = True
    return model_cls.model_validate(replayed_body)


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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> StockOperationResponse:
    try:
        idem_key = normalize_idempotency_key(payload.idempotency_key)
        expected_rev = (
            parse_revision(payload.expected_revision)
            if payload.expected_revision is not None
            else None
        )
        clean_ref = _clean_optional_ref(payload.reference_type, payload.reference_id)
        norm_qty_str = format_decimal_3(payload.quantity, field="quantity")
        req_hash = compute_request_hash(
            {
                "resource_id": str(resource_id),
                "quantity": norm_qty_str,
                "reason": payload.reason.strip(),
                "expected_revision": str(expected_rev) if expected_rev is not None else None,
                "reference_type": clean_ref,
                "reference_id": str(payload.reference_id) if payload.reference_id else None,
            }
        )
        if idem_key is not None:
            hit = lookup_idempotency_record(
                db,
                actor_id=admin.id,
                operation="stock_receipt",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
            )
            if hit is not None:
                db.commit()
                return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]

        res, movement, replayed = ResourceService.record_stock_receipt(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            quantity=payload.quantity,
            reason=payload.reason,
            expected_revision=expected_rev,
            reference_type=clean_ref,
            reference_id=payload.reference_id,
            idempotency_key=idem_key,
        )
        db.flush()
        db.refresh(res)
        db.refresh(movement)
        result = StockOperationResponse(
            resource=_to_resource_resp(res),
            movement=InventoryMovementResponse.model_validate(movement),
            replayed=replayed,
        )
        if replayed:
            response.status_code = status.HTTP_200_OK
        elif idem_key is not None:
            store_idempotency_record(
                db,
                actor_id=admin.id,
                operation="stock_receipt",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
                response_status=status.HTTP_201_CREATED,
                response_body=result.model_dump(mode="json"),
            )
        db.commit()
        return result
    except (
        ConflictError,
        DuplicateOperationError,
    ) as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="stock_receipt",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise _map_cat_err(db, exc) from exc
    except (
        NotFoundError,
        InsufficientStockError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="stock_receipt",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stock receipt conflicts with an existing record.",
        ) from exc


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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> StockOperationResponse:
    try:
        idem_key = normalize_idempotency_key(payload.idempotency_key)
        expected_rev = (
            parse_revision(payload.expected_revision)
            if payload.expected_revision is not None
            else None
        )
        clean_ref = _clean_optional_ref(payload.reference_type, payload.reference_id)
        norm_delta_str = format_decimal_3(payload.quantity_delta, field="quantity_delta")
        req_hash = compute_request_hash(
            {
                "resource_id": str(resource_id),
                "movement_type": payload.movement_type,
                "quantity_delta": norm_delta_str,
                "reason": payload.reason.strip(),
                "expected_revision": str(expected_rev) if expected_rev is not None else None,
                "reference_type": clean_ref,
                "reference_id": str(payload.reference_id) if payload.reference_id else None,
            }
        )
        if idem_key is not None:
            hit = lookup_idempotency_record(
                db,
                actor_id=admin.id,
                operation="stock_adjustment",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
            )
            if hit is not None:
                db.commit()
                return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]

        res, movement, replayed = ResourceService.record_stock_adjustment(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            movement_type=payload.movement_type,
            quantity_delta=payload.quantity_delta,
            reason=payload.reason,
            expected_revision=expected_rev,
            reference_type=clean_ref,
            reference_id=payload.reference_id,
            idempotency_key=idem_key,
        )
        db.flush()
        db.refresh(res)
        db.refresh(movement)
        result = StockOperationResponse(
            resource=_to_resource_resp(res),
            movement=InventoryMovementResponse.model_validate(movement),
            replayed=replayed,
        )
        if replayed:
            response.status_code = status.HTTP_200_OK
        elif idem_key is not None:
            store_idempotency_record(
                db,
                actor_id=admin.id,
                operation="stock_adjustment",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
                response_status=status.HTTP_201_CREATED,
                response_body=result.model_dump(mode="json"),
            )
        db.commit()
        return result
    except (
        ConflictError,
        DuplicateOperationError,
    ) as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="stock_adjustment",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise _map_cat_err(db, exc) from exc
    except (
        NotFoundError,
        InsufficientStockError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="stock_adjustment",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(StockOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stock adjustment conflicts with an existing record.",
        ) from exc


@router.post(
    "/resources/{resource_id}/physical-counts",
    response_model=PhysicalCountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Verify physical count under mandatory expected_revision (inventory.manage)",
)
def record_physical_count(
    resource_id: uuid.UUID,
    payload: PhysicalCountPayload,
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PhysicalCountResponse:
    try:
        idem_key = normalize_idempotency_key(payload.idempotency_key)
        expected_rev = parse_revision(payload.expected_revision)
        norm_counted_str = format_decimal_3(payload.counted_quantity, field="counted_quantity")
        req_hash = compute_request_hash(
            {
                "resource_id": str(resource_id),
                "counted_quantity": norm_counted_str,
                "expected_revision": str(expected_rev),
                "reason": payload.reason.strip(),
            }
        )
        if idem_key is not None:
            hit = lookup_idempotency_record(
                db,
                actor_id=admin.id,
                operation="physical_count",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
            )
            if hit is not None:
                db.commit()
                return _replay_model(PhysicalCountResponse, hit.response_body, response)  # type: ignore[return-value]

        res, movement, no_change = ResourceService.record_physical_count(
            db,
            resource_id=resource_id,
            actor_id=admin.id,
            counted_quantity=payload.counted_quantity,
            expected_revision=expected_rev,
            reason=payload.reason,
            idempotency_key=idem_key,
        )
        db.flush()
        db.refresh(res)
        mv_resp = None
        if movement is not None:
            db.refresh(movement)
            mv_resp = InventoryMovementResponse.model_validate(movement)
        http_status = status.HTTP_200_OK if no_change else status.HTTP_201_CREATED
        response.status_code = http_status
        result = PhysicalCountResponse(
            resource=_to_resource_resp(res),
            movement=mv_resp,
            no_change=no_change,
            replayed=False,
        )
        if idem_key is not None:
            store_idempotency_record(
                db,
                actor_id=admin.id,
                operation="physical_count",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
                response_status=http_status,
                response_body=result.model_dump(mode="json"),
            )
        db.commit()
        return result
    except (
        ConflictError,
        DuplicateOperationError,
    ) as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="physical_count",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(PhysicalCountResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise _map_cat_err(db, exc) from exc
    except (
        NotFoundError,
        InsufficientStockError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="physical_count",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(PhysicalCountResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Physical count conflicts with an existing record.",
        ) from exc


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_tz_aware(dt: datetime) -> bool:
    return dt.tzinfo is not None and dt.utcoffset() is not None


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
    q: str | None = Query(default=None, max_length=150),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryMovementListResponse:
    if from_time is not None and not _is_tz_aware(from_time):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="from_time must be timezone-aware.",
        )
    if to_time is not None and not _is_tz_aware(to_time):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="to_time must be timezone-aware.",
        )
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

    stmt = (
        select(
            InventoryMovement,
            Resource.name.label("resource_name"),
            Resource.sku.label("resource_sku"),
            ResourceAsset.asset_tag.label("asset_tag"),
            User.full_name.label("actor_name"),
        )
        .outerjoin(Resource, Resource.id == InventoryMovement.resource_id)
        .outerjoin(ResourceAsset, ResourceAsset.id == InventoryMovement.asset_id)
        .outerjoin(User, User.id == InventoryMovement.actor_id)
    )
    count_stmt = (
        select(func.count(InventoryMovement.id))
        .select_from(InventoryMovement)
        .outerjoin(Resource, Resource.id == InventoryMovement.resource_id)
        .outerjoin(ResourceAsset, ResourceAsset.id == InventoryMovement.asset_id)
    )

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
    if q is not None and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        conditions.append(
            or_(
                Resource.name.ilike(pattern, escape="\\"),
                Resource.sku.ilike(pattern, escape="\\"),
                ResourceAsset.asset_tag.ilike(pattern, escape="\\"),
                InventoryMovement.reason.ilike(pattern, escape="\\"),
            )
        )

    if conditions:
        stmt = stmt.where(*conditions)
        count_stmt = count_stmt.where(*conditions)

    total = int(db.execute(count_stmt).scalar_one())
    rows = db.execute(
        stmt.order_by(InventoryMovement.created_at.desc(), InventoryMovement.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    db.commit()
    items = []
    for mv, res_name, res_sku, asset_tag, actor_name in rows:
        item = InventoryMovementResponse.model_validate(mv)
        item.resource_name = res_name
        item.resource_sku = res_sku
        item.asset_tag = asset_tag
        item.actor_name = actor_name
        items.append(item)
    return InventoryMovementListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


_ASSET_SORT_FIELDS = {"asset_tag", "created_at", "updated_at", "status", "condition"}


def _to_asset_resp(
    asset: ResourceAsset,
    resource_name: str | None = None,
    resource_sku: str | None = None,
) -> InventoryAssetResponse:
    resp = InventoryAssetResponse.model_validate(asset)
    resp.resource_name = resource_name
    resp.resource_sku = resource_sku
    return resp


def _query_assets(
    db: Session,
    *,
    limit: int,
    offset: int,
    resource_id: uuid.UUID | None = None,
    asset_status: str | None = None,
    condition: str | None = None,
    category_id: uuid.UUID | None = None,
    is_bookable: bool | None = None,
    usage_mode: str | None = None,
    q: str | None = None,
    sort_by: str = "asset_tag",
    sort_order: str = "asc",
) -> InventoryAssetListResponse:
    if sort_by not in _ASSET_SORT_FIELDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Unsupported sort_by field '{sort_by}'. "
                f"Allowed: {', '.join(sorted(_ASSET_SORT_FIELDS))}."
            ),
        )
    if sort_order not in ("asc", "desc"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="sort_order must be 'asc' or 'desc'.",
        )

    stmt = (
        select(ResourceAsset, Resource.name, Resource.sku)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
    )
    count_stmt = (
        select(func.count(ResourceAsset.id))
        .select_from(ResourceAsset)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
    )
    conditions = []
    if resource_id is not None:
        conditions.append(ResourceAsset.resource_id == resource_id)
    if asset_status is not None and asset_status.strip():
        conditions.append(ResourceAsset.status == asset_status.strip())
    if condition is not None and condition.strip():
        conditions.append(ResourceAsset.condition == condition.strip())
    if category_id is not None:
        conditions.append(Resource.category_id == category_id)
    if is_bookable is not None:
        conditions.append(ResourceAsset.is_bookable.is_(is_bookable))
    if usage_mode is not None and usage_mode.strip():
        conditions.append(ResourceAsset.usage_mode == usage_mode.strip())
    if q is not None and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        conditions.append(
            or_(
                ResourceAsset.asset_tag.ilike(pattern, escape="\\"),
                ResourceAsset.serial_number.ilike(pattern, escape="\\"),
                ResourceAsset.location.ilike(pattern, escape="\\"),
                Resource.name.ilike(pattern, escape="\\"),
                Resource.sku.ilike(pattern, escape="\\"),
            )
        )

    if conditions:
        stmt = stmt.where(*conditions)
        count_stmt = count_stmt.where(*conditions)

    sort_map = {
        "asset_tag": ResourceAsset.asset_tag,
        "created_at": ResourceAsset.created_at,
        "updated_at": ResourceAsset.updated_at,
        "status": ResourceAsset.status,
        "condition": ResourceAsset.condition,
    }
    col = sort_map[sort_by]
    order = col.desc() if sort_order == "desc" else col.asc()

    total = int(db.execute(count_stmt).scalar_one())
    rows = db.execute(
        stmt.order_by(order, ResourceAsset.id.asc()).limit(limit).offset(offset)
    ).all()
    db.commit()
    return InventoryAssetListResponse(
        items=[_to_asset_resp(a, r_name, r_sku) for a, r_name, r_sku in rows],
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
    condition: str | None = Query(default=None, max_length=25),
    category_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    is_bookable: bool | None = Query(default=None),
    usage_mode: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=150),
    sort_by: str = Query(default="asset_tag", max_length=25),
    sort_order: str = Query(default="asc", max_length=4),
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetListResponse:
    return _query_assets(
        db,
        limit=limit,
        offset=offset,
        resource_id=resource_id,
        asset_status=asset_status,
        condition=condition,
        category_id=category_id,
        is_bookable=is_bookable,
        usage_mode=usage_mode,
        q=q,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get(
    "/assets/{asset_id}",
    response_model=InventoryAssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a serialized asset detail including retired units (no internal notes)",
)
def get_inventory_asset(
    asset_id: uuid.UUID,
    _user: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetResponse:
    row = db.execute(
        select(ResourceAsset, Resource.name, Resource.sku)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
        .where(ResourceAsset.id == asset_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")
    asset, r_name, r_sku = row
    db.commit()
    return _to_asset_resp(asset, r_name, r_sku)


@router.get(
    "/assets/{asset_id}/admin",
    response_model=InventoryAssetAdminDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Privileged serialized asset detail including internal notes (inventory.manage)",
)
def get_inventory_asset_admin_detail(
    asset_id: uuid.UUID,
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    _admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> InventoryAssetAdminDetailResponse:
    row = db.execute(
        select(ResourceAsset, Resource.name, Resource.sku)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
        .where(ResourceAsset.id == asset_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")
    asset, r_name, r_sku = row
    db.commit()
    resp = InventoryAssetAdminDetailResponse.model_validate(asset)
    resp.resource_name = r_name
    resp.resource_sku = r_sku
    return resp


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
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssetOperationResponse:
    try:
        idem_key = normalize_idempotency_key(payload.idempotency_key)
        req_hash = compute_request_hash(
            {
                "resource_id": str(resource_id),
                "asset_tag": payload.asset_tag.strip(),
                "serial_number": (
                    payload.serial_number.strip()
                    if payload.serial_number and payload.serial_number.strip()
                    else None
                ),
                "condition": payload.condition,
                "is_bookable": payload.is_bookable,
                "max_booking_duration_minutes": payload.max_booking_duration_minutes,
                "location": (
                    payload.location.strip()
                    if payload.location and payload.location.strip()
                    else None
                ),
                "purchased_at": (
                    payload.purchased_at.isoformat() if payload.purchased_at is not None else None
                ),
                "notes": payload.notes.strip() if payload.notes and payload.notes.strip() else None,
                "reason": payload.reason.strip(),
            }
        )
        if idem_key is not None:
            hit = lookup_idempotency_record(
                db,
                actor_id=admin.id,
                operation="asset_register",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
            )
            if hit is not None:
                db.commit()
                return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]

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
            idempotency_key=idem_key,
        )
        db.flush()
        db.refresh(asset)
        db.refresh(res)
        db.refresh(movement)
        result = AssetOperationResponse(
            asset=InventoryAssetResponse.model_validate(asset),
            resource=_to_resource_resp(res),
            movement=InventoryMovementResponse.model_validate(movement),
            replayed=False,
        )
        if idem_key is not None:
            store_idempotency_record(
                db,
                actor_id=admin.id,
                operation="asset_register",
                idempotency_key=idem_key,
                target_type="resource",
                target_id=resource_id,
                request_hash=req_hash,
                response_status=status.HTTP_201_CREATED,
                response_body=result.model_dump(mode="json"),
            )
        db.commit()
        return result
    except (
        ConflictError,
        DuplicateOperationError,
    ) as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="asset_register",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise _map_cat_err(db, exc) from exc
    except (
        NotFoundError,
        InsufficientStockError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="asset_register",
                    idempotency_key=idem_key or "",
                    target_type="resource",
                    target_id=resource_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Asset conflicts with an existing record.",
        ) from exc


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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    response: Response,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssetOperationResponse:
    try:
        idem_key = normalize_idempotency_key(payload.idempotency_key)
        req_hash = compute_request_hash(
            {
                "asset_id": str(asset_id),
                "reason": payload.reason.strip(),
            }
        )
        if idem_key is not None:
            hit = lookup_idempotency_record(
                db,
                actor_id=admin.id,
                operation="asset_retire",
                idempotency_key=idem_key,
                target_type="resource_asset",
                target_id=asset_id,
                request_hash=req_hash,
            )
            if hit is not None:
                db.commit()
                return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]

        asset, res, movement = AssetService.retire_asset(
            db,
            asset_id=asset_id,
            actor_id=admin.id,
            reason=payload.reason,
            idempotency_key=idem_key,
        )
        db.flush()
        db.refresh(asset)
        db.refresh(res)
        db.refresh(movement)
        result = AssetOperationResponse(
            asset=InventoryAssetResponse.model_validate(asset),
            resource=_to_resource_resp(res),
            movement=InventoryMovementResponse.model_validate(movement),
            replayed=False,
        )
        if idem_key is not None:
            store_idempotency_record(
                db,
                actor_id=admin.id,
                operation="asset_retire",
                idempotency_key=idem_key,
                target_type="resource_asset",
                target_id=asset_id,
                request_hash=req_hash,
                response_status=status.HTTP_200_OK,
                response_body=result.model_dump(mode="json"),
            )
        db.commit()
        return result
    except (
        ConflictError,
        DuplicateOperationError,
    ) as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="asset_retire",
                    idempotency_key=idem_key or "",
                    target_type="resource_asset",
                    target_id=asset_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise _map_cat_err(db, exc) from exc
    except (
        NotFoundError,
        InsufficientStockError,
        ValidationError,
    ) as exc:
        raise _map_cat_err(db, exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            try:
                hit = lookup_idempotency_record(
                    db,
                    actor_id=admin.id,
                    operation="asset_retire",
                    idempotency_key=idem_key or "",
                    target_type="resource_asset",
                    target_id=asset_id,
                    request_hash=req_hash,
                )
                if hit is not None:
                    db.commit()
                    return _replay_model(AssetOperationResponse, hit.response_body, response)  # type: ignore[return-value]
            except (NotFoundError, ConflictError, ValidationError) as inner_exc:
                raise _map_cat_err(db, inner_exc) from inner_exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Asset retirement conflicts with an existing record.",
        ) from exc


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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
    "/categories/{category_id}/reactivate",
    response_model=CategoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Reactivate a category if all ancestors are active (inventory.read + inventory.manage)",
)
def reactivate_category(
    category_id: uuid.UUID,
    payload: ReactivatePayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
    admin: User = Depends(require_permission(PERM_INVENTORY_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CategoryResponse:
    try:
        category = CategoryService.reactivate_category(
            db,
            category_id=category_id,
            actor_id=admin.id,
            reason=payload.reason,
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
    _reader: User = Depends(require_permission(PERM_INVENTORY_READ)),  # noqa: B008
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
