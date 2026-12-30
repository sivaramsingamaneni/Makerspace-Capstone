"""Offline PostgreSQL SQL and service-path checks for serialized mutation locks."""

from decimal import Decimal
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest
from app.models.catalog import Resource, ResourceAsset
from app.models.requests import ResourceAllocation, ResourceRequest, ResourceRequestItem
from app.services import allocations, assets, resources, returns
from app.services.allocations import AllocationService
from app.services.assets import AssetService
from app.services.inventory import lock_resources
from app.services.resources import ResourceService
from app.services.returns import ReturnService
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

RESOURCE = UUID(int=1)
ASSET = UUID(int=2)
ALLOCATION = UUID(int=3)
REQUEST = UUID(int=4)
ITEM = UUID(int=5)
ACTOR = UUID(int=6)
RECIPIENT = UUID(int=7)


def _sql(stmt):
    return str(stmt.compile(dialect=postgresql.dialect()))


@pytest.mark.parametrize(
    ("options", "mode"),
    (
        ({}, "FOR UPDATE"),
        ({"key_share": True}, "FOR NO KEY UPDATE"),
        ({"read": True}, "FOR SHARE"),
        ({"read": True, "key_share": True}, "FOR KEY SHARE"),
    ),
)
def test_postgresql_lock_option_mapping(options, mode):
    assert _sql(select(Resource).with_for_update(**options)).endswith(mode)


def _result(row):
    result = Mock()
    result.scalar_one.return_value = row
    result.scalar_one_or_none.return_value = row
    result.scalars.return_value.all.return_value = [row]
    return result


@pytest.mark.parametrize(
    ("no_key_update", "mode"), ((False, "FOR UPDATE"), (True, "FOR NO KEY UPDATE"))
)
def test_resource_lock_preserves_order_and_refresh(no_key_update, mode):
    db = Mock(spec=Session)
    a, b = Resource(id=RESOURCE), Resource(id=UUID(int=9))
    db.execute.return_value.scalars.return_value.all.return_value = [a, b]
    assert lock_resources(
        db, [b.id, a.id, b.id], refresh=True, no_key_update=no_key_update
    ) == {a.id: a, b.id: b}
    stmt = db.execute.call_args.args[0]
    dialect = postgresql.dialect()
    assert str(stmt.compile(dialect=dialect)).endswith(
        f"ORDER BY resources.id ASC {mode}"
    )
    assert list(stmt.compile(dialect=dialect).params.values()) == [[a.id, b.id]]
    assert stmt.get_execution_options()["populate_existing"] is True


def test_reactivation_keeps_category_advisory_lock_before_strong_resource_lock(
    monkeypatch,
):
    db = MagicMock(spec=Session)
    db.get_bind.return_value.dialect = postgresql.dialect()
    resource = Resource(id=RESOURCE, is_active=True)
    db.execute.return_value = _result(resource)
    monkeypatch.setattr(resources, "require_active_user", Mock())

    assert (
        ResourceService.reactivate_resource(
            db, resource_id=RESOURCE, actor_id=ACTOR, reason="Reactivate"
        )
        is resource
    )
    [category, parent] = [call.args[0] for call in db.execute.call_args_list]
    assert (
        _sql(category)
        == "SELECT pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))"
    )
    assert _sql(parent).endswith("FOR UPDATE")
    assert parent.get_execution_options()["populate_existing"] is True


class AssetLockReached(Exception):
    """Stop after observing the actual asset lock, before any business writes."""


@pytest.mark.parametrize("operation", ("direct", "checkout", "retire", "return"))
def test_serialized_service_locks_nonkey_parent_before_exclusive_asset(
    operation, monkeypatch
):
    parent = Resource(
        id=RESOURCE,
        resource_type="reusable_tool",
        usage_mode="both",
        is_active=True,
        on_hand_qty=Decimal(1),
        reserved_qty=Decimal(0),
        unavailable_qty=Decimal(0),
    )
    allocation = ResourceAllocation(
        id=ALLOCATION,
        resource_id=RESOURCE,
        resource_type="reusable_tool",
        asset_id=ASSET,
        allocated_qty=Decimal(1),
        returned_qty=Decimal(0),
        lost_qty=Decimal(0),
    )
    request = ResourceRequest(id=REQUEST, requester_id=RECIPIENT)
    item = ResourceRequestItem(
        id=ITEM,
        request_id=REQUEST,
        resource_id=RESOURCE,
        status="approved",
        usage_mode="both",
        approved_qty=Decimal(1),
        allocated_qty=Decimal(0),
        released_qty=Decimal(0),
    )
    for module in (allocations, assets, returns):
        monkeypatch.setattr(module, "require_active_user", Mock())

    locks = []

    def execute(stmt):
        sql = _sql(stmt)
        model = stmt.column_descriptions[0]["entity"]
        lock = sql.rpartition(" FOR ")[2] if " FOR " in sql else None
        if lock is not None:
            locks.append((model, f"FOR {lock}", stmt.get_execution_options()))
        if model is ResourceAsset:
            if lock is not None:
                raise AssetLockReached
            return _result(RESOURCE)
        if model is ResourceAllocation:
            return _result(allocation)
        if model is ResourceRequestItem:
            return _result(item)
        if model is ResourceRequest:
            return _result(request)
        if model is Resource:
            return _result(parent)
        assert "sum(resource_returns.returned_qty)" in sql
        return _result(Decimal(0))

    db = Mock(spec=Session)
    db.execute.side_effect = execute
    with pytest.raises(AssetLockReached):
        if operation == "direct":
            AllocationService.create_direct_allocation(
                db,
                resource_id=RESOURCE,
                allocated_by=ACTOR,
                allocated_to=RECIPIENT,
                allocated_qty=Decimal(1),
                notes="Checkout",
                asset_id=ASSET,
            )
        elif operation == "checkout":
            AllocationService.checkout_request_item(
                db,
                request_item_id=ITEM,
                allocated_by=ACTOR,
                allocated_qty=Decimal(1),
                asset_id=ASSET,
            )
        elif operation == "retire":
            AssetService.retire_asset(
                db, asset_id=ASSET, actor_id=ACTOR, reason="Retirement"
            )
        else:
            ReturnService.record_return(
                db,
                allocation_id=ALLOCATION,
                received_by=ACTOR,
                returned_qty=Decimal(1),
                return_condition="good",
                asset_id=ASSET,
            )

    lead = {
        "checkout": [(ResourceRequestItem, "FOR UPDATE")],
        "return": [(ResourceAllocation, "FOR NO KEY UPDATE")],
    }.get(operation, [])
    assert [(model, mode) for model, mode, _ in locks] == [
        *lead,
        (Resource, "FOR NO KEY UPDATE"),
        (ResourceAsset, "FOR UPDATE"),
    ]
    assert locks[-2][2].get("populate_existing", False) is (operation != "return")
    assert locks[-1][2].get("populate_existing", False) is (operation != "return")
    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()
    db.rollback.assert_not_called()
