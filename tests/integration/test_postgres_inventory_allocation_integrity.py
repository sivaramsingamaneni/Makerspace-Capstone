"""Runtime PostgreSQL 15 integration tests for inventory, reservations, allocations, and returns.

Executes exclusively against the isolated ``makerspace_v2_test`` database via the
fail-closed ``pg_engine`` and SAVEPOINT-isolated ``pg_session`` fixtures.
"""

from decimal import Decimal

import pytest
from app.models import (
    InventoryMovement,
    RequestReview,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
    User,
)
from conftest import (
    assert_pg_integrity_error,
    make_asset,
    make_category,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _make_request(session: Session, requester: User, *, status: str = "submitted") -> ResourceRequest:
    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=requester.id,
        status=status,
    )
    session.add(req)
    session.flush()
    return req


def _make_request_item(
    session: Session,
    req: ResourceRequest,
    res: Resource,
    *,
    requested_qty: Decimal = Decimal(2),
    approved_qty: Decimal = Decimal(0),
    allocated_qty: Decimal = Decimal(0),
    released_qty: Decimal = Decimal(0),
    status: str = "pending",
) -> ResourceRequestItem:
    item = ResourceRequestItem(
        request_id=req.id,
        requester_id=req.requester_id,
        resource_id=res.id,
        resource_type=res.resource_type,
        usage_mode=res.usage_mode,
        requested_qty=requested_qty,
        approved_qty=approved_qty,
        allocated_qty=allocated_qty,
        released_qty=released_qty,
        status=status,
    )
    session.add(item)
    session.flush()
    return item


def _make_allocation(
    session: Session,
    res: Resource,
    *,
    allocated_by: User,
    allocated_to: User,
    allocation_source: str = "direct_staff",
    request_item: ResourceRequestItem | None = None,
    asset: ResourceAsset | None = None,
    allocated_qty: Decimal = Decimal(1),
    returned_qty: Decimal = Decimal(0),
    lost_qty: Decimal = Decimal(0),
    status: str = "active",
    notes: str | None = "Direct staff checkout",
    idempotency_key: str | None = None,
) -> ResourceAllocation:
    alloc = ResourceAllocation(
        allocation_source=allocation_source,
        request_item_id=request_item.id if request_item else None,
        resource_id=res.id,
        resource_type=res.resource_type,
        usage_mode=res.usage_mode,
        asset_id=asset.id if asset else None,
        allocated_by=allocated_by.id,
        allocated_to=allocated_to.id,
        allocated_qty=allocated_qty,
        returned_qty=returned_qty,
        lost_qty=lost_qty,
        status=status,
        notes=notes,
        idempotency_key=idempotency_key,
    )
    session.add(alloc)
    session.flush()
    return alloc


def _make_movement(
    session: Session,
    res: Resource,
    actor: User,
    *,
    movement_type: str = "stock_receipt",
    quantity: Decimal = Decimal(1),
    asset: ResourceAsset | None = None,
    on_hand_before: Decimal = Decimal(2),
    on_hand_after: Decimal = Decimal(3),
    reserved_before: Decimal = Decimal(0),
    reserved_after: Decimal = Decimal(0),
    allocated_before: Decimal = Decimal(0),
    allocated_after: Decimal = Decimal(0),
    unavailable_before: Decimal = Decimal(0),
    unavailable_after: Decimal = Decimal(0),
    reason: str = "Integration test movement",
    reference_type: str | None = None,
    reference_id=None,
) -> InventoryMovement:
    mv = InventoryMovement(
        resource_id=res.id,
        resource_type=res.resource_type,
        asset_id=asset.id if asset else None,
        movement_type=movement_type,
        quantity=quantity,
        on_hand_before=on_hand_before,
        on_hand_after=on_hand_after,
        reserved_before=reserved_before,
        reserved_after=reserved_after,
        allocated_before=allocated_before,
        allocated_after=allocated_after,
        unavailable_before=unavailable_before,
        unavailable_after=unavailable_after,
        actor_id=actor.id,
        reason=reason,
        reference_type=reference_type,
        reference_id=reference_id,
    )
    session.add(mv)
    session.flush()
    return mv


# ==============================================================================
# Group 1 — Pool-Level Reservations & Reviews (Cases 1–8)
# ==============================================================================


