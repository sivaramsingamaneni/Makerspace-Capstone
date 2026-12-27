"""Read-only dashboard aggregation and low-stock reporting endpoints (Phase 7.4.6)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.database import get_db
from app.core.permissions import PERM_REPORTS_READ
from app.models.bookings import MachineBooking
from app.models.catalog import Resource
from app.models.identity import User
from app.models.maintenance import DamageReport, MaintenanceRecord
from app.models.projects import Project
from app.models.requests import ResourceAllocation, ResourceRequest
from app.schemas.reporting import (
    DashboardSummaryResponse,
    InventorySummary,
    LowStockItem,
    LowStockListResponse,
)

router = APIRouter(prefix="/reports", tags=["reports"])


def _group_counts(db: Session, col) -> dict[str, int]:
    rows = db.execute(select(col, func.count()).group_by(col)).all()
    return {str(status_val): int(cnt) for status_val, cnt in rows}


@router.get(
    "/dashboard",
    response_model=DashboardSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Aggregated dashboard metrics from PostgreSQL source-of-truth tables (no PII)",
)
def get_dashboard_summary(
    upcoming_hours: int = Query(default=48, ge=1, le=720),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> DashboardSummaryResponse:
    now = datetime.now(UTC)
    horizon = now + timedelta(hours=upcoming_hours)

    inv_row = db.execute(
        select(
            func.count(Resource.id),
            func.coalesce(func.sum(Resource.on_hand_qty), 0),
            func.coalesce(func.sum(Resource.reserved_qty), 0),
            func.coalesce(func.sum(Resource.allocated_qty), 0),
            func.coalesce(func.sum(Resource.unavailable_qty), 0),
            func.coalesce(
                func.sum(
                    Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
                ),
                0,
            ),
        ).where(Resource.is_active.is_(True))
    ).one()

    low_stock_count = int(
        db.execute(
            select(func.count(Resource.id)).where(
                Resource.is_active.is_(True),
                Resource.low_stock_threshold.is_not(None),
                (Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty)
                <= Resource.low_stock_threshold,
            )
        ).scalar_one()
    )

    out_of_stock_count = int(
        db.execute(
            select(func.count(Resource.id)).where(
                Resource.is_active.is_(True),
                (Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty) <= 0,
            )
        ).scalar_one()
    )

    pending_requests = int(
        db.execute(
            select(func.count(ResourceRequest.id)).where(
                ResourceRequest.status.in_(("submitted", "under_review", "partially_approved"))
            )
        ).scalar_one()
    )

    active_allocations = int(
        db.execute(
            select(func.count(ResourceAllocation.id)).where(
                ResourceAllocation.status.in_(("active", "partially_returned"))
            )
        ).scalar_one()
    )

    upcoming_bookings = int(
        db.execute(
            select(func.count(MachineBooking.id)).where(
                MachineBooking.status == "approved",
                MachineBooking.start_time >= now,
                MachineBooking.start_time <= horizon,
            )
        ).scalar_one()
    )

    maint_by_status = _group_counts(db, MaintenanceRecord.status)
    damage_by_status = _group_counts(db, DamageReport.status)
    projects_by_status = _group_counts(db, Project.status)
    db.commit()

    return DashboardSummaryResponse(
        generated_at=now,
        inventory=InventorySummary(
            active_resource_count=int(inv_row[0]),
            total_on_hand_qty=Decimal(inv_row[1]),
            total_reserved_qty=Decimal(inv_row[2]),
            total_allocated_qty=Decimal(inv_row[3]),
            total_unavailable_qty=Decimal(inv_row[4]),
            total_available_qty=Decimal(inv_row[5]),
            low_stock_count=low_stock_count,
            out_of_stock_count=out_of_stock_count,
        ),
        pending_requests_count=pending_requests,
        active_allocations_count=active_allocations,
        upcoming_bookings_count=upcoming_bookings,
        upcoming_bookings_window_hours=upcoming_hours,
        maintenance_by_status=maint_by_status,
        damage_by_status=damage_by_status,
        projects_by_status=projects_by_status,
    )


@router.get(
    "/low-stock",
    response_model=LowStockListResponse,
    status_code=status.HTTP_200_OK,
    summary="Paginated list of active resources at or below their low-stock threshold",
)
def get_low_stock_report(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> LowStockListResponse:
    avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
    cond = (
        Resource.is_active.is_(True),
        Resource.low_stock_threshold.is_not(None),
        avail_expr <= Resource.low_stock_threshold,
    )
    total = int(db.execute(select(func.count(Resource.id)).where(*cond)).scalar_one())
    rows = (
        db.execute(
            select(Resource)
            .where(*cond)
            .order_by(avail_expr.asc(), Resource.name.asc(), Resource.id.asc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    db.commit()
    return LowStockListResponse(
        items=[
            LowStockItem(
                id=r.id,
                name=r.name,
                sku=r.sku,
                resource_type=r.resource_type,
                unit_of_measure=r.unit_of_measure,
                on_hand_qty=r.on_hand_qty,
                reserved_qty=r.reserved_qty,
                unavailable_qty=r.unavailable_qty,
                available_qty=r.on_hand_qty - r.reserved_qty - r.unavailable_qty,
                low_stock_threshold=r.low_stock_threshold,  # type: ignore[arg-type]
            )
            for r in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
