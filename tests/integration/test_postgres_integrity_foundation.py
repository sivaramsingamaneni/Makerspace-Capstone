"""Runtime PostgreSQL 15 integrity tests (foundation group) on makerspace_v2_test."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from app.models import (
    AuditLog,
    InventoryMovement,
    ProjectMember,
    Resource,
    ResourceAllocation,
    ResourceAsset,
)
from conftest import (
    assert_pg_integrity_error,
    make_asset,
    make_category,
    make_project,
    make_resource,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# ==============================================================================
# CHECK Constraints
# ==============================================================================


@pytest.mark.parametrize(
    ("field", "constraint"),
    [
        ("on_hand_qty", "ck_resources_on_hand_qty_non_negative"),
        ("reserved_qty", "ck_resources_reserved_qty_non_negative"),
        ("allocated_qty", "ck_resources_allocated_qty_non_negative"),
        ("unavailable_qty", "ck_resources_unavailable_qty_non_negative"),
    ],
)
def test_resource_rejects_negative_quantities(
    pg_session: Session,
    field: str,
    constraint: str,
) -> None:
    cat = make_category(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        res = Resource(
            category_id=cat.id,
            sku=f"SKU-{make_unique_suffix()}",
            name="Negative Test",
            resource_type="reusable_tool",
            usage_mode="take_away",
            **{field: Decimal(-1)},
        )
        pg_session.add(res)
        pg_session.flush()
    assert_pg_integrity_error(exc_info, sqlstate="23514", constraint_name=constraint)


def test_resource_rejects_reserved_plus_unavailable_gt_on_hand(pg_session: Session) -> None:
    cat = make_category(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_resource(
            pg_session,
            cat,
            on_hand_qty=Decimal(2),
            reserved_qty=Decimal(2),
            unavailable_qty=Decimal(1),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resources_reserved_plus_unavailable_le_on_hand",
    )


@pytest.mark.parametrize(
    ("resource_type", "usage_mode", "constraint"),
    [
        ("invalid_type", "take_away", "ck_resources_valid_resource_type"),
        ("asset", "invalid_mode", "ck_resources_valid_usage_mode"),
        ("consumable", "onsite_only", "ck_resources_consumable_take_away_only"),
    ],
)
def test_resource_rejects_invalid_type_and_usage_mode(
    pg_session: Session,
    resource_type: str,
    usage_mode: str,
    constraint: str,
) -> None:
    cat = make_category(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_resource(
            pg_session,
            cat,
            resource_type=resource_type,
            usage_mode=usage_mode,
        )
    assert_pg_integrity_error(exc_info, sqlstate="23514", constraint_name=constraint)


@pytest.mark.parametrize("resource_type", ["asset", "reusable_tool"])
def test_non_consumable_rejects_fractional_quantity(
    pg_session: Session,
    resource_type: str,
) -> None:
    cat = make_category(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_resource(
            pg_session,
            cat,
            resource_type=resource_type,
            on_hand_qty=Decimal("1.500"),
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resources_non_consumable_integer_qty",
    )


@pytest.mark.parametrize(
    ("status", "condition", "constraint"),
    [
        ("bogus_status", "good", "ck_resource_assets_valid_status"),
        ("available", "bogus_condition", "ck_resource_assets_valid_condition"),
    ],
)
def test_asset_rejects_invalid_status_and_condition(
    pg_session: Session,
    status: str,
    condition: str,
    constraint: str,
) -> None:
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_asset(pg_session, res, status=status, condition=condition)
    assert_pg_integrity_error(exc_info, sqlstate="23514", constraint_name=constraint)


def test_serialized_allocation_rejects_qty_not_equal_to_one(pg_session: Session) -> None:
    user = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset = make_asset(pg_session, res)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceAllocation(
                allocation_source="direct_staff",
                resource_id=res.id,
                resource_type="asset",
                usage_mode="take_away",
                asset_id=asset.id,
                allocated_by=user.id,
                allocated_to=user.id,
                allocated_qty=Decimal(2),
                notes="Direct checkout invalid qty",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_resource_allocations_serialized_asset_qty_one",
    )


def test_inventory_movement_rejects_zero_qty_noop_and_bad_consumable_type(
    pg_session: Session,
) -> None:
    user = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")

    # Zero quantity
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            InventoryMovement(
                resource_id=res.id,
                resource_type="asset",
                movement_type="stock_receipt",
                quantity=Decimal(0),
                on_hand_before=Decimal(1),
                on_hand_after=Decimal(2),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=user.id,
                reason="Invalid zero qty",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_quantity_positive",
    )

    # No-op snapshot
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            InventoryMovement(
                resource_id=res.id,
                resource_type="asset",
                movement_type="admin_correction",
                quantity=Decimal(1),
                on_hand_before=Decimal(2),
                on_hand_after=Decimal(2),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=user.id,
                reason="No-op snapshot test",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_at_least_one_counter_changed",
    )

    # Consumable movement on non-consumable resource
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            InventoryMovement(
                resource_id=res.id,
                resource_type="asset",
                movement_type="consumable_issue",
                quantity=Decimal(1),
                on_hand_before=Decimal(2),
                on_hand_after=Decimal(1),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=user.id,
                reason="Invalid movement type for asset",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_inventory_movements_consumable_movement_requires_con_95df",
    )


def test_project_rejects_blank_code_title_and_both_terminal_timestamps(
    pg_session: Session,
) -> None:
    lead = make_user(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, code="   ")
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_projects_code_non_empty",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(pg_session, lead, title="   ")
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_projects_title_non_empty",
    )

    now = utc_now()
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_project(
            pg_session,
            lead,
            status="completed",
            completed_at=now,
            cancelled_at=now,
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_projects_terminal_timestamps_mutually_exclusive",
    )


# ==============================================================================
# Foreign Key Integrity
# ==============================================================================


def test_resource_rejects_missing_category_fk(pg_session: Session) -> None:
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            Resource(
                category_id=uuid.uuid4(),
                sku=f"SKU-{make_unique_suffix()}",
                name="Orphan Resource",
                resource_type="asset",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_resources_category_id_categories",
    )


def test_asset_rejects_missing_resource_and_composite_type_mismatch(pg_session: Session) -> None:
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="reusable_tool", usage_mode="take_away")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceAsset(
                resource_id=uuid.uuid4(),
                resource_type="asset",
                usage_mode="take_away",
                asset_tag=f"TAG-{make_unique_suffix()}",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_resource_assets_resource_id_type_usage_resources",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceAsset(
                resource_id=res.id,
                resource_type="asset",  # mismatches reusable_tool
                usage_mode="take_away",
                asset_tag=f"TAG-{make_unique_suffix()}",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_resource_assets_resource_id_type_usage_resources",
    )


def test_allocation_rejects_asset_belonging_to_different_resource(pg_session: Session) -> None:
    user = make_user(pg_session)
    cat = make_category(pg_session)
    res_a = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    res_b = make_resource(pg_session, cat, resource_type="asset", usage_mode="take_away")
    asset_a = make_asset(pg_session, res_a)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ResourceAllocation(
                allocation_source="direct_staff",
                resource_id=res_b.id,
                resource_type="asset",
                usage_mode="take_away",
                asset_id=asset_a.id,
                allocated_by=user.id,
                allocated_to=user.id,
                allocated_qty=Decimal(1),
                notes="Mismatched asset/resource",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_allocations_asset_resource",
    )


def test_audit_and_inventory_reject_invalid_actor_fk(pg_session: Session) -> None:
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="asset")
    missing_user_id = uuid.uuid4()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            AuditLog(
                actor_id=missing_user_id,
                action="test.invalid_actor",
                entity_type="resource",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_audit_logs_actor_id_users",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            InventoryMovement(
                resource_id=res.id,
                resource_type="asset",
                movement_type="stock_receipt",
                quantity=Decimal(1),
                on_hand_before=Decimal(2),
                on_hand_after=Decimal(3),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=missing_user_id,
                reason="Invalid actor test",
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23503",
        constraint_name="fk_inventory_movements_actor_id_users",
    )


def test_delete_referenced_category_and_user_are_restricted(pg_session: Session) -> None:
    user = make_user(pg_session)
    cat = make_category(pg_session)
    make_resource(pg_session, cat)
    make_project(pg_session, user)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(cat.__class__).where(cat.__class__.id == cat.id))
        pg_session.flush()
    assert_pg_integrity_error(exc_info, sqlstate="23503")

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(user.__class__).where(user.__class__.id == user.id))
        pg_session.flush()
    assert_pg_integrity_error(exc_info, sqlstate="23503")


# ==============================================================================
# Unique Constraints & Partial Unique Indexes
# ==============================================================================


def test_duplicate_user_email_case_insensitive_rejected(pg_session: Session) -> None:
    suffix = make_unique_suffix()
    make_user(pg_session, email=f"Alice-{suffix}@Example.com")
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_user(pg_session, email=f"alice-{suffix}@example.com")
    assert_pg_integrity_error(exc_info, sqlstate="23505", constraint_name="uq_users_email_lower")


def test_duplicate_sku_and_asset_tag_rejected(pg_session: Session) -> None:
    cat = make_category(pg_session)
    sku = f"DUP-SKU-{make_unique_suffix()}"
    res = make_resource(pg_session, cat, sku=sku)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_resource(pg_session, cat, sku=sku)
    assert_pg_integrity_error(exc_info, sqlstate="23505", constraint_name="uq_resources_sku")

    tag = f"DUP-TAG-{make_unique_suffix()}"
    make_asset(pg_session, res, asset_tag=tag)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        make_asset(pg_session, res, asset_tag=tag)
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_resource_assets_asset_tag",
    )


def test_project_member_partial_unique_indexes_and_history(pg_session: Session) -> None:
    lead1 = make_user(pg_session)
    lead2 = make_user(pg_session)
    member = make_user(pg_session)
    project = make_project(pg_session, lead1)
    t0 = utc_now() - timedelta(days=2)
    t1 = utc_now() - timedelta(days=1)

    # Inactive historical membership + rejoined active membership allowed
    pg_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=member.id,
            role="member",
            is_active=False,
            assigned_by=lead1.id,
            joined_at=t0,
            left_at=t1,
        )
    )
    pg_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=member.id,
            role="member",
            is_active=True,
            assigned_by=lead1.id,
            joined_at=t1,
        )
    )
    pg_session.flush()

    # Second active membership for same user rejected
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=member.id,
                role="member",
                is_active=True,
                assigned_by=lead1.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_project_members_active_user",
    )

    # Inactive prior lead + active current lead allowed
    pg_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=lead1.id,
            role="lead",
            is_active=False,
            assigned_by=lead1.id,
            joined_at=t0,
            left_at=t1,
        )
    )
    pg_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=lead2.id,
            role="lead",
            is_active=True,
            assigned_by=lead1.id,
            joined_at=t1,
        )
    )
    pg_session.flush()

    # Second active lead rejected
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=lead1.id,
                role="lead",
                is_active=True,
                assigned_by=lead2.id,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_project_members_active_lead",
    )


def test_duplicate_inventory_movement_idempotency_key_rejected(pg_session: Session) -> None:
    user = make_user(pg_session)
    cat = make_category(pg_session)
    res = make_resource(pg_session, cat, resource_type="consumable", on_hand_qty=Decimal(10))
    key = f"idem-{make_unique_suffix()}"

    pg_session.add(
        InventoryMovement(
            resource_id=res.id,
            resource_type="consumable",
            movement_type="stock_receipt",
            quantity=Decimal(5),
            on_hand_before=Decimal(5),
            on_hand_after=Decimal(10),
            reserved_before=Decimal(0),
            reserved_after=Decimal(0),
            allocated_before=Decimal(0),
            allocated_after=Decimal(0),
            unavailable_before=Decimal(0),
            unavailable_after=Decimal(0),
            actor_id=user.id,
            reason="Initial receipt",
            idempotency_key=key,
        )
    )
    pg_session.flush()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            InventoryMovement(
                resource_id=res.id,
                resource_type="consumable",
                movement_type="stock_receipt",
                quantity=Decimal(5),
                on_hand_before=Decimal(5),
                on_hand_after=Decimal(10),
                reserved_before=Decimal(0),
                reserved_after=Decimal(0),
                allocated_before=Decimal(0),
                allocated_after=Decimal(0),
                unavailable_before=Decimal(0),
                unavailable_after=Decimal(0),
                actor_id=user.id,
                reason="Duplicate retry",
                idempotency_key=key,
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23505",
        constraint_name="uq_inventory_movements_idempotency_key",
    )