def test_01_valid_pool_level_request_and_approval_flow(pg_session: Session) -> None:
    """Case 1: Pool-level approval succeeds without selecting individual ResourceAsset."""
    requester = make_user(pg_session)
    reviewer = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res, status="available")

    req = _make_request(pg_session, requester)
    item = _make_request_item(
        pg_session,
        req,
        res,
        requested_qty=Decimal(1),
        approved_qty=Decimal(1),
        status="approved",
    )
    review = RequestReview(
        request_id=req.id,
        requester_id=requester.id,
        request_item_id=item.id,
        reviewer_id=reviewer.id,
        decision="approved",
        approved_qty=Decimal(1),
    )
    pg_session.add(review)
    pg_session.flush()

    assert item.approved_qty == Decimal(1)
    assert asset.status == "available"


def test_02_request_item_rejects_approved_gt_requested(pg_session: Session) -> None:
    """Case 2: approved_qty > requested_qty rejected by CHECK constraint."""
    requester = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    req = _make_request(pg_session, requester)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_request_item(
            pg_session,
            req,
            res,
            requested_qty=Decimal(2),
            approved_qty=Decimal(3),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_request_items_approved_le_requested",
    )


def test_03_request_item_rejects_allocated_plus_released_gt_approved(pg_session: Session) -> None:
    """Case 3: allocated_qty + released_qty > approved_qty rejected by CHECK constraint."""
    requester = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    req = _make_request(pg_session, requester)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_request_item(
            pg_session,
            req,
            res,
            requested_qty=Decimal(3),
            approved_qty=Decimal(2),
            allocated_qty=Decimal(2),
            released_qty=Decimal(1),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_request_items_allocated_plus_released_le_approved",
    )


def test_04_request_item_rejects_duplicate_request_resource(pg_session: Session) -> None:
    """Case 4: Duplicate (request_id, resource_id) rejected by unique constraint."""
    requester = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    req = _make_request(pg_session, requester)
    _make_request_item(pg_session, req, res)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_request_item(pg_session, req, res)
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_request_items_request_resource",
    )


def test_05_request_item_rejects_onsite_only_resource(pg_session: Session) -> None:
    """Case 5: onsite_only resource cannot enter take-away resource_request_items."""
    requester = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")
    req = _make_request(pg_session, requester)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_request_item(pg_session, req, res, requested_qty=Decimal(1))
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_request_items_take_away_usage_mode_only",
    )


def test_06_request_item_integer_vs_fractional_quantity_rules(pg_session: Session) -> None:
    """Case 6: Fractional qty rejected for asset/reusable_tool, accepted for consumable."""
    requester = make_user(pg_session)
    cat = make_category(pg_session)
    req = _make_request(pg_session, requester)

    for r_type in ("asset", "reusable_tool"):
        res = make_resource(pg_session, cat, resource_type=r_type)
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            _make_request_item(pg_session, req, res, requested_qty=Decimal("1.500"))
        assert_pg_integrity_error(
            exc_info,
            sqlstate="23514",
            constraint_name="ck_resource_request_items_non_consumable_integer_qty",
        )

    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    item = _make_request_item(pg_session, req, consumable, requested_qty=Decimal("1.250"))
    assert item.requested_qty == Decimal("1.250")


def test_07_request_review_rejects_self_review(pg_session: Session) -> None:
    """Case 7: Requester cannot review or approve their own request."""
    requester = make_user(pg_session)
    req = _make_request(pg_session, requester)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            RequestReview(
                request_id=req.id,
                requester_id=requester.id,
                reviewer_id=requester.id,
                decision="approved",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_request_reviews_no_self_review",
    )


def test_08_request_review_rejects_item_from_different_request(pg_session: Session) -> None:
    """Case 8: request_reviews.request_item_id must belong to the same request_id."""
    user1 = make_user(pg_session)
    user2 = make_user(pg_session)
    reviewer = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    req1 = _make_request(pg_session, user1)
    req2 = _make_request(pg_session, user2)
    item_on_req2 = _make_request_item(pg_session, req2, res)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            RequestReview(
                request_id=req1.id,
                requester_id=user1.id,
                request_item_id=item_on_req2.id,
                reviewer_id=reviewer.id,
                decision="approved",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_request_reviews_item_request",
    )


# ==============================================================================
# Group 2 — Allocations (Cases 9–16)
# ==============================================================================


