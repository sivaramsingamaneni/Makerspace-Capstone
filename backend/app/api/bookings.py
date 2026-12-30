"""Onsite machine booking, availability, and extension endpoints (Phase 7.4.5)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf, require_permission
from app.core.database import get_db
from app.core.permissions import (
    PERM_BOOKINGS_CREATE,
    PERM_BOOKINGS_MANAGE,
    PERM_BOOKINGS_READ_ALL,
)
from app.models.bookings import BookingExtension, MachineBooking
from app.models.catalog import Resource, ResourceAsset
from app.models.identity import User
from app.models.maintenance import MaintenanceRecord
from app.schemas.operations import (
    AssetAvailabilityResponse,
    BookableAssetListResponse,
    BookableAssetResponse,
    BookingDetailResponse,
    BookingExtensionResponse,
    BookingListResponse,
    BookingResponse,
    BusyWindow,
    CancelBookingPayload,
    CreateBookingPayload,
    RequestExtensionPayload,
    ReviewBookingPayload,
    ReviewExtensionPayload,
)
from app.services.auth import AuthService
from app.services.bookings import (
    ACTIVE_BOOKING_STATUSES,
    ACTIVE_MAINTENANCE_STATUSES,
    BookingService,
)
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)

router = APIRouter(prefix="/bookings", tags=["bookings"])


def _has_perm(db: Session, user_id: uuid.UUID, code: str) -> bool:
    _roles, perms = AuthService.get_user_roles_and_permissions(db, user_id=user_id)
    return code in perms


def _map_err(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    raise exc


@router.get(
    "/bookable-assets",
    response_model=BookableAssetListResponse,
    status_code=status.HTTP_200_OK,
    summary="List active, bookable, available serialized assets for booking selection",
)
def list_bookable_assets(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    resource_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    _user: User = Depends(require_permission(PERM_BOOKINGS_CREATE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookableAssetListResponse:
    base_cond = (
        Resource.is_active.is_(True),
        ResourceAsset.is_bookable.is_(True),
        ResourceAsset.usage_mode.in_(("onsite_only", "both")),
        ResourceAsset.status == "available",
        ResourceAsset.condition.notin_(("damaged", "unusable")),
    )
    stmt = (
        select(ResourceAsset, Resource.name)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
        .where(*base_cond)
    )
    count_stmt = (
        select(func.count(ResourceAsset.id))
        .select_from(ResourceAsset)
        .join(Resource, Resource.id == ResourceAsset.resource_id)
        .where(*base_cond)
    )
    if resource_id is not None:
        stmt = stmt.where(ResourceAsset.resource_id == resource_id)
        count_stmt = count_stmt.where(ResourceAsset.resource_id == resource_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = db.execute(
        stmt.order_by(Resource.name.asc(), ResourceAsset.asset_tag.asc(), ResourceAsset.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    db.commit()
    return BookableAssetListResponse(
        items=[
            BookableAssetResponse(
                id=asset.id,
                resource_id=asset.resource_id,
                resource_name=resource_name,
                asset_tag=asset.asset_tag,
                usage_mode=asset.usage_mode,
                max_booking_duration_minutes=asset.max_booking_duration_minutes,
                location=asset.location,
            )
            for asset, resource_name in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/availability",
    response_model=AssetAvailabilityResponse,
    status_code=status.HTTP_200_OK,
    summary="Query busy booking and maintenance windows for a bookable asset",
)
def get_asset_availability(
    asset_id: uuid.UUID = Query(...),  # noqa: B008
    start_time: datetime = Query(...),  # noqa: B008
    end_time: datetime = Query(...),  # noqa: B008
    _user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssetAvailabilityResponse:
    if end_time <= start_time:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="end_time must be after start_time.",
        )
    asset = db.execute(
        select(ResourceAsset).where(ResourceAsset.id == asset_id)
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found.")

    bookings = db.execute(
        select(MachineBooking.start_time, MachineBooking.end_time)
        .where(
            MachineBooking.asset_id == asset.id,
            MachineBooking.status.in_(ACTIVE_BOOKING_STATUSES),
            MachineBooking.start_time < end_time,
            MachineBooking.end_time > start_time,
        )
        .order_by(MachineBooking.start_time.asc())
    ).all()
    maints = db.execute(
        select(MaintenanceRecord.scheduled_start, MaintenanceRecord.scheduled_end)
        .where(
            MaintenanceRecord.asset_id == asset.id,
            MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
            MaintenanceRecord.scheduled_start.is_not(None),
            MaintenanceRecord.scheduled_end.is_not(None),
            MaintenanceRecord.scheduled_start < end_time,
            MaintenanceRecord.scheduled_end > start_time,
        )
        .order_by(MaintenanceRecord.scheduled_start.asc())
    ).all()

    busy = [
        BusyWindow(source="booking", start_time=s, end_time=e) for s, e in bookings
    ] + [
        BusyWindow(source="maintenance", start_time=s, end_time=e) for s, e in maints
    ]
    busy.sort(key=lambda w: w.start_time)
    db.commit()
    return AssetAvailabilityResponse(
        asset_id=asset.id,
        is_bookable=asset.is_bookable and asset.status == "available",
        asset_status=asset.status,
        window_start=start_time,
        window_end=end_time,
        busy_windows=busy,
    )


@router.post(
    "",
    response_model=BookingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a pending onsite machine booking",
)
def create_booking(
    payload: CreateBookingPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(require_permission(PERM_BOOKINGS_CREATE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.create_booking(
            db,
            booking_number=f"BK-{uuid.uuid4().hex[:12].upper()}",
            asset_id=payload.asset_id,
            user_id=user.id,
            start_time=payload.start_time,
            end_time=payload.end_time,
            project_id=payload.project_id,
            purpose=payload.purpose,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.get(
    "",
    response_model=BookingListResponse,
    status_code=status.HTTP_200_OK,
    summary="List machine bookings (scoped to owner unless bookings.read_all)",
)
def list_bookings(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    booking_status: str | None = Query(default=None, alias="status", max_length=25),
    asset_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingListResponse:
    stmt = select(MachineBooking)
    count_stmt = select(func.count(MachineBooking.id)).select_from(MachineBooking)
    if not _has_perm(db, user.id, PERM_BOOKINGS_READ_ALL):
        stmt = stmt.where(MachineBooking.user_id == user.id)
        count_stmt = count_stmt.where(MachineBooking.user_id == user.id)
    if booking_status is not None and booking_status.strip():
        s = booking_status.strip()
        stmt = stmt.where(MachineBooking.status == s)
        count_stmt = count_stmt.where(MachineBooking.status == s)
    if asset_id is not None:
        stmt = stmt.where(MachineBooking.asset_id == asset_id)
        count_stmt = count_stmt.where(MachineBooking.asset_id == asset_id)

    total = int(db.execute(count_stmt).scalar_one())
    rows = (
        db.execute(
            stmt.order_by(MachineBooking.start_time.desc(), MachineBooking.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return BookingListResponse(
        items=[BookingResponse.model_validate(b) for b in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{booking_id}",
    response_model=BookingDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="View booking detail and extensions",
)
def get_booking(
    booking_id: uuid.UUID,
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingDetailResponse:
    bk = db.execute(
        select(MachineBooking).where(MachineBooking.id == booking_id)
    ).scalar_one_or_none()
    if bk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found.")
    if bk.user_id != user.id and not _has_perm(db, user.id, PERM_BOOKINGS_READ_ALL):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to view this booking.",
        )
    exts = (
        db.execute(
            select(BookingExtension)
            .where(BookingExtension.booking_id == bk.id)
            .order_by(BookingExtension.created_at.desc())
        )
        .scalars()
        .all()
    )
    db.commit()
    return BookingDetailResponse(
        **BookingResponse.model_validate(bk).model_dump(),
        extensions=[BookingExtensionResponse.model_validate(e) for e in exts],
    )


@router.post(
    "/{booking_id}/approve",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve a pending booking after conflict check",
)
def approve_booking(
    booking_id: uuid.UUID,
    payload: ReviewBookingPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.approve_booking(
            db, booking_id=booking_id, reviewer_id=staff.id, comment=payload.comment
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/reject",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a pending booking",
)
def reject_booking(
    booking_id: uuid.UUID,
    payload: ReviewBookingPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.reject_booking(
            db, booking_id=booking_id, reviewer_id=staff.id, comment=payload.comment
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/check-in",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Check in an approved booking",
)
def check_in_booking(
    booking_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.check_in_booking(db, booking_id=booking_id, staff_id=staff.id)
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/check-out",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Check out (complete) a checked-in booking",
)
def check_out_booking(
    booking_id: uuid.UUID,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.check_out_booking(db, booking_id=booking_id, staff_id=staff.id)
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/cancel",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel a pending or approved booking",
)
def cancel_booking(
    booking_id: uuid.UUID,
    payload: CancelBookingPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    bk_ref = db.execute(
        select(MachineBooking.id, MachineBooking.user_id).where(MachineBooking.id == booking_id)
    ).one_or_none()
    if bk_ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found.")
    if bk_ref.user_id != user.id and not _has_perm(db, user.id, PERM_BOOKINGS_MANAGE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to cancel this booking.",
        )
    try:
        bk = BookingService.cancel_booking(
            db, booking_id=booking_id, actor_id=user.id, reason=payload.reason
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/no-show",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
    summary="Mark an approved booking as a no-show",
)
def mark_no_show(
    booking_id: uuid.UUID,
    payload: ReviewBookingPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingResponse:
    try:
        bk = BookingService.mark_no_show(
            db, booking_id=booking_id, staff_id=staff.id, comment=payload.comment
        )
    except (NotFoundError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(bk)
    return BookingResponse.model_validate(bk)


@router.post(
    "/{booking_id}/extensions",
    response_model=BookingExtensionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Request an extension for an active booking",
)
def request_extension(
    booking_id: uuid.UUID,
    payload: RequestExtensionPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingExtensionResponse:
    try:
        ext = BookingService.request_extension(
            db,
            booking_id=booking_id,
            user_id=user.id,
            requested_end_time=payload.requested_end_time,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(ext)
    return BookingExtensionResponse.model_validate(ext)


@router.post(
    "/extensions/{extension_id}/review",
    response_model=BookingExtensionResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve or reject a pending booking extension",
)
def review_extension(
    extension_id: uuid.UUID,
    payload: ReviewExtensionPayload,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    staff: User = Depends(require_permission(PERM_BOOKINGS_MANAGE)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> BookingExtensionResponse:
    try:
        ext = BookingService.review_extension(
            db,
            extension_id=extension_id,
            reviewer_id=staff.id,
            approve=payload.approve,
            comment=payload.comment,
        )
    except (NotFoundError, AuthorizationError, ConflictError, ValidationError) as exc:
        raise _map_err(db, exc) from exc
    db.commit()
    db.refresh(ext)
    return BookingExtensionResponse.model_validate(ext)
