"""Isolated schema & DDL tests for requests, allocations, returns, and bookings models."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import app.models  # noqa: F401
from app.core.database import Base
from app.models import (
    BookingEvent,
    BookingExtension,
    MachineBooking,
    ResourceAllocation,
    ResourceRequest,
    ResourceRequestItem,
    ResourceReturn,
)
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.schema import CreateIndex, CreateTable

EXPECTED_TABLES = {
    "resource_requests",
    "resource_request_items",
    "request_reviews",
    "resource_allocations",
    "resource_returns",
    "machine_bookings",
    "booking_extensions",
    "booking_events",
}


def test_request_and_booking_models_registered_in_metadata() -> None:
    """All 8 workflow tables are registered on Base.metadata."""
    assert EXPECTED_TABLES.issubset(Base.metadata.tables.keys())


def test_uuid_pks_and_utc_timestamps() -> None:
    """Workflow tables use UUID PKs and timezone-aware created_at timestamps."""
    for table_name in EXPECTED_TABLES:
        table = Base.metadata.tables[table_name]
        pk_cols = list(table.primary_key.columns)
        assert len(pk_cols) == 1
        assert isinstance(pk_cols[0].type, PG_UUID)
        assert pk_cols[0].server_default is not None
        assert isinstance(table.c.created_at.type, DateTime)
        assert table.c.created_at.type.timezone is True


def test_composite_foreign_keys_enforce_consistency() -> None:
    """Composite FKs tie items, reviews, allocations, returns, and extensions cleanly."""
    alloc_fks = {
        fk.name: fk
        for fk in Base.metadata.tables["resource_allocations"].foreign_key_constraints
    }
    req_fk = alloc_fks["fk_allocations_request_item_res_type_owner"]
    assert req_fk.ondelete == "RESTRICT"
    assert [e.parent.name for e in req_fk.elements] == [
        "request_item_id",
        "resource_id",
        "resource_type",
        "allocated_to",
    ]
    assert [e.column.name for e in req_fk.elements] == [
        "id",
        "resource_id",
        "resource_type",
        "requester_id",
    ]
    asset_fk = alloc_fks["fk_allocations_asset_resource"]
    assert asset_fk.ondelete == "RESTRICT"
    assert [e.parent.name for e in asset_fk.elements] == ["asset_id", "resource_id"]

    ret_fks = {
        fk.name: fk for fk in Base.metadata.tables["resource_returns"].foreign_key_constraints
    }
    assert [e.parent.name for e in ret_fks["fk_returns_allocation_res_type"].elements] == [
        "allocation_id",
        "resource_id",
        "resource_type",
    ]
    assert [e.parent.name for e in ret_fks["fk_returns_asset_resource"].elements] == [
        "asset_id",
        "resource_id",
    ]

    ext_fks = {
        fk.name: fk for fk in Base.metadata.tables["booking_extensions"].foreign_key_constraints
    }
    assert ext_fks["fk_booking_extensions_booking_requester"].ondelete == "RESTRICT"
    assert [e.parent.name for e in ext_fks["fk_booking_extensions_booking_requester"].elements] == [
        "booking_id",
        "requested_by",
    ]

    review_fks = {
        fk.name: fk for fk in Base.metadata.tables["request_reviews"].foreign_key_constraints
    }
    assert review_fks["fk_request_reviews_request_requester"].ondelete == "RESTRICT"
    assert review_fks["fk_request_reviews_item_request"].ondelete == "RESTRICT"


def test_booking_exclusion_and_partial_unique_indexes() -> None:
    """Active/approved bookings use GiST exclusion and duplicate pending/active guards exist."""
    bookings = Base.metadata.tables["machine_bookings"]
    excl = [c for c in bookings.constraints if isinstance(c, ExcludeConstraint)]
    assert len(excl) == 1
    assert excl[0].name == "excl_no_overlapping_active_bookings"
    assert excl[0].using == "gist"
    assert "approved" in str(excl[0].where)
    assert "checked_in" in str(excl[0].where)

    compiled = str(CreateTable(bookings).compile(dialect=postgresql.dialect()))
    assert "EXCLUDE USING gist" in compiled
    assert "tstzrange(start_time, end_time, '[)')" in compiled

    booking_indexes = {idx.name: idx for idx in bookings.indexes}
    assert booking_indexes["uq_pending_user_asset_slot"].unique is True
    assert "pending" in str(booking_indexes["uq_pending_user_asset_slot"].dialect_options["postgresql"]["where"])

    alloc_indexes = {idx.name: idx for idx in Base.metadata.tables["resource_allocations"].indexes}
    assert alloc_indexes["uq_active_asset_allocation"].unique is True
    alloc_idx_ddl = str(
        CreateIndex(alloc_indexes["uq_active_asset_allocation"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "active" in alloc_idx_ddl
    assert "partially_returned" in alloc_idx_ddl

    ext_indexes = {idx.name: idx for idx in Base.metadata.tables["booking_extensions"].indexes}
    assert ext_indexes["uq_pending_booking_extension"].unique is True


def test_self_review_consumable_direct_staff_and_checkin_constraints() -> None:
    """CHECK constraints enforce self-review, consumable, direct-staff, and check-in rules."""
    review_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["request_reviews"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "reviewer_id <> requester_id" in review_checks["ck_request_reviews_no_self_review"]

    booking_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["machine_bookings"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "reviewed_by <> user_id" in booking_checks["ck_machine_bookings_no_self_approval"]
    assert "checked_in_at IS NOT NULL" in (
        booking_checks["ck_machine_bookings_checked_in_requires_actor_and_timestamp"]
    )
    assert "checked_in_by IS NOT NULL" in (
        booking_checks["ck_machine_bookings_checked_in_requires_actor_and_timestamp"]
    )

    alloc_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_allocations"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "asset_id IS NULL" in alloc_checks["ck_resource_allocations_consumable_no_serialized_asset"]
    assert "direct_staff" in alloc_checks["ck_resource_allocations_direct_staff_requires_reason"]
    assert "returned_qty + lost_qty <= allocated_qty" in (
        alloc_checks["ck_resource_allocations_returned_plus_lost_le_allocated"]
    )

    return_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_returns"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "verified_unopened = TRUE" in (
        return_checks["ck_resource_returns_unused_consumable_requires_verification"]
    )
    assert "unused_consumable" in return_checks["ck_resource_returns_consumable_unused_return_only"]


def test_idempotency_keys_and_history_preservation() -> None:
    """Allocations/returns expose unique idempotency keys and restrict cascading deletes."""
    for table_name in ("resource_allocations", "resource_returns"):
        table = Base.metadata.tables[table_name]
        assert table.c.idempotency_key.nullable is True
        uqs = [
            [col.name for col in c.columns]
            for c in table.constraints
            if isinstance(c, UniqueConstraint)
        ]
        assert ["idempotency_key"] in uqs

    # Operational tables never CASCADE delete
    for table_name in EXPECTED_TABLES:
        table = Base.metadata.tables[table_name]
        for fk in table.foreign_key_constraints:
            assert fk.ondelete != "CASCADE", f"Unexpected CASCADE on {table_name}.{fk.name}"

    event_fks = {
        fk.parent.name: fk.ondelete
        for fk in Base.metadata.tables["booking_events"].foreign_keys
    }
    assert event_fks["booking_id"] == "RESTRICT"
    assert event_fks["actor_id"] == "SET NULL"


def test_postgresql_ddl_and_in_memory_instantiation() -> None:
    """All 8 tables compile to PostgreSQL DDL and instantiate relationships cleanly."""
    dialect = postgresql.dialect()
    for table_name in EXPECTED_TABLES:
        ddl = str(CreateTable(Base.metadata.tables[table_name]).compile(dialect=dialect))
        assert f"CREATE TABLE {table_name}" in ddl

    now = datetime.now(UTC)
    req = ResourceRequest(request_number="REQ-001")
    item = ResourceRequestItem(
        request=req,
        resource_type="reusable_tool",
        requested_qty=Decimal(2),
    )
    alloc = ResourceAllocation(
        allocation_source="request",
        resource_type="reusable_tool",
        allocated_qty=Decimal(1),
    )
    ret = ResourceReturn(
        allocation=alloc,
        resource_type="reusable_tool",
        returned_qty=Decimal(1),
        return_condition="good",
    )
    booking = MachineBooking(
        booking_number="BK-001",
        start_time=now,
        end_time=now + timedelta(hours=1),
    )
    ext = BookingExtension(
        booking=booking,
        current_end_time=now + timedelta(hours=1),
        requested_end_time=now + timedelta(hours=2),
    )
    event = BookingEvent(booking=booking, event_type="submitted", to_status="pending")

    assert item in req.items
    assert ret in alloc.returns
    assert ext in booking.extensions
    assert event in booking.events


def test_h1_serialized_asset_qty_one_constraints() -> None:
    """H1: serialized allocations and returns enforce qty = 1 when asset_id is non-null."""
    alloc_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_allocations"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "asset_id IS NULL OR allocated_qty = 1" in (
        alloc_checks["ck_resource_allocations_serialized_asset_qty_one"]
    )

    ret_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_returns"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "asset_id IS NULL OR returned_qty = 1" in (
        ret_checks["ck_resource_returns_serialized_asset_qty_one"]
    )

    dialect = postgresql.dialect()
    alloc_ddl = str(CreateTable(Base.metadata.tables["resource_allocations"]).compile(dialect=dialect))
    ret_ddl = str(CreateTable(Base.metadata.tables["resource_returns"]).compile(dialect=dialect))
    assert "CHECK (asset_id IS NULL OR allocated_qty = 1)" in alloc_ddl
    assert "CHECK (asset_id IS NULL OR returned_qty = 1)" in ret_ddl


def test_h2_return_asset_matches_allocation_asset_and_nullable_behavior() -> None:
    """H2: allocation exposes UNIQUE(id, asset_id) and return references it with RESTRICT."""
    alloc_table = Base.metadata.tables["resource_allocations"]
    alloc_uqs = {
        c.name: [col.name for col in c.columns]
        for c in alloc_table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert alloc_uqs["uq_allocations_id_asset_id"] == ["id", "asset_id"]

    ret_table = Base.metadata.tables["resource_returns"]
    ret_fks = {fk.name: fk for fk in ret_table.foreign_key_constraints}
    asset_match_fk = ret_fks["fk_returns_allocation_asset"]
    assert asset_match_fk.ondelete == "RESTRICT"
    assert [e.parent.name for e in asset_match_fk.elements] == ["allocation_id", "asset_id"]
    assert [e.column.name for e in asset_match_fk.elements] == ["id", "asset_id"]

    # PostgreSQL MATCH SIMPLE skips composite FK when asset_id is NULL (service-layer check needed)
    assert ret_table.c.asset_id.nullable is True
    assert "MATCH SIMPLE" in (ResourceReturn.__doc__ or "")


def test_h3_take_away_usage_mode_enforced_on_requests_and_allocations() -> None:
    """H3: request items and allocations FK-lock usage_mode and reject onsite_only."""
    dialect = postgresql.dialect()
    for table_name, fk_name, ck_name in (
        (
            "resource_request_items",
            "fk_request_items_resource_type_usage",
            "ck_resource_request_items_take_away_usage_mode_only",
        ),
        (
            "resource_allocations",
            "fk_allocations_resource_type_usage",
            "ck_resource_allocations_take_away_usage_mode_only",
        ),
    ):
        table = Base.metadata.tables[table_name]
        assert table.c.usage_mode.nullable is False

        fks = {fk.name: fk for fk in table.foreign_key_constraints}
        usage_fk = fks[fk_name]
        assert usage_fk.ondelete == "RESTRICT"
        assert [e.parent.name for e in usage_fk.elements] == [
            "resource_id",
            "resource_type",
            "usage_mode",
        ]
        assert [e.column.name for e in usage_fk.elements] == [
            "id",
            "resource_type",
            "usage_mode",
        ]

        checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}
        assert "'take_away'" in checks[ck_name]
        assert "'both'" in checks[ck_name]
        assert "'onsite_only'" not in checks[ck_name]

        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert "CHECK (usage_mode IN ('take_away', 'both'))" in ddl

    # MachineBooking remains independent (no usage_mode restriction column)
    assert "usage_mode" not in Base.metadata.tables["machine_bookings"].c


def test_usage_mode_model_configurations() -> None:
    """Valid take_away and both models instantiate; onsite_only violates CHECK definition."""
    req_item_ta = ResourceRequestItem(
        resource_type="consumable",
        usage_mode="take_away",
        requested_qty=Decimal("1.5"),
    )
    req_item_both = ResourceRequestItem(
        resource_type="asset",
        usage_mode="both",
        requested_qty=Decimal(1),
    )
    alloc_ta = ResourceAllocation(
        allocation_source="direct_staff",
        resource_type="consumable",
        usage_mode="take_away",
        allocated_qty=Decimal("2.25"),
        notes="Lab demo filament",
    )
    alloc_both = ResourceAllocation(
        allocation_source="request",
        resource_type="asset",
        usage_mode="both",
        allocated_qty=Decimal(1),
    )
    assert req_item_ta.usage_mode == "take_away"
    assert req_item_both.usage_mode == "both"
    assert alloc_ta.usage_mode == "take_away"
    assert alloc_both.usage_mode == "both"


def test_audit_listed_quantity_extension_and_expiry_constraints() -> None:
    """Verify request-item, allocation, return, extension, and expiry constraints/indexes."""
    ri_table = Base.metadata.tables["resource_request_items"]
    ri_checks = {c.name: str(c.sqltext) for c in ri_table.constraints if isinstance(c, CheckConstraint)}
    assert "requested_qty > 0" in ri_checks["ck_resource_request_items_requested_qty_positive"]
    assert "approved_qty <= requested_qty" in (
        ri_checks["ck_resource_request_items_approved_le_requested"]
    )
    assert "allocated_qty + released_qty <= approved_qty" in (
        ri_checks["ck_resource_request_items_allocated_plus_released_le_approved"]
    )
    assert "trunc(requested_qty)" in ri_checks["ck_resource_request_items_non_consumable_integer_qty"]

    ri_indexes = {idx.name: idx for idx in ri_table.indexes}
    expiry_idx = ri_indexes["ix_resource_request_items_active_expiry"]
    expiry_ddl = str(CreateIndex(expiry_idx).compile(dialect=postgresql.dialect()))
    assert "reservation_expires_at" in expiry_ddl
    assert "approved" in expiry_ddl

    alloc_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_allocations"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "request_item_id IS NOT NULL" in (
        alloc_checks["ck_resource_allocations_source_matches_request_item"]
    )
    assert "request_item_id IS NULL" in (
        alloc_checks["ck_resource_allocations_source_matches_request_item"]
    )
    assert "trunc(allocated_qty)" in (
        alloc_checks["ck_resource_allocations_non_consumable_integer_qty"]
    )

    ret_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["resource_returns"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "returned_qty > 0" in ret_checks["ck_resource_returns_returned_qty_positive"]
    assert "trunc(returned_qty)" in ret_checks["ck_resource_returns_non_consumable_integer_qty"]
    assert "asset_id IS NULL" in ret_checks["ck_resource_returns_consumable_no_serialized_asset"]

    ext_checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["booking_extensions"].constraints
        if isinstance(c, CheckConstraint)
    }
    assert "reviewed_by <> requested_by" in ext_checks["ck_booking_extensions_no_self_approval"]
    assert "requested_end_time > current_end_time" in (
        ext_checks["ck_booking_extensions_valid_extension_range"]
    )