def test_09_allocation_request_source_requires_request_item_id(pg_session: Session) -> None:
    """Case 9: allocation_source='request' with NULL request_item_id rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=staff,
            allocation_source="request",
            request_item=None,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_source_matches_request_item",
    )


def test_10_allocation_direct_staff_forbids_request_item_id(pg_session: Session) -> None:
    """Case 10: allocation_source='direct_staff' with non-null request_item_id rejected."""
    requester = make_user(pg_session)
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    req = _make_request(pg_session, requester)
    item = _make_request_item(pg_session, req, res, approved_qty=Decimal(1), status="approved")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=requester,
            allocation_source="direct_staff",
            request_item=item,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_source_matches_request_item",
    )


def test_11_allocation_direct_staff_requires_non_empty_notes(pg_session: Session) -> None:
    """Case 11: direct_staff allocation rejects NULL or whitespace-only notes."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    for bad_notes in (None, "   "):
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            _make_allocation(
                pg_session,
                res,
                allocated_by=staff,
                allocated_to=staff,
                allocation_source="direct_staff",
                notes=bad_notes,
            )
        assert_pg_integrity_error(
            exc_info,
            sqlstate="23514",
            constraint_name="ck_resource_allocations_direct_staff_requires_reason",
        )


def test_12_allocation_request_backed_rejects_wrong_owner_or_resource(pg_session: Session) -> None:
    """Case 12: request-backed allocation must match requester_id and resource_id."""
    requester = make_user(pg_session)
    other_user = make_user(pg_session)
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="reusable_tool")
    res_b = make_resource(pg_session, cat, resource_type="reusable_tool")
    req = _make_request(pg_session, requester)
    item_a = _make_request_item(pg_session, req, res_a, approved_qty=Decimal(1), status="approved")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res_a,
            allocated_by=staff,
            allocated_to=other_user,
            allocation_source="request",
            request_item=item_a,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_allocations_request_item_res_type_owner",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res_b,
            allocated_by=staff,
            allocated_to=requester,
            allocation_source="request",
            request_item=item_a,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_allocations_request_item_res_type_owner",
    )


def test_13_allocation_rejects_onsite_only_resource(pg_session: Session) -> None:
    """Case 13: onsite_only resource cannot be allocated for take-away."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="onsite_only")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=staff,
            allocation_source="direct_staff",
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_take_away_usage_mode_only",
    )


def test_14_double_active_asset_allocation_rejected_until_returned(pg_session: Session) -> None:
    """Case 14: Partial unique index prevents double active allocation of the same asset."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)

    first = _make_allocation(
        pg_session,
        res,
        allocated_by=staff,
        allocated_to=staff,
        asset=asset,
        status="active",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=staff,
            asset=asset,
            status="active",
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_active_asset_allocation",
    )

    first.status = "returned"
    first.returned_qty = Decimal(1)
    pg_session.flush()

    second = _make_allocation(
        pg_session,
        res,
        allocated_by=staff,
        allocated_to=staff,
        asset=asset,
        status="active",
    )
    assert second.id != first.id


def test_15_allocation_rejects_returned_plus_lost_gt_allocated(pg_session: Session) -> None:
    """Case 15: returned_qty + lost_qty > allocated_qty rejected (F4 lost tracked separately)."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=staff,
            allocated_qty=Decimal(2),
            returned_qty=Decimal(1),
            lost_qty=Decimal(2),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_returned_plus_lost_le_allocated",
    )


def test_16_allocation_rejects_duplicate_idempotency_key(pg_session: Session) -> None:
    """Case 16: Duplicate idempotency_key on resource_allocations rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    key = f"alloc-{make_unique_suffix()}"

    _make_allocation(pg_session, res, allocated_by=staff, allocated_to=staff, idempotency_key=key)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            res,
            allocated_by=staff,
            allocated_to=staff,
            idempotency_key=key,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_resource_allocations_idempotency_key",
    )


# ==============================================================================
# Group 3 — Returns & Consumables (Cases 17–24 + F2 MATCH SIMPLE characterization)
# ==============================================================================


def test_17_return_rejects_mismatched_resource_or_type(pg_session: Session) -> None:
    """Case 17: Return resource_id/resource_type must match its allocation."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="reusable_tool")
    res_b = make_resource(pg_session, cat, resource_type="reusable_tool")
    alloc_a = _make_allocation(pg_session, res_a, allocated_by=staff, allocated_to=staff)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc_a.id,
                resource_id=res_b.id,
                resource_type="reusable_tool",
                received_by=staff.id,
                returned_qty=Decimal(1),
                return_condition="good",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_returns_allocation_res_type",
    )


def test_18_return_rejects_mismatched_asset_vs_allocation(pg_session: Session) -> None:
    """Case 18: Return with a different non-null asset_id than allocation is rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset_1 = make_asset(pg_session, res)
    asset_2 = make_asset(pg_session, res)
    alloc = _make_allocation(pg_session, res, allocated_by=staff, allocated_to=staff, asset=asset_1)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=res.id,
                resource_type="asset",
                asset_id=asset_2.id,
                received_by=staff.id,
                returned_qty=Decimal(1),
                return_condition="good",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_returns_allocation_asset",
    )


