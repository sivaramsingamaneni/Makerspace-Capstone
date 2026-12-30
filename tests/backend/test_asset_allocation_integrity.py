"""Offline regressions for asset metadata restoration and serialized checkout."""

from datetime import date
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from app.api.allocations import _map_err as map_allocation_error
from app.models.catalog import Resource, ResourceAsset
from app.models.inventory import InventoryMovement
from app.models.requests import ResourceAllocation, ResourceRequest, ResourceRequestItem
from app.services import allocations, assets
from app.services.allocations import AllocationService, _lock_and_claim_asset
from app.services.assets import AssetService
from app.services.errors import ERR_LIFECYCLE_CONFLICT, ConflictError, ValidationError
from sqlalchemy import inspect
from sqlalchemy.orm import Session

UNSAFE = ("damaged", "unusable")
OPERATIONAL = ("new", "good", "fair")


def _row_state(row):
    return {
        column.key: getattr(row, column.key)
        for column in inspect(type(row)).column_attrs
    }


def _result(row):
    result = Mock()
    result.scalar_one_or_none.return_value = row
    result.scalar_one.return_value = row
    result.scalars.return_value.all.return_value = [row]
    return result


@pytest.fixture
def asset():
    return ResourceAsset(
        id=uuid4(),
        resource_id=uuid4(),
        resource_type="reusable_tool",
        usage_mode="both",
        asset_tag="TOOL-01",
        serial_number="SN-01",
        status="maintenance",
        condition="damaged",
        is_bookable=False,
        location="Bench 1",
        purchased_at=date(2025, 1, 1),
        notes="Prior notes",
    )


@pytest.fixture
def metadata(asset, monkeypatch):
    session = Mock(spec=Session)
    audit = Mock()
    monkeypatch.setattr(assets, "require_active_user", Mock())
    monkeypatch.setattr(assets, "record_audit_log", audit)
    actor_id = uuid4()

    def patch(**fields):
        session.execute.side_effect = [_result(asset), _result(None)]
        return AssetService.update_asset_metadata(
            session, asset_id=asset.id, actor_id=actor_id, **fields
        )

    return patch, session, audit


def _assert_metadata_rejected(asset, metadata, *, detail, **fields):
    patch, session, audit = metadata
    before = _row_state(asset)
    with pytest.raises(ConflictError, match=detail) as error:
        patch(asset_tag="CHANGED", **fields)
    assert error.value.code == ERR_LIFECYCLE_CONFLICT
    assert _row_state(asset) == before
    session.add.assert_not_called()
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    session.rollback.assert_not_called()
    audit.assert_not_called()


@pytest.mark.parametrize("unsafe", UNSAFE)
@pytest.mark.parametrize("target", OPERATIONAL)
def test_metadata_rejects_combined_restoration(asset, metadata, unsafe, target):
    asset.condition = unsafe
    _assert_metadata_rejected(
        asset,
        metadata,
        detail="restoration workflow",
        condition=target,
        is_bookable=True,
    )


@pytest.mark.parametrize("unsafe", UNSAFE)
@pytest.mark.parametrize("usage_mode", ("take_away", "onsite_only"))
def test_metadata_rejects_condition_only_restoration(
    asset, metadata, unsafe, usage_mode
):
    asset.condition = unsafe
    asset.usage_mode = usage_mode
    _assert_metadata_rejected(
        asset, metadata, detail="restoration workflow", condition="good"
    )


@pytest.mark.parametrize("unsafe", UNSAFE)
@pytest.mark.parametrize("condition_first", (True, False))
def test_metadata_rejects_both_sequential_orders(
    asset, metadata, unsafe, condition_first
):
    asset.condition = unsafe
    attempts = (
        ("restoration workflow", {"condition": "good"}),
        ("cannot be marked bookable", {"is_bookable": True}),
    )
    if not condition_first:
        attempts = attempts[::-1]
    for detail, fields in attempts:
        _assert_metadata_rejected(asset, metadata, detail=detail, **fields)


@pytest.mark.parametrize("status", ("lost", "retired"))
def test_metadata_keeps_terminal_asset_immutable(asset, metadata, status):
    asset.status = status
    _assert_metadata_rejected(
        asset, metadata, detail="terminal status", condition="good"
    )


