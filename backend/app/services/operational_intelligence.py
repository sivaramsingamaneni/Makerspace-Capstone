"""Read-only, deterministic operational intelligence aggregations (Phase 9.4).

Strictly separate from ``backend/app/rag/``. Uses parameterized SQLAlchemy 2.x
queries only — never executes raw/LLM-generated SQL and never mutates database state.
"""

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.bookings import MachineBooking
from app.models.catalog import Resource, ResourceAsset
from app.models.inventory import InventoryMovement
from app.models.requests import ResourceAllocation, ResourceRequest
from app.schemas.intelligence import (
    ConsumableDepletionItem,
    ConsumableDepletionResponse,
    ConsumableStockItem,
    ConsumableStockResponse,
    DateRangeWindow,
    MostUsedResourceItem,
    MostUsedResourcesResponse,
    RequestSummaryResponse,
    ResourceUtilizationItem,
    ResourceUtilizationResponse,
)
from app.services.errors import ValidationError

MAX_WINDOW_DAYS = 366
_PENDING_REQUEST_STATUSES = ("submitted", "under_review", "partially_approved")
_ACTIVE_FULFILLMENT_STATUSES = (
    "approved",
    "partially_allocated",
    "allocated",
    "partially_returned",
)
_COUNTED_BOOKING_STATUSES = ("approved", "checked_in", "completed")
_ACTIVE_ALLOCATION_STATUSES = ("active", "partially_returned")
_LOSS_MOVEMENT_TYPES = ("loss_write_off", "retirement_disposal")


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def resolve_date_window(
    start_date: datetime | None,
    end_date: datetime | None,
    *,
    default_days: int = 30,
    now: datetime | None = None,
) -> DateRangeWindow:
    """Validate and normalize an explicit half-open ``[start_date, end_date)`` UTC window."""
    ref_now = _normalize_utc(now or datetime.now(UTC))
    end = _normalize_utc(end_date) if end_date is not None else ref_now
    start = _normalize_utc(start_date) if start_date is not None else end - timedelta(
        days=default_days
    )
    if end <= start:
        raise ValidationError("end_date must be later than start_date.")
    span_seconds = (end - start).total_seconds()
    window_days = span_seconds / 86400.0
    if window_days > MAX_WINDOW_DAYS:
        raise ValidationError(f"Date window must not exceed {MAX_WINDOW_DAYS} days.")
    return DateRangeWindow(
        start_date=start,
        end_date=end,
        window_days=round(window_days, 4),
    )