def test_19_return_rejects_serialized_asset_qty_gt_one(pg_session: Session) -> None:
    """Case 19: Serialized asset return rejects returned_qty > 1."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)
    alloc = _make_allocation(pg_session, res, allocated_by=staff, allocated_to=staff, asset=asset)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=res.id,
                resource_type="asset",
                asset_id=asset.id,
                received_by=staff.id,
                returned_qty=Decimal(2),
                return_condition="good",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_returns_serialized_asset_qty_one",
    )


def test_20_consumable_allocation_and_return_reject_serialized_asset(pg_session: Session) -> None:
    """Case 20: Consumables cannot reference serialized asset_id on allocations or returns."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    other_res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    other_asset = make_asset(pg_session, other_res)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_allocation(
            pg_session,
            consumable,
            allocated_by=staff,
            allocated_to=staff,
            asset=other_asset,
            allocated_qty=Decimal(1),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_consumable_no_serialized_asset",
    )

    alloc = _make_allocation(
        pg_session,
        consumable,
        allocated_by=staff,
        allocated_to=staff,
        allocated_qty=Decimal("1.500"),
    )
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=consumable.id,
                resource_type="consumable",
                asset_id=other_asset.id,
                received_by=staff.id,
                returned_qty=Decimal("0.500"),
                return_condition="unused_consumable",
                verified_unopened=True,
                verified_by=staff.id,
                verified_at=utc_now(),
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_returns_consumable_no_serialized_asset",
    )


@pytest.mark.parametrize("bad_condition", ["good", "lost"])
def test_21_consumable_return_rejects_non_unused_condition(
    pg_session: Session,
    bad_condition: str,
) -> None:
    """Case 21: Consumable returns allow only return_condition='unused_consumable'."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    alloc = _make_allocation(
        pg_session,
        consumable,
        allocated_by=staff,
        allocated_to=staff,
        allocated_qty=Decimal(2),
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=consumable.id,
                resource_type="consumable",
                received_by=staff.id,
                returned_qty=Decimal(1),
                return_condition=bad_condition,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_returns_consumable_unused_return_only",
    )


def test_22_unused_consumable_return_requires_verification_fields(pg_session: Session) -> None:
    """Case 22: unused_consumable return requires verified_unopened, verified_by, verified_at."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    alloc = _make_allocation(
        pg_session,
        consumable,
        allocated_by=staff,
        allocated_to=staff,
        allocated_qty=Decimal(2),
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=consumable.id,
                resource_type="consumable",
                received_by=staff.id,
                returned_qty=Decimal("0.500"),
                return_condition="unused_consumable",
                verified_unopened=False,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_returns_unused_consumable_requires_verification",
    )


def test_23_valid_verified_fractional_unused_consumable_return_accepted(
    pg_session: Session,
) -> None:
    """Case 23: Verified fractional unused_consumable return succeeds cleanly."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    alloc = _make_allocation(
        pg_session,
        consumable,
        allocated_by=staff,
        allocated_to=staff,
        allocated_qty=Decimal("1.500"),
    )
    ret = ResourceReturn(
        allocation_id=alloc.id,
        resource_id=consumable.id,
        resource_type="consumable",
        received_by=staff.id,
        returned_qty=Decimal("0.500"),
        return_condition="unused_consumable",
        verified_unopened=True,
        verified_by=staff.id,
        verified_at=utc_now(),
    )
    pg_session.add(ret)
    pg_session.flush()
    assert ret.returned_qty == Decimal("0.500")


def test_24_return_rejects_duplicate_idempotency_key(pg_session: Session) -> None:
    """Case 24: Duplicate idempotency_key on resource_returns rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")
    alloc = _make_allocation(
        pg_session,
        res,
        allocated_by=staff,
        allocated_to=staff,
        allocated_qty=Decimal(2),
    )
    key = f"ret-{make_unique_suffix()}"

    pg_session.add(
        ResourceReturn(
            allocation_id=alloc.id,
            resource_id=res.id,
            resource_type="reusable_tool",
            received_by=staff.id,
            returned_qty=Decimal(1),
            return_condition="good",
            idempotency_key=key,
        )
    )
    pg_session.flush()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceReturn(
                allocation_id=alloc.id,
                resource_id=res.id,
                resource_type="reusable_tool",
                received_by=staff.id,
                returned_qty=Decimal(1),
                return_condition="good",
                idempotency_key=key,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_resource_returns_idempotency_key",
    )


