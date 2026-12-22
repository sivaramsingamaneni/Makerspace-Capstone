"""Isolated schema & metadata tests for Category, Resource, and ResourceAsset models."""

from decimal import Decimal

import app.models  # noqa: F401
from app.core.database import Base
from app.models import Category, Resource, ResourceAsset
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateTable

CATALOG_TABLES = {"categories", "resources", "resource_assets"}


def test_catalog_models_registered_in_metadata() -> None:
    """All 3 catalog tables are registered on Base.metadata."""
    assert CATALOG_TABLES.issubset(Base.metadata.tables.keys())


def test_catalog_uuid_pks_and_utc_timestamps() -> None:
    """Catalog tables use UUID PKs and UTC-aware created_at/updated_at timestamps."""
    for table_name in CATALOG_TABLES:
        table = Base.metadata.tables[table_name]
        pk_cols = list(table.primary_key.columns)
        assert len(pk_cols) == 1
        assert pk_cols[0].name == "id"
        assert isinstance(pk_cols[0].type, PG_UUID)
        assert pk_cols[0].server_default is not None
        assert isinstance(table.c.created_at.type, DateTime)
        assert table.c.created_at.type.timezone is True
        assert isinstance(table.c.updated_at.type, DateTime)
        assert table.c.updated_at.type.timezone is True


def test_resource_constraints_and_consumable_rules() -> None:
    """Resource enforces type, usage mode, non-negative/integer qty, and consumable rules."""
    resources = Base.metadata.tables["resources"]
    checks = {
        c.name: str(c.sqltext) for c in resources.constraints if isinstance(c, CheckConstraint)
    }

    assert "asset" in checks["ck_resources_valid_resource_type"]
    assert "reusable_tool" in checks["ck_resources_valid_resource_type"]
    assert "consumable" in checks["ck_resources_valid_resource_type"]

    assert "take_away" in checks["ck_resources_valid_usage_mode"]
    assert "onsite_only" in checks["ck_resources_valid_usage_mode"]
    assert "both" in checks["ck_resources_valid_usage_mode"]

    assert "on_hand_qty >= 0" in checks["ck_resources_on_hand_qty_non_negative"]
    assert "reserved_qty >= 0" in checks["ck_resources_reserved_qty_non_negative"]
    assert "allocated_qty >= 0" in checks["ck_resources_allocated_qty_non_negative"]
    assert "unavailable_qty >= 0" in checks["ck_resources_unavailable_qty_non_negative"]
    assert "reserved_qty + unavailable_qty <= on_hand_qty" in (
        checks["ck_resources_reserved_plus_unavailable_le_on_hand"]
    )
    assert "usage_mode = 'take_away'" in checks["ck_resources_consumable_take_away_only"]
    assert "trunc(on_hand_qty)" in checks["ck_resources_non_consumable_integer_qty"]