@pytest.mark.parametrize(
    "fields",
    (
        {},
        {"condition": None},
        {"is_bookable": None},
        {
            "condition": None,
            "is_bookable": None,
        },
    ),
)
def test_metadata_omission_and_null_preserve_condition_and_bookability(
    asset, metadata, fields
):
    patch, session, audit = metadata
    assert patch(location="Bench 2", **fields) is asset
    assert (asset.condition, asset.is_bookable, asset.location) == (
        "damaged",
        False,
        "Bench 2",
    )
    assert (asset.serial_number, asset.purchased_at, asset.notes) == (
        "SN-01",
        date(2025, 1, 1),
        "Prior notes",
    )
    assert audit.call_args.kwargs["after_data"] == {"location": "Bench 2"}
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    ("initial", "target", "bookable"),
    (("new", "fair", True), ("damaged", "unusable", False), ("good", "damaged", False)),
)
def test_metadata_preserves_permitted_condition_edits(
    asset, metadata, initial, target, bookable
):
    patch, session, audit = metadata
    asset.condition = initial
    assert patch(condition=target, is_bookable=bookable) is asset
    assert (asset.status, asset.condition, asset.is_bookable) == (
        "maintenance",
        target,
        bookable,
    )
    assert audit.call_args.kwargs["action"] == "asset.updated"
    assert audit.call_args.kwargs["after_data"]["condition"] == target
    session.commit.assert_not_called()


@pytest.mark.parametrize(
    ("usage_mode", "fields", "detail"),
    (
        ("take_away", {"is_bookable": True}, "usage_mode"),
        ("both", {"max_booking_duration_minutes": 90}, "must be null"),
    ),
)
def test_metadata_keeps_usage_mode_and_duration_validation(
    asset, metadata, usage_mode, fields, detail
):
    patch, session, audit = metadata
    asset.condition = "good"
    asset.usage_mode = usage_mode
    before = _row_state(asset)
    with pytest.raises(ValidationError, match=detail):
        patch(**fields)
    assert _row_state(asset) == before
    session.flush.assert_not_called()
    audit.assert_not_called()


def test_metadata_explicit_null_clears_nullable_fields(asset, metadata):
    patch, session, audit = metadata
    asset.condition = "good"
    asset.is_bookable = True
    asset.max_booking_duration_minutes = 90
    patch(
        serial_number=None,
        max_booking_duration_minutes=None,
        location=None,
        purchased_at=None,
        notes=None,
    )
    assert asset.serial_number is None
    assert asset.max_booking_duration_minutes is None
    assert asset.location is None
    assert asset.purchased_at is None
    assert asset.notes is None
    assert asset.is_bookable is True
    assert audit.call_args.kwargs["after_data"]["notes_updated"] is True
    session.commit.assert_not_called()


@pytest.fixture
def allocation_context(asset, monkeypatch):
    resource = Resource(
        id=asset.resource_id,
        resource_type=asset.resource_type,
        usage_mode="take_away",
        is_active=True,
        on_hand_qty=Decimal(3),
        reserved_qty=Decimal(1),
        allocated_qty=Decimal(0),
        unavailable_qty=Decimal(0),
        inventory_revision=7,
    )
    asset.usage_mode = resource.usage_mode
    request = ResourceRequest(id=uuid4(), requester_id=uuid4())
    item = ResourceRequestItem(
        id=uuid4(),
        request_id=request.id,
        resource_id=resource.id,
        resource_type=resource.resource_type,
        usage_mode=resource.usage_mode,
        approved_qty=Decimal(1),
        allocated_qty=Decimal(0),
        released_qty=Decimal(0),
        status="approved",
    )
    audit = Mock()
    notify = Mock()
    monkeypatch.setattr(allocations, "require_active_user", Mock())
    monkeypatch.setattr(allocations, "record_audit_log", audit)
    monkeypatch.setattr(allocations, "emit_notification", notify)
    return resource, request, item, audit, notify


def _allocate(
    session, asset, context, caller, *, active_allocation=None, qty=Decimal(1)
):
    resource, request, item, _, _ = context
    actor_id = uuid4()
    rows = [resource, asset, active_allocation]
    if caller == "request":
        rows = [item, request, *rows]
    session.execute.side_effect = [_result(row) for row in rows]

    def assign_allocation_id():
        row = session.add.call_args.args[0]
        assert isinstance(row, ResourceAllocation)
        row.id = uuid4()

    session.flush.side_effect = assign_allocation_id
    if caller == "direct":
        return AllocationService.create_direct_allocation(
            session,
            resource_id=resource.id,
            allocated_by=actor_id,
            allocated_to=request.requester_id,
            allocated_qty=qty,
            notes="Lab checkout",
            asset_id=asset.id,
        )
    return AllocationService.checkout_request_item(
        session,
        request_item_id=item.id,
        allocated_by=actor_id,
        allocated_qty=qty,
        asset_id=asset.id,
    )