def _quantize_4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantize_2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class OperationalIntelligenceService:
    """Deterministic read-only operational analytics over authoritative PostgreSQL tables."""

    @staticmethod
    def get_most_used_resources(
        db: Session,
        *,
        metric_basis: Literal["bookings", "allocations"] = "bookings",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        limit: int = 10,
        now: datetime | None = None,
    ) -> MostUsedResourcesResponse:
        generated_at = _normalize_utc(now or datetime.now(UTC))
        window = resolve_date_window(start_date, end_date, now=generated_at)

        if metric_basis == "bookings":
            duration_secs = func.extract(
                "epoch", MachineBooking.end_time - MachineBooking.start_time
            )
            in_window = (
                MachineBooking.start_time >= window.start_date,
                MachineBooking.start_time < window.end_date,
            )
            counted_case = case(
                (MachineBooking.status.in_(_COUNTED_BOOKING_STATUSES), 1),
                else_=0,
            )
            checked_case = case(
                (MachineBooking.status.in_(("checked_in", "completed")), 1),
                else_=0,
            )
            noshow_case = case((MachineBooking.status == "no_show", 1), else_=0)
            hours_case = case(
                (MachineBooking.status.in_(_COUNTED_BOOKING_STATUSES), duration_secs / 3600.0),
                else_=0.0,
            )

            rows = db.execute(
                select(
                    Resource.id,
                    Resource.sku,
                    Resource.name,
                    Resource.resource_type,
                    Resource.usage_mode,
                    Resource.unit_of_measure,
                    func.coalesce(func.sum(counted_case), 0).label("total_bookings"),
                    func.coalesce(func.sum(checked_case), 0).label("checked_in_completed"),
                    func.coalesce(func.sum(noshow_case), 0).label("no_shows"),
                    func.coalesce(func.sum(hours_case), 0).label("scheduled_hours"),
                )
                .join(ResourceAsset, ResourceAsset.resource_id == Resource.id)
                .join(MachineBooking, MachineBooking.asset_id == ResourceAsset.id)
                .where(Resource.is_active.is_(True), *in_window)
                .group_by(
                    Resource.id,
                    Resource.sku,
                    Resource.name,
                    Resource.resource_type,
                    Resource.usage_mode,
                    Resource.unit_of_measure,
                )
                .having(func.coalesce(func.sum(counted_case), 0) > 0)
                .order_by(
                    func.coalesce(func.sum(counted_case), 0).desc(),
                    func.coalesce(func.sum(hours_case), 0).desc(),
                    Resource.name.asc(),
                    Resource.id.asc(),
                )
                .limit(limit)
            ).all()

            items = [
                MostUsedResourceItem(
                    rank=idx,
                    resource_id=r[0],
                    sku=r[1],
                    name=r[2],
                    resource_type=r[3],
                    usage_mode=r[4],
                    unit_of_measure=r[5],
                    total_booking_count=int(r[6]),
                    checked_in_or_completed_count=int(r[7]),
                    no_show_count=int(r[8]),
                    scheduled_hours=_quantize_2(Decimal(str(r[9]))),
                )
                for idx, r in enumerate(rows, start=1)
            ]
            return MostUsedResourcesResponse(
                generated_at=generated_at,
                metric_basis="bookings",
                metric_definition=(
                    "Active resources ranked by count of onsite MachineBooking records starting "
                    "in [start_date, end_date) with status in ('approved', 'checked_in', "
                    "'completed'). No-shows are reported separately and excluded from the count. "
                    "Scheduled hours reflect booked slot duration only, NOT physical machine "
                    "runtime/power-on hours (not recorded in the current schema). "
                    "Ties break by scheduled_hours DESC, name ASC, id ASC."
                ),
                date_range=window,
                insufficient_data=len(items) == 0,
                items=items,
            )

        # metric_basis == "allocations"
        rows = db.execute(
            select(
                Resource.id,
                Resource.sku,
                Resource.name,
                Resource.resource_type,
                Resource.usage_mode,
                Resource.unit_of_measure,
                func.count(ResourceAllocation.id).label("alloc_count"),
                func.coalesce(func.sum(ResourceAllocation.allocated_qty), 0).label("total_qty"),
            )
            .join(ResourceAllocation, ResourceAllocation.resource_id == Resource.id)
            .where(
                Resource.is_active.is_(True),
                ResourceAllocation.allocated_at >= window.start_date,
                ResourceAllocation.allocated_at < window.end_date,
            )
            .group_by(
                Resource.id,
                Resource.sku,
                Resource.name,
                Resource.resource_type,
                Resource.usage_mode,
                Resource.unit_of_measure,
            )
            .order_by(
                func.coalesce(func.sum(ResourceAllocation.allocated_qty), 0).desc(),
                func.count(ResourceAllocation.id).desc(),
                Resource.name.asc(),
                Resource.id.asc(),
            )
            .limit(limit)
        ).all()

        items = [
            MostUsedResourceItem(
                rank=idx,
                resource_id=r[0],
                sku=r[1],
                name=r[2],
                resource_type=r[3],
                usage_mode=r[4],
                unit_of_measure=r[5],
                allocation_count=int(r[6]),
                total_allocated_qty=Decimal(r[7]),
            )
            for idx, r in enumerate(rows, start=1)
        ]
        return MostUsedResourcesResponse(
            generated_at=generated_at,
            metric_basis="allocations",
            metric_definition=(
                "Active resources ranked by sum(allocated_qty) across ResourceAllocation rows "
                "with allocated_at in [start_date, end_date). Reflects take-away issue volume, "
                "not onsite booking frequency or actual hours of use. "
                "Ties break by allocation_count DESC, name ASC, id ASC."
            ),
            date_range=window,
            insufficient_data=len(items) == 0,
            items=items,
        )

    @staticmethod
    def get_consumable_stock(
        db: Session,
        *,
        low_stock_only: bool = False,
        limit: int = 20,
        offset: int = 0,
        now: datetime | None = None,
    ) -> ConsumableStockResponse:
        generated_at = _normalize_utc(now or datetime.now(UTC))
        avail_expr = Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty
        base_cond = (
            Resource.is_active.is_(True),
            Resource.resource_type == "consumable",
        )
        low_cond = (*base_cond, avail_expr <= Resource.low_stock_threshold)

        low_stock_total = int(
            db.execute(select(func.count(Resource.id)).where(*low_cond)).scalar_one()
        )
        filter_cond = low_cond if low_stock_only else base_cond
        total = int(db.execute(select(func.count(Resource.id)).where(*filter_cond)).scalar_one())

        rows = (
            db.execute(
                select(Resource)
                .where(*filter_cond)
                .order_by(avail_expr.asc(), Resource.name.asc(), Resource.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )

        items = []
        for r in rows:
            avail = r.on_hand_qty - r.reserved_qty - r.unavailable_qty
            items.append(
                ConsumableStockItem(
                    resource_id=r.id,
                    sku=r.sku,
                    name=r.name,
                    unit_of_measure=r.unit_of_measure,
                    on_hand_qty=r.on_hand_qty,
                    reserved_qty=r.reserved_qty,
                    allocated_qty=r.allocated_qty,
                    unavailable_qty=r.unavailable_qty,
                    available_qty=avail,
                    low_stock_threshold=r.low_stock_threshold,
                    is_low_stock=avail <= r.low_stock_threshold,
                )
            )

        return ConsumableStockResponse(
            generated_at=generated_at,
            metric_definition=(
                "Point-in-time stock levels for active consumable resources. "
                "available_qty = on_hand_qty - reserved_qty - unavailable_qty. "
                "is_low_stock is true when available_qty <= low_stock_threshold. "
                "Does not represent depletion rate (use /consumables/depletion)."
            ),
            low_stock_only=low_stock_only,
            total=total,
            low_stock_total=low_stock_total,
            limit=limit,
            offset=offset,
            items=items,
        )

    @staticmethod
    def get_consumable_depletion(
        db: Session,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        limit: int = 10,
        now: datetime | None = None,
    ) -> ConsumableDepletionResponse:
        generated_at = _normalize_utc(now or datetime.now(UTC))
        window = resolve_date_window(start_date, end_date, now=generated_at)

        issued_expr = case(
            (InventoryMovement.movement_type == "consumable_issue", InventoryMovement.quantity),
            else_=Decimal("0"),
        )
        received_expr = case(
            (InventoryMovement.movement_type == "stock_receipt", InventoryMovement.quantity),
            else_=Decimal("0"),
        )
        loss_expr = case(
            (InventoryMovement.movement_type.in_(_LOSS_MOVEMENT_TYPES), InventoryMovement.quantity),
            else_=Decimal("0"),
        )

        rows = db.execute(
            select(
                Resource.id,
                Resource.sku,
                Resource.name,
                Resource.unit_of_measure,
                (Resource.on_hand_qty - Resource.reserved_qty - Resource.unavailable_qty).label(
                    "available_qty"
                ),
                func.coalesce(func.sum(issued_expr), 0).label("issued_qty"),
                func.coalesce(func.sum(received_expr), 0).label("received_qty"),
                func.coalesce(func.sum(loss_expr), 0).label("loss_qty"),
                func.count(InventoryMovement.id).label("move_count"),
            )
            .join(InventoryMovement, InventoryMovement.resource_id == Resource.id)
            .where(
                Resource.is_active.is_(True),
                Resource.resource_type == "consumable",
                InventoryMovement.created_at >= window.start_date,
                InventoryMovement.created_at < window.end_date,
            )
            .group_by(
                Resource.id,
                Resource.sku,
                Resource.name,
                Resource.unit_of_measure,
                Resource.on_hand_qty,
                Resource.reserved_qty,
                Resource.unavailable_qty,
            )
            .order_by(
                func.coalesce(func.sum(issued_expr), 0).desc(),
                Resource.name.asc(),
                Resource.id.asc(),
            )
            .limit(limit)
        ).all()

        window_days_dec = Decimal(str(window.window_days))
        items: list[ConsumableDepletionItem] = []
        any_issued = False
        for r in rows:
            avail = Decimal(r[4])
            issued = Decimal(r[5])
            received = Decimal(r[6])
            loss = Decimal(r[7])
            move_count = int(r[8])
            if issued > 0 and window_days_dec > 0:
                any_issued = True
                rate = _quantize_4(issued / window_days_dec)
                days_rem = _quantize_2(avail / (issued / window_days_dec)) if avail >= 0 else None
                insufficient = False
            else:
                rate = None
                days_rem = None
                insufficient = True

            items.append(
                ConsumableDepletionItem(
                    resource_id=r[0],
                    sku=r[1],
                    name=r[2],
                    unit_of_measure=r[3],
                    available_qty=avail,
                    issued_qty=issued,
                    received_qty=received,
                    loss_or_disposal_qty=loss,
                    movement_count=move_count,
                    daily_depletion_rate=rate,
                    estimated_days_remaining=days_rem,
                    insufficient_history=insufficient,
                )
            )

        return ConsumableDepletionResponse(
            generated_at=generated_at,
            metric_definition=(
                "Consumable depletion computed strictly from append-only InventoryMovement rows "
                "in [start_date, end_date). daily_depletion_rate = issued_qty / window_days "
                "using only movement_type='consumable_issue'. stock_receipt and loss/disposal "
                "totals are reported separately. When issued_qty is 0, daily_depletion_rate and "
                "estimated_days_remaining are null with insufficient_history=true."
            ),
            date_range=window,
            insufficient_data=not any_issued,
            items=items,
        )

    @staticmethod
    def get_resource_utilization(
        db: Session,
        *,
        resource_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
        now: datetime | None = None,
    ) -> ResourceUtilizationResponse:
        generated_at = _normalize_utc(now or datetime.now(UTC))
        conditions = [Resource.is_active.is_(True)]
        if resource_type is not None:
            conditions.append(Resource.resource_type == resource_type)

        total = int(db.execute(select(func.count(Resource.id)).where(*conditions)).scalar_one())
        resources = (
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
        res_ids = [r.id for r in resources]

        active_alloc_map: dict = {}
        asset_status_map: dict = {}
        if res_ids:
            alloc_rows = db.execute(
                select(ResourceAllocation.resource_id, func.count(ResourceAllocation.id))
                .where(
                    ResourceAllocation.resource_id.in_(res_ids),
                    ResourceAllocation.status.in_(_ACTIVE_ALLOCATION_STATUSES),
                )
                .group_by(ResourceAllocation.resource_id)
            ).all()
            active_alloc_map = {r[0]: int(r[1]) for r in alloc_rows}

            asset_rows = db.execute(
                select(
                    ResourceAsset.resource_id,
                    ResourceAsset.status,
                    func.count(ResourceAsset.id),
                )
                .where(ResourceAsset.resource_id.in_(res_ids))
                .group_by(ResourceAsset.resource_id, ResourceAsset.status)
            ).all()
            for res_id, st, cnt in asset_rows:
                asset_status_map.setdefault(res_id, {})[str(st)] = int(cnt)

        items: list[ResourceUtilizationItem] = []
        for r in resources:
            avail = r.on_hand_qty - r.reserved_qty - r.unavailable_qty
            util_ratio = (
                _quantize_4((r.allocated_qty + r.reserved_qty) / r.on_hand_qty)
                if r.on_hand_qty > 0
                else None
            )
            items.append(
                ResourceUtilizationItem(
                    resource_id=r.id,
                    sku=r.sku,
                    name=r.name,
                    resource_type=r.resource_type,
                    usage_mode=r.usage_mode,
                    unit_of_measure=r.unit_of_measure,
                    on_hand_qty=r.on_hand_qty,
                    reserved_qty=r.reserved_qty,
                    allocated_qty=r.allocated_qty,
                    unavailable_qty=r.unavailable_qty,
                    available_qty=avail,
                    active_allocation_count=active_alloc_map.get(r.id, 0),
                    utilization_ratio=util_ratio,
                    asset_status_counts=asset_status_map.get(r.id, {}),
                )
            )

        return ResourceUtilizationResponse(
            generated_at=generated_at,
            metric_definition=(
                "Point-in-time resource commitment summary across active resources. "
                "utilization_ratio = (allocated_qty + reserved_qty) / on_hand_qty when "
                "on_hand_qty > 0 (null otherwise). Reflects current inventory commitment, "
                "not historical time-based occupancy. asset_status_counts aggregates serialized "
                "ResourceAsset rows and is empty for non-serialized consumables."
            ),
            resource_type_filter=resource_type,
            total=total,
            limit=limit,
            offset=offset,
            items=items,
        )

    @staticmethod
    def get_requests_summary(
        db: Session,
        *,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        now: datetime | None = None,
    ) -> RequestSummaryResponse:
        generated_at = _normalize_utc(now or datetime.now(UTC))
        window: DateRangeWindow | None = None
        conditions = []
        if start_date is not None or end_date is not None:
            window = resolve_date_window(start_date, end_date, now=generated_at)
            conditions.append(ResourceRequest.created_at >= window.start_date)
            conditions.append(ResourceRequest.created_at < window.end_date)

        rows = db.execute(
            select(ResourceRequest.status, func.count(ResourceRequest.id))
            .where(*conditions)
            .group_by(ResourceRequest.status)
        ).all()
        by_status = {str(st): int(cnt) for st, cnt in rows}
        total = sum(by_status.values())
        pending = sum(by_status.get(st, 0) for st in _PENDING_REQUEST_STATUSES)
        active_fulfill = sum(by_status.get(st, 0) for st in _ACTIVE_FULFILLMENT_STATUSES)

        oldest_pending = db.execute(
            select(func.min(ResourceRequest.submitted_at)).where(
                *conditions,
                ResourceRequest.status.in_(_PENDING_REQUEST_STATUSES),
                ResourceRequest.submitted_at.is_not(None),
            )
        ).scalar_one_or_none()

        return RequestSummaryResponse(
            generated_at=generated_at,
            metric_definition=(
                "Counts of ResourceRequest records grouped by lifecycle status. "
                "pending_approval_count sums ('submitted', 'under_review', 'partially_approved'). "
                "active_fulfillment_count sums ('approved', 'partially_allocated', 'allocated', "
                "'partially_returned'). Filtered by created_at in [start_date, end_date) when "
                "a window is provided."
            ),
            date_range=window,
            total_requests=total,
            pending_approval_count=pending,
            active_fulfillment_count=active_fulfill,
            oldest_pending_submitted_at=oldest_pending,
            by_status=by_status,
        )