def test_sku_serial_and_composite_unique_constraints() -> None:
    """SKU, asset_tag, serial_number, and composite unique keys are defined."""
    resources = Base.metadata.tables["resources"]
    res_uqs = {
        c.name: [col.name for col in c.columns]
        for c in resources.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ["sku"] in res_uqs.values()
    assert res_uqs["uq_resources_id_resource_type"] == ["id", "resource_type"]
    assert res_uqs["uq_resources_id_type_usage"] == ["id", "resource_type", "usage_mode"]

    assets = Base.metadata.tables["resource_assets"]
    asset_uqs = {
        c.name: [col.name for col in c.columns]
        for c in assets.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ["asset_tag"] in asset_uqs.values()
    assert ["serial_number"] in asset_uqs.values()
    assert asset_uqs["uq_resource_assets_id_resource_id"] == ["id", "resource_id"]


def test_resource_asset_constraints_and_composite_fk() -> None:
    """ResourceAsset enforces type/usage_mode via 3-col FK, booking rules, and duration check."""
    assets = Base.metadata.tables["resource_assets"]
    checks = {c.name: str(c.sqltext) for c in assets.constraints if isinstance(c, CheckConstraint)}

    assert "asset" in checks["ck_resource_assets_serialized_resource_type_only"]
    assert "reusable_tool" in checks["ck_resource_assets_serialized_resource_type_only"]
    assert "consumable" not in checks["ck_resource_assets_serialized_resource_type_only"]

    bookable_ck = checks["ck_resource_assets_bookable_requires_onsite_usage_mode"]
    assert "NOT is_bookable" in bookable_ck
    assert "'onsite_only'" in bookable_ck
    assert "'both'" in bookable_ck
    assert "'take_away'" not in bookable_ck

    duration_ck = checks["ck_resource_assets_non_bookable_no_max_duration"]
    assert "is_bookable OR max_booking_duration_minutes IS NULL" in duration_ck

    for status in ("available", "reserved", "allocated", "maintenance", "damaged", "lost", "retired"):
        assert f"'{status}'" in checks["ck_resource_assets_valid_status"]

    assert "max_booking_duration_minutes > 0" in (
        checks["ck_resource_assets_positive_max_booking_duration"]
    )

    fks = {fk.name: fk for fk in assets.foreign_key_constraints}
    comp_fk = fks["fk_resource_assets_resource_id_type_usage_resources"]
    assert comp_fk.ondelete == "RESTRICT"
    assert [elem.parent.name for elem in comp_fk.elements] == [
        "resource_id",
        "resource_type",
        "usage_mode",
    ]
    assert [elem.column.name for elem in comp_fk.elements] == [
        "id",
        "resource_type",
        "usage_mode",
    ]

    ddl = str(CreateTable(assets).compile(dialect=postgresql.dialect()))
    assert "CHECK (NOT is_bookable OR usage_mode IN ('onsite_only', 'both'))" in ddl
    assert "CHECK (is_bookable OR max_booking_duration_minutes IS NULL)" in ddl


def test_category_fk_restrict_and_relationships() -> None:
    """Category -> Resource and Resource -> ResourceAsset relationships work in memory."""
    categories = Base.metadata.tables["categories"]
    cat_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in categories.foreign_keys}
    assert cat_fks["parent_id"] == ("categories.id", "RESTRICT")

    resources = Base.metadata.tables["resources"]
    res_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in resources.foreign_keys}
    assert res_fks["category_id"] == ("categories.id", "RESTRICT")

    category = Category(name="3D Printers", slug="3d-printers")
    printer_resource = Resource(
        category=category,
        sku="PRN-BAMBU-X1C",
        name="Bambu Lab X1C",
        resource_type="asset",
        usage_mode="onsite_only",
        on_hand_qty=Decimal(2),
    )
    printer_unit = ResourceAsset(
        resource=printer_resource,
        resource_type="asset",
        usage_mode="onsite_only",
        asset_tag="3DP-001",
        serial_number="SN-X1C-001",
        is_bookable=True,
        max_booking_duration_minutes=180,
    )
    hybrid_resource = Resource(
        category=category,
        sku="OSC-RIGOL-1054",
        name="Rigol Oscilloscope",
        resource_type="asset",
        usage_mode="both",
        on_hand_qty=Decimal(1),
    )
    hybrid_unit = ResourceAsset(
        resource=hybrid_resource,
        resource_type="asset",
        usage_mode="both",
        asset_tag="OSC-001",
        is_bookable=True,
        max_booking_duration_minutes=120,
    )
    non_bookable_unit = ResourceAsset(
        resource=hybrid_resource,
        resource_type="asset",
        usage_mode="both",
        asset_tag="OSC-002",
        is_bookable=False,
        max_booking_duration_minutes=None,
    )

    assert printer_resource in category.resources
    assert printer_unit in printer_resource.assets
    assert hybrid_unit in hybrid_resource.assets
    assert non_bookable_unit in hybrid_resource.assets


def test_catalog_naming_convention_and_postgresql_ddl() -> None:
    """All catalog constraints follow the naming convention and compile for PostgreSQL."""
    dialect = postgresql.dialect()
    for table_name in CATALOG_TABLES:
        table = Base.metadata.tables[table_name]
        assert table.primary_key.name == f"pk_{table_name}"
        for fk in table.foreign_key_constraints:
            assert fk.name is not None
            assert fk.name.startswith(f"fk_{table_name}_")
        for uq in (c for c in table.constraints if isinstance(c, UniqueConstraint)):
            assert uq.name is not None
            assert uq.name.startswith(f"uq_{table_name}_")
        for ck in (c for c in table.constraints if isinstance(c, CheckConstraint)):
            assert ck.name is not None
            assert ck.name.startswith(f"ck_{table_name}_")

        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table_name}" in ddl