def test_f2_match_simple_allows_null_asset_return_for_serialized_allocation(
    pg_session: Session,
) -> None:
    """F2 characterization: PostgreSQL MATCH SIMPLE skips FK when return.asset_id IS NULL.

    This proves the database does NOT block an asset-less return for a serialized
    allocation; the future return service layer MUST reject this case explicitly.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)
    alloc = _make_allocation(pg_session, res, allocated_by=staff, allocated_to=staff, asset=asset)

    assetless_return = ResourceReturn(
        allocation_id=alloc.id,
        resource_id=res.id,
        resource_type="asset",
        asset_id=None,  # MATCH SIMPLE skips fk_returns_allocation_asset
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="good",
    )
    pg_session.add(assetless_return)
    pg_session.flush()
    assert assetless_return.id is not None


# ==============================================================================
# Group 4 — Inventory Movement Ledger (Cases 25–29 + F5 characterization)
# ==============================================================================


def test_25_valid_consumable_fractional_issue_and_adjustment_accepted(pg_session: Session) -> None:
    """Case 25: Fractional consumable_issue and consumable_adjustment succeed with NULL asset."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    consumable = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))

    issue = _make_movement(
        pg_session,
        consumable,
        staff,
        movement_type="consumable_issue",
        quantity=Decimal("0.750"),
        on_hand_before=Decimal("10.000"),
        on_hand_after=Decimal("9.250"),
    )
    adj = _make_movement(
        pg_session,
        consumable,
        staff,
        movement_type="consumable_adjustment",
        quantity=Decimal("0.250"),
        on_hand_before=Decimal("9.250"),
        on_hand_after=Decimal("9.500"),
    )
    assert issue.asset_id is None
    assert adj.asset_id is None


def test_26_inventory_movement_rejects_serialized_asset_qty_gt_one(pg_session: Session) -> None:
    """Case 26: Serialized asset movement rejects quantity > 1."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_movement(pg_session, res, staff, asset=asset, quantity=Decimal(2))
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_serialized_asset_qty_one",
    )


def test_27_inventory_movement_rejects_reserved_plus_unavailable_gt_on_hand_after(
    pg_session: Session,
) -> None:
    """Case 27: Invalid resulting snapshot violating reserved + unavailable <= on_hand fails."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_movement(
            pg_session,
            res,
            staff,
            movement_type="pool_reservation",
            quantity=Decimal(2),
            on_hand_before=Decimal(2),
            on_hand_after=Decimal(2),
            reserved_before=Decimal(0),
            reserved_after=Decimal(2),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(1),
        )
    # PostgreSQL truncates identifiers > 63 bytes via SQLAlchemy hash suffix:
    # ck_inventory_movements_snapshot_reserved_plus_unavailable_le_on_hand (68 chars)
    # -> ck_inventory_movements_snapshot_reserved_plus_unavailab_65d3 (63 chars)
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_snapshot_reserved_plus_unavailab_65d3",
    )


def test_28_inventory_movement_rejects_half_populated_reference_pair(pg_session: Session) -> None:
    """Case 28: reference_type without reference_id (or vice versa) is rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_movement(pg_session, res, staff, reference_type="resource_allocation")
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_reference_pair_consistency",
    )


def test_29_inventory_movement_rejects_blank_reason(pg_session: Session) -> None:
    """Case 29: Empty/whitespace-only reason is rejected."""
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_movement(pg_session, res, staff, reason="   ")
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_reason_non_empty",
    )


def test_f5_logically_incorrect_snapshot_delta_accepted_by_db(pg_session: Session) -> None:
    """F5 characterization: DB checks snapshot bounds, not delta == ±quantity math.

    quantity=5 with on_hand delta=+1 satisfies existing CHECKs; exact movement
    delta validation MUST be enforced inside the transactional service layer.
    """
    staff = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(10))

    mv = _make_movement(
        pg_session,
        res,
        staff,
        movement_type="stock_receipt",
        quantity=Decimal(5),  # claims 5 units
        on_hand_before=Decimal(10),
        on_hand_after=Decimal(11),  # only changed by +1
    )
    assert mv.id is not None