def _assert_no_claim(asset, context, session, before):
    resource, _, item, audit, notify = context
    assert [_row_state(row) for row in (asset, resource, item)] == before
    session.add.assert_not_called()
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    session.rollback.assert_not_called()
    audit.assert_not_called()
    notify.assert_not_called()


@pytest.mark.parametrize("unsafe", UNSAFE)
@pytest.mark.parametrize(
    ("caller", "status"),
    (("direct", "available"), ("request", "available"), ("request", "reserved")),
)
def test_allocation_rejects_unsafe_condition_in_both_callers(
    asset, allocation_context, unsafe, caller, status
):
    asset.condition = unsafe
    asset.status = status
    resource, _, item, _, _ = allocation_context
    session = Mock(spec=Session)
    before = [_row_state(row) for row in (asset, resource, item)]
    with pytest.raises(
        ConflictError, match=f"condition '{unsafe}'.*not eligible for allocation"
    ) as error:
        _allocate(session, asset, allocation_context, caller)
    _assert_no_claim(asset, allocation_context, session, before)
    response_error = map_allocation_error(session, error.value)
    assert response_error.status_code == 409
    assert response_error.detail == str(error.value)
    session.rollback.assert_called_once()


@pytest.mark.parametrize(
    ("caller", "status"), (("direct", "available"), ("request", "reserved"))
)
@pytest.mark.parametrize("condition", OPERATIONAL)
def test_allocation_claims_operational_nonbookable_asset(
    asset, allocation_context, caller, status, condition
):
    asset.status = status
    asset.condition = condition
    assert asset.is_bookable is False
    session = Mock(spec=Session)
    resource, _, item, audit, notify = allocation_context
    allocation = _allocate(session, asset, allocation_context, caller)
    assert allocation.asset_id == asset.id
    assert (allocation.status, asset.status) == ("active", "allocated")
    assert (
        resource.on_hand_qty,
        resource.allocated_qty,
        resource.inventory_revision,
    ) == (2, 1, 8)
    assert resource.reserved_qty == (1 if caller == "direct" else 0)
    assert item.allocated_qty == (0 if caller == "direct" else 1)
    [movement] = [
        call.args[0]
        for call in session.add.call_args_list
        if isinstance(call.args[0], InventoryMovement)
    ]
    assert (movement.movement_type, movement.asset_id) == (
        "checkout_allocation",
        asset.id,
    )
    audit.assert_called_once()
    notify.assert_called_once()
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


@pytest.mark.parametrize(
    ("restriction", "exception", "detail"),
    (
        ("active", ConflictError, "already has an active allocation"),
        ("ownership", ValidationError, "does not belong"),
        ("status", ConflictError, "status 'reserved'"),
        ("quantity", ValidationError, "allocated_qty == 1"),
    ),
)
def test_allocation_preserves_existing_restrictions(
    asset, allocation_context, restriction, exception, detail
):
    asset.status = "available"
    asset.condition = "good"
    if restriction == "ownership":
        asset.resource_id = uuid4()
    if restriction == "status":
        asset.status = "reserved"
    session = Mock(spec=Session)
    resource, _, item, _, _ = allocation_context
    before = [_row_state(row) for row in (asset, resource, item)]
    active = uuid4() if restriction == "active" else None
    qty = Decimal(2) if restriction == "quantity" else Decimal(1)
    with pytest.raises(exception, match=detail):
        _allocate(
            session,
            asset,
            allocation_context,
            "direct",
            active_allocation=active,
            qty=qty,
        )
    _assert_no_claim(asset, allocation_context, session, before)


def test_shared_claim_checks_condition_before_status_change(asset):
    asset.status = "available"
    session = Mock(spec=Session)
    session.execute.side_effect = [_result(asset), _result(None)]
    before = _row_state(asset)
    with pytest.raises(ConflictError, match="condition 'damaged'"):
        _lock_and_claim_asset(
            session,
            asset_id=asset.id,
            resource_id=asset.resource_id,
            resource_type=asset.resource_type,
            allocated_qty=Decimal(1),
            allowed_statuses=("available",),
        )
    assert _row_state(asset) == before
    session.add.assert_not_called()
    session.flush.assert_not_called()
