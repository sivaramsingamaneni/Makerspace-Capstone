"""Isolated schema & DDL tests for the InventoryMovement ledger model."""

from decimal import Decimal

import app.models  # noqa: F401
from app.core.database import Base
from app.models import InventoryMovement
from app.models.inventory import MOVEMENT_TYPES
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable


def test_inventory_movement_registered_in_metadata() -> None:
    """inventory_movements table is registered on Base.metadata."""
    assert "inventory_movements" in Base.metadata.tables


def test_required_nullable_fields_and_append_only_timestamp() -> None:
    """PK is UUID, created_at is UTC-aware, no updated_at column exists."""
    table = Base.metadata.tables["inventory_movements"]
    pk_cols = list(table.primary_key.columns)
    assert len(pk_cols) == 1
    assert isinstance(pk_cols[0].type, PG_UUID)
    assert pk_cols[0].server_default is not None

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.type.timezone is True
    assert "updated_at" not in table.c

    for required in (
        "resource_id",
        "resource_type",
        "movement_type",
        "quantity",
        "actor_id",
        "reason",
        "on_hand_before",
        "on_hand_after",
        "reserved_before",
        "reserved_after",
        "allocated_before",
        "allocated_after",
        "unavailable_before",
        "unavailable_after",
    ):
        assert table.c[required].nullable is False

    for optional in ("asset_id", "reference_type", "reference_id", "idempotency_key"):
        assert table.c[optional].nullable is True


def test_movement_type_and_quantity_constraints() -> None:
    """CHECK constraints validate all movement types, positive qty, and snapshots."""
    table = Base.metadata.tables["inventory_movements"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}

    for movement_type in MOVEMENT_TYPES:
        assert f"'{movement_type}'" in checks["ck_inventory_movements_valid_movement_type"]

    assert "quantity > 0" in checks["ck_inventory_movements_quantity_positive"]
    consumable_mv_ck = checks["ck_inventory_movements_consumable_movement_requires_consumable_type"]
    assert "'consumable_issue'" in consumable_mv_ck
    assert "'consumable_adjustment'" in consumable_mv_ck
    assert "resource_type = 'consumable'" in consumable_mv_ck
    for other_type in (
        "stock_receipt",
        "pool_reservation",
        "reservation_release",
        "checkout_allocation",
        "physical_return",
        "damage_mark_unavailable",
        "maintenance_start",
        "maintenance_complete",
        "loss_write_off",
        "retirement_disposal",
        "admin_correction",
    ):
        assert f"'{other_type}'" not in consumable_mv_ck

    assert "asset_id IS NULL OR quantity = 1" in (
        checks["ck_inventory_movements_serialized_asset_qty_one"]
    )
    assert "asset_id IS NULL" in checks["ck_inventory_movements_consumable_no_serialized_asset"]
    assert "on_hand_before >= 0 AND on_hand_after >= 0" in (
        checks["ck_inventory_movements_on_hand_non_negative"]
    )
    assert "reserved_before >= 0 AND reserved_after >= 0" in (
        checks["ck_inventory_movements_reserved_non_negative"]
    )
    assert "allocated_before >= 0 AND allocated_after >= 0" in (
        checks["ck_inventory_movements_allocated_non_negative"]
    )
    assert "unavailable_before >= 0 AND unavailable_after >= 0" in (
        checks["ck_inventory_movements_unavailable_non_negative"]
    )
    assert "reserved_before + unavailable_before <= on_hand_before" in (
        checks["ck_inventory_movements_snapshot_reserved_plus_unavailable_le_on_hand"]
    )
    assert "on_hand_after <> on_hand_before" in (
        checks["ck_inventory_movements_at_least_one_counter_changed"]
    )

    int_ck = checks["ck_inventory_movements_non_consumable_integer_qty"]
    for col in (
        "quantity",
        "on_hand_before",
        "on_hand_after",
        "reserved_before",
        "reserved_after",
        "allocated_before",
        "allocated_after",
        "unavailable_before",
        "unavailable_after",
    ):
        assert f"{col} = trunc({col})" in int_ck

    assert "length(btrim(reason)) > 0" in checks["ck_inventory_movements_reason_non_empty"]
    assert "(reference_type IS NULL) = (reference_id IS NULL)" in (
        checks["ck_inventory_movements_reference_pair_consistency"]
    )


def test_foreign_keys_preserve_history_and_enforce_resource_asset_consistency() -> None:
    """Composite FKs tie resource/type and asset/resource with RESTRICT only."""
    table = Base.metadata.tables["inventory_movements"]
    fks = {fk.name: fk for fk in table.foreign_key_constraints}

    for fk in fks.values():
        assert fk.ondelete == "RESTRICT"

    res_fk = fks["fk_inventory_movements_resource_type"]
    assert [e.parent.name for e in res_fk.elements] == ["resource_id", "resource_type"]
    assert [e.column.name for e in res_fk.elements] == ["id", "resource_type"]

    asset_fk = fks["fk_inventory_movements_asset_resource"]
    assert [e.parent.name for e in asset_fk.elements] == ["asset_id", "resource_id"]
    assert [e.column.name for e in asset_fk.elements] == ["id", "resource_id"]

    actor_fks = [fk for fk in table.foreign_keys if fk.parent.name == "actor_id"]
    assert len(actor_fks) == 1
    assert actor_fks[0].target_fullname == "users.id"
    assert actor_fks[0].ondelete == "RESTRICT"


def test_idempotency_uniqueness_indexes_and_postgresql_ddl() -> None:
    """idempotency_key is unique, indexes compile, and table DDL compiles for PostgreSQL."""
    table = Base.metadata.tables["inventory_movements"]
    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["idempotency_key"] in uqs

    dialect = postgresql.dialect()
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "CREATE TABLE inventory_movements" in ddl

    for idx in table.indexes:
        idx_ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert "CREATE INDEX" in idx_ddl


def test_consumable_and_serialized_asset_movement_instantiation() -> None:
    """Both aggregate consumable and serialized asset ledger entries instantiate cleanly."""
    consumable_move = InventoryMovement(
        resource_type="consumable",
        asset_id=None,
        movement_type="consumable_issue",
        quantity=Decimal("0.750"),
        on_hand_before=Decimal("10.000"),
        on_hand_after=Decimal("9.250"),
        reserved_before=Decimal("0.750"),
        reserved_after=Decimal("0.000"),
        allocated_before=Decimal("0.000"),
        allocated_after=Decimal("0.000"),
        unavailable_before=Decimal("0.000"),
        unavailable_after=Decimal("0.000"),
        reason="PLA filament issued for student prototype",
        reference_type="resource_allocation",
    )
    asset_move = InventoryMovement(
        resource_type="asset",
        movement_type="checkout_allocation",
        quantity=Decimal(1),
        on_hand_before=Decimal(2),
        on_hand_after=Decimal(1),
        reserved_before=Decimal(1),
        reserved_after=Decimal(0),
        allocated_before=Decimal(0),
        allocated_after=Decimal(1),
        unavailable_before=Decimal(0),
        unavailable_after=Decimal(0),
        reason="Checked out oscilloscope unit OSC-001",
        reference_type="resource_allocation",
    )
    assert consumable_move.asset_id is None
    assert consumable_move.quantity == Decimal("0.750")
    assert asset_move.quantity == Decimal(1)
