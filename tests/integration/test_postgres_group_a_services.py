"""Runtime PostgreSQL 15 integration & concurrency tests for Group A services.

Runs strictly against ``makerspace_v2_test``. Single-session tests use SAVEPOINT
rollback via ``pg_session``. True multi-session concurrency tests commit minimal
synthetic fixtures and clean them up unconditionally in ``finally``.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    AuditLog,
    Category,
    InventoryMovement,
    Notification,
    RequestReview,
    Resource,
    ResourceAllocation,
    ResourceAsset,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
    User,
)
from app.services import (
    AllocationService,
    ConflictError,
    DuplicateOperationError,
    InactiveUserError,
    InsufficientStockError,
    InventoryService,
    RequestService,
    ReturnService,
    ServiceError,
    ValidationError,
)
from conftest import (
    make_asset,
    make_category,
    make_project,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session


def _make_request_with_item(
    session: Session,
    *,
    requester: User,
    resource: Resource,
    requested_qty: Decimal,
    project_id=None,
    status: str = "submitted",
) -> tuple[ResourceRequest, ResourceRequestItem]:
    req = ResourceRequest(
        request_number=f"REQ-{make_unique_suffix()}",
        requester_id=requester.id,
        project_id=project_id,
        status=status,
    )
    session.add(req)
    session.flush()
    item = ResourceRequestItem(
        request_id=req.id,
        requester_id=requester.id,
        resource_id=resource.id,
        resource_type=resource.resource_type,
        usage_mode=resource.usage_mode,
        requested_qty=requested_qty,
        status="pending",
    )
    session.add(item)
    session.flush()
    return req, item


# ==============================================================================
# Single-Session Transactional Integration Tests (SAVEPOINT isolated)
# ==============================================================================


def test_inventory_apply_movement_snapshots_idempotency_and_rollback(pg_session: Session) -> None:
    actor = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(4))

    mv = InventoryService.apply_movement(
        pg_session,
        resource_id=res.id,
        movement_type="stock_receipt",
        quantity=Decimal(3),
        on_hand_delta=Decimal(3),
        actor_id=actor.id,
        reason="Delivered new tools",
        idempotency_key="rcpt-1",
    )
    pg_session.flush()
    assert mv.idempotency_key == "stock_receipt:rcpt-1"
    assert (mv.on_hand_before, mv.on_hand_after) == (Decimal(4), Decimal(7))
    assert res.on_hand_qty == Decimal(7)

    with pytest.raises(DuplicateOperationError):
        InventoryService.apply_movement(
            pg_session,
            resource_id=res.id,
            movement_type="stock_receipt",
            quantity=Decimal(1),
            on_hand_delta=Decimal(1),
            actor_id=actor.id,
            reason="Duplicate retry",
            idempotency_key="rcpt-1",
        )

    sp = pg_session.begin_nested()
    InventoryService.apply_movement(
        pg_session,
        resource_id=res.id,
        movement_type="admin_correction",
        quantity=Decimal(2),
        on_hand_delta=Decimal(-2),
        actor_id=actor.id,
        reason="Temp correction",
    )
    pg_session.flush()
    sp.rollback()
    pg_session.expire(res)
    assert res.on_hand_qty == Decimal(7)


def test_request_approval_insufficient_stock_and_expiry_sweep(pg_session: Session) -> None:
    reviewer = make_user(pg_session)
    student = make_user(pg_session)
    system_user = User(
        email=f"system-{make_unique_suffix()}@internal.local",
        full_name="System Actor",
        password_hash="!unusable-system-hash!",
        is_active=False,
    )
    pg_session.add(system_user)
    pg_session.flush()

    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(2))
    _req, item = _make_request_with_item(
        pg_session, requester=student, resource=res, requested_qty=Decimal(3)
    )

    with pytest.raises(InsufficientStockError):
        RequestService.approve_request_item(
            pg_session,
            request_item_id=item.id,
            reviewer_id=reviewer.id,
            approve_qty=Decimal(3),
        )

    # Self-review blocked
    with pytest.raises(ValidationError):
        RequestService.approve_request_item(
            pg_session,
            request_item_id=item.id,
            reviewer_id=student.id,
            approve_qty=Decimal(1),
        )

    past = utc_now() - timedelta(hours=1)
    review = RequestService.approve_request_item(
        pg_session,
        request_item_id=item.id,
        reviewer_id=reviewer.id,
        approve_qty=Decimal(2),
        reservation_expires_at=past,
    )
    pg_session.flush()
    assert review.decision == "partially_approved"
    assert res.reserved_qty == Decimal(2)

    expired_ids = RequestService.expire_due_reservations(
        pg_session, system_actor_id=system_user.id, now=utc_now()
    )
    pg_session.flush()
    assert expired_ids == [item.id]
    assert item.status == "expired"
    assert item.released_qty == Decimal(2)
    assert res.reserved_qty == Decimal(0)


def test_allocation_checkout_copies_project_id_and_checks_asset(pg_session: Session) -> None:
    staff = make_user(pg_session)
    student = make_user(pg_session)
    inactive = User(
        email=f"inactive-{make_unique_suffix()}@example.com",
        full_name="Inactive Student",
        password_hash="non-loginable-hash",
        is_active=False,
    )
    pg_session.add(inactive)
    pg_session.flush()

    proj = make_project(pg_session, student, status="active")
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(2))
    asset = make_asset(pg_session, res)
    _, item = _make_request_with_item(
        pg_session,
        requester=student,
        resource=res,
        requested_qty=Decimal(1),
        project_id=proj.id,
    )
    RequestService.approve_request_item(
        pg_session, request_item_id=item.id, reviewer_id=staff.id, approve_qty=Decimal(1)
    )
    pg_session.flush()

    alloc = AllocationService.checkout_request_item(
        pg_session,
        request_item_id=item.id,
        allocated_by=staff.id,
        allocated_qty=Decimal(1),
        asset_id=asset.id,
        idempotency_key="co-1",
    )
    pg_session.flush()
    assert alloc.project_id == proj.id
    assert alloc.idempotency_key == "checkout_request:co-1"
    assert asset.status == "allocated"
    assert (res.on_hand_qty, res.reserved_qty, res.allocated_qty) == (
        Decimal(1),
        Decimal(0),
        Decimal(1),
    )

    with pytest.raises(DuplicateOperationError):
        AllocationService.checkout_request_item(
            pg_session,
            request_item_id=item.id,
            allocated_by=staff.id,
            allocated_qty=Decimal(1),
            idempotency_key="co-1",
        )

    with pytest.raises(ConflictError):
        AllocationService.checkout_request_item(
            pg_session,
            request_item_id=item.id,
            allocated_by=staff.id,
            allocated_qty=Decimal(1),
        )

    with pytest.raises(InactiveUserError):
        AllocationService.create_direct_allocation(
            pg_session,
            resource_id=res.id,
            allocated_by=staff.id,
            allocated_to=inactive.id,
            allocated_qty=Decimal(1),
            notes="Should fail for inactive user",
        )


def test_returns_normal_partial_excessive_damaged_and_lost_routing(pg_session: Session) -> None:
    staff = make_user(pg_session)
    student = make_user(pg_session)
    cat = make_category(pg_session)

    # Pool-level reusable tool: test partial, normal, excessive, and lost routing (X11/F4)
    tool = make_resource(pg_session, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))
    alloc = AllocationService.create_direct_allocation(
        pg_session,
        resource_id=tool.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(3),
        notes="Group lab checkout",
    )
    pg_session.flush()
    assert (tool.on_hand_qty, tool.allocated_qty) == (Decimal(2), Decimal(3))

    ReturnService.record_return(
        pg_session,
        allocation_id=alloc.id,
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="good",
    )
    pg_session.flush()
    assert (alloc.returned_qty, alloc.lost_qty, alloc.status) == (
        Decimal(1),
        Decimal(0),
        "partially_returned",
    )
    assert (tool.on_hand_qty, tool.allocated_qty) == (Decimal(3), Decimal(2))

    # P0 / X11 / F4: lost item MUST increment lost_qty, NOT returned_qty or on_hand_qty
    ReturnService.record_return(
        pg_session,
        allocation_id=alloc.id,
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="lost",
    )
    pg_session.flush()
    assert (alloc.returned_qty, alloc.lost_qty) == (Decimal(1), Decimal(1))
    assert (tool.on_hand_qty, tool.allocated_qty) == (Decimal(3), Decimal(1))

    # Damaged return restores physical count into unavailable_qty (NOT available)
    ReturnService.record_return(
        pg_session,
        allocation_id=alloc.id,
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="damaged",
    )
    pg_session.flush()
    assert (alloc.returned_qty, alloc.lost_qty, alloc.status) == (
        Decimal(2),
        Decimal(1),
        "returned",
    )
    assert (tool.on_hand_qty, tool.unavailable_qty, tool.allocated_qty) == (
        Decimal(4),
        Decimal(1),
        Decimal(0),
    )

    with pytest.raises(ConflictError):
        ReturnService.record_return(
            pg_session,
            allocation_id=alloc.id,
            received_by=staff.id,
            returned_qty=Decimal(1),
            return_condition="good",
        )

    # Serialized asset: reject asset-less return (X2a/F2) and verify damaged asset stays damaged
    asset_res = make_resource(pg_session, cat, resource_type="asset", on_hand_qty=Decimal(1))
    asset = make_asset(pg_session, asset_res)
    s_alloc = AllocationService.create_direct_allocation(
        pg_session,
        resource_id=asset_res.id,
        allocated_by=staff.id,
        allocated_to=student.id,
        allocated_qty=Decimal(1),
        asset_id=asset.id,
        notes="Serialized checkout",
    )
    pg_session.flush()

    with pytest.raises(ValidationError):
        ReturnService.record_return(
            pg_session,
            allocation_id=s_alloc.id,
            received_by=staff.id,
            returned_qty=Decimal(1),
            return_condition="good",
            asset_id=None,
        )

    ReturnService.record_return(
        pg_session,
        allocation_id=s_alloc.id,
        received_by=staff.id,
        returned_qty=Decimal(1),
        return_condition="damaged",
        asset_id=asset.id,
    )
    pg_session.flush()
    assert asset.status == "damaged"
    assert asset.condition == "damaged"


# ==============================================================================
# True Two-Session PostgreSQL Concurrency Tests (with unconditional cleanup)
# ==============================================================================


def _cleanup_fixture_ids(
    engine: Engine,
    *,
    user_ids: list,
    category_ids: list,
    resource_ids: list,
    asset_ids: list,
    request_ids: list,
) -> None:
    with Session(engine) as s:
        if resource_ids:
            s.execute(delete(InventoryMovement).where(InventoryMovement.resource_id.in_(resource_ids)))
            s.execute(delete(ResourceReturn).where(ResourceReturn.resource_id.in_(resource_ids)))
            s.execute(
                delete(ResourceAllocation).where(ResourceAllocation.resource_id.in_(resource_ids))
            )
        if request_ids:
            s.execute(delete(RequestReview).where(RequestReview.request_id.in_(request_ids)))
            s.execute(
                delete(ResourceRequestItem).where(ResourceRequestItem.request_id.in_(request_ids))
            )
            s.execute(delete(ResourceRequest).where(ResourceRequest.id.in_(request_ids)))
        if user_ids:
            s.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
            s.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
        if asset_ids:
            s.execute(delete(ResourceAsset).where(ResourceAsset.id.in_(asset_ids)))
        if resource_ids:
            s.execute(delete(Resource).where(Resource.id.in_(resource_ids)))
        if category_ids:
            s.execute(delete(Category).where(Category.id.in_(category_ids)))
        if user_ids:
            s.execute(delete(User).where(User.id.in_(user_ids)))
        s.commit()


def test_concurrent_reservations_cannot_over_reserve(pg_engine: Engine) -> None:
    """Two independent sessions compete for the last 1 unit: exactly one succeeds."""
    with Session(pg_engine) as setup:
        reviewer = make_user(setup)
        student = make_user(setup)
        cat = make_category(setup)
        res = make_resource(setup, cat, resource_type="reusable_tool", on_hand_qty=Decimal(1))
        req1, item1 = _make_request_with_item(
            setup, requester=student, resource=res, requested_qty=Decimal(1)
        )
        req2, item2 = _make_request_with_item(
            setup, requester=student, resource=res, requested_qty=Decimal(1)
        )
        setup.commit()
        ids = (
            [reviewer.id, student.id],
            [cat.id],
            [res.id],
            [],
            [req1.id, req2.id],
        )
        item_ids = (item1.id, item2.id)
        reviewer_id = reviewer.id
        res_id = res.id

    def _approve(item_id) -> str:
        with Session(pg_engine) as sess:
            try:
                RequestService.approve_request_item(
                    sess,
                    request_item_id=item_id,
                    reviewer_id=reviewer_id,
                    approve_qty=Decimal(1),
                )
                sess.commit()
                return "ok"
            except ServiceError:
                sess.rollback()
                return "rejected"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_approve, item_ids))
        assert sorted(results) == ["ok", "rejected"]

        with Session(pg_engine) as check:
            r = check.execute(select(Resource).where(Resource.id == res_id)).scalar_one()
            assert r.on_hand_qty == Decimal(1)
            assert r.reserved_qty == Decimal(1)
    finally:
        _cleanup_fixture_ids(
            pg_engine,
            user_ids=ids[0],
            category_ids=ids[1],
            resource_ids=ids[2],
            asset_ids=ids[3],
            request_ids=ids[4],
        )


def test_concurrent_direct_allocations_same_asset_only_one_succeeds(pg_engine: Engine) -> None:
    """Two independent sessions try to allocate the same serialized asset concurrently."""
    with Session(pg_engine) as setup:
        staff = make_user(setup)
        student = make_user(setup)
        cat = make_category(setup)
        res = make_resource(setup, cat, resource_type="asset", on_hand_qty=Decimal(1))
        asset = make_asset(setup, res)
        setup.commit()
        ids = ([staff.id, student.id], [cat.id], [res.id], [asset.id], [])
        staff_id, student_id, res_id, asset_id = staff.id, student.id, res.id, asset.id

    def _allocate(tag: str) -> str:
        with Session(pg_engine) as sess:
            try:
                AllocationService.create_direct_allocation(
                    sess,
                    resource_id=res_id,
                    allocated_by=staff_id,
                    allocated_to=student_id,
                    allocated_qty=Decimal(1),
                    asset_id=asset_id,
                    notes=f"Concurrent checkout {tag}",
                )
                sess.commit()
                return "ok"
            except ServiceError:
                sess.rollback()
                return "rejected"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_allocate, ["t1", "t2"]))
        assert sorted(results) == ["ok", "rejected"]

        with Session(pg_engine) as check:
            r = check.execute(select(Resource).where(Resource.id == res_id)).scalar_one()
            a = check.execute(select(ResourceAsset).where(ResourceAsset.id == asset_id)).scalar_one()
            assert (r.on_hand_qty, r.allocated_qty) == (Decimal(0), Decimal(1))
            assert a.status == "allocated"
    finally:
        _cleanup_fixture_ids(
            pg_engine,
            user_ids=ids[0],
            category_ids=ids[1],
            resource_ids=ids[2],
            asset_ids=ids[3],
            request_ids=ids[4],
        )


def test_concurrent_returns_cannot_exceed_allocated_qty(pg_engine: Engine) -> None:
    """Two independent sessions try to return 1 each on a 1-unit allocation: only one succeeds."""
    with Session(pg_engine) as setup:
        staff = make_user(setup)
        student = make_user(setup)
        cat = make_category(setup)
        res = make_resource(setup, cat, resource_type="reusable_tool", on_hand_qty=Decimal(2))
        alloc = AllocationService.create_direct_allocation(
            setup,
            resource_id=res.id,
            allocated_by=staff.id,
            allocated_to=student.id,
            allocated_qty=Decimal(1),
            notes="Concurrent return setup",
        )
        setup.commit()
        ids = ([staff.id, student.id], [cat.id], [res.id], [], [])
        staff_id, alloc_id, res_id = staff.id, alloc.id, res.id

    def _return(_tag: str) -> str:
        with Session(pg_engine) as sess:
            try:
                ReturnService.record_return(
                    sess,
                    allocation_id=alloc_id,
                    received_by=staff_id,
                    returned_qty=Decimal(1),
                    return_condition="good",
                )
                sess.commit()
                return "ok"
            except ServiceError:
                sess.rollback()
                return "rejected"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_return, ["r1", "r2"]))
        assert sorted(results) == ["ok", "rejected"]

        with Session(pg_engine) as check:
            al = check.execute(
                select(ResourceAllocation).where(ResourceAllocation.id == alloc_id)
            ).scalar_one()
            r = check.execute(select(Resource).where(Resource.id == res_id)).scalar_one()
            assert al.returned_qty == Decimal(1)
            assert al.status == "returned"
            assert (r.on_hand_qty, r.allocated_qty) == (Decimal(2), Decimal(0))
    finally:
        _cleanup_fixture_ids(
            pg_engine,
            user_ids=ids[0],
            category_ids=ids[1],
            resource_ids=ids[2],
            asset_ids=ids[3],
            request_ids=ids[4],
        )
