"""Focused unit tests for Group A services (validation, idempotency, no auto-commit)."""

import uuid
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from app.models.catalog import Resource
from app.services import (
    AllocationService,
    InsufficientStockError,
    InventoryService,
    RequestService,
    ReturnService,
    ValidationError,
    format_idempotency_key,
)


def _mock_resource(
    *,
    resource_type: str = "reusable_tool",
    on_hand: Decimal = Decimal(5),
    reserved: Decimal = Decimal(1),
    allocated: Decimal = Decimal(0),
    unavailable: Decimal = Decimal(1),
) -> Resource:
    return Resource(
        id=uuid.uuid4(),
        category_id=uuid.uuid4(),
        sku="UNIT-SKU",
        name="Unit Tool",
        resource_type=resource_type,
        usage_mode="take_away",
        on_hand_qty=on_hand,
        reserved_qty=reserved,
        allocated_qty=allocated,
        unavailable_qty=unavailable,
    )


def test_format_idempotency_key_prefixes_and_is_idempotent() -> None:
    assert format_idempotency_key("checkout_request", None) is None
    assert format_idempotency_key("checkout_request", "abc-1") == "checkout_request:abc-1"
    assert (
        format_idempotency_key("checkout_request", "checkout_request:abc-1")
        == "checkout_request:abc-1"
    )
    with pytest.raises(ValidationError):
        format_idempotency_key("checkout_request", "   ")


def test_inventory_apply_movement_validation_and_no_commit() -> None:
    session = MagicMock()
    res = _mock_resource()
    actor = uuid.uuid4()

    with pytest.raises(ValidationError):
        InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type="bad_type",
            quantity=Decimal(1),
            on_hand_delta=Decimal(1),
            actor_id=actor,
            reason="invalid type",
            locked_resource=res,
        )

    with pytest.raises(ValidationError):
        InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type="admin_correction",
            quantity=Decimal(1),
            actor_id=actor,
            reason="no-op",
            locked_resource=res,
        )

    with pytest.raises(ValidationError):
        InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type="consumable_issue",
            quantity=Decimal(1),
            on_hand_delta=Decimal(-1),
            actor_id=actor,
            reason="wrong type for tool",
            locked_resource=res,
        )

    with pytest.raises(ValidationError):
        InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type="stock_receipt",
            quantity=Decimal("1.5"),
            on_hand_delta=Decimal("1.5"),
            actor_id=actor,
            reason="fractional tool",
            locked_resource=res,
        )

    with pytest.raises(InsufficientStockError):
        InventoryService.apply_movement(
            session,
            resource_id=res.id,
            movement_type="pool_reservation",
            quantity=Decimal(4),
            reserved_delta=Decimal(4),  # 1+4+1 = 6 > 5
            actor_id=actor,
            reason="over reserve",
            locked_resource=res,
        )

    mv = InventoryService.apply_movement(
        session,
        resource_id=res.id,
        movement_type="stock_receipt",
        quantity=Decimal(2),
        on_hand_delta=Decimal(2),
        actor_id=actor,
        reason="restock",
        locked_resource=res,
    )
    assert mv.on_hand_before == Decimal(5)
    assert mv.on_hand_after == Decimal(7)
    assert res.on_hand_qty == Decimal(7)
    session.add.assert_called_once_with(mv)
    session.commit.assert_not_called()


def test_service_entry_input_guards() -> None:
    session = MagicMock()
    uid = uuid.uuid4()

    with pytest.raises(ValidationError):
        RequestService.approve_request_item(
            session, request_item_id=uid, reviewer_id=uid, approve_qty=Decimal(0)
        )

    with pytest.raises(ValidationError):
        AllocationService.checkout_request_item(
            session, request_item_id=uid, allocated_by=uid, allocated_qty=Decimal(-1)
        )

    with pytest.raises(ValidationError):
        AllocationService.create_direct_allocation(
            session,
            resource_id=uid,
            allocated_by=uid,
            allocated_to=uid,
            allocated_qty=Decimal(1),
            notes="   ",
        )

    with pytest.raises(ValidationError):
        ReturnService.record_return(
            session,
            allocation_id=uid,
            received_by=uid,
            returned_qty=Decimal(1),
            return_condition="invalid_cond",
        )
