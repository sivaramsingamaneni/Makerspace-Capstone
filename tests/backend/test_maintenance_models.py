"""Isolated metadata & DDL tests for DamageReport and MaintenanceRecord models."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import app.models  # noqa: F401
from app.core.database import Base
from app.models import DamageReport, MaintenanceRecord
from app.models.maintenance import (
    DAMAGE_SEVERITIES,
    DAMAGE_STATUSES,
    INSPECTION_OUTCOMES,
    MAINTENANCE_STATUSES,
    MAINTENANCE_TYPES,
)
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable

MAINTENANCE_TABLES = {"damage_reports", "maintenance_records"}


def test_maintenance_models_registered_in_metadata() -> None:
    """damage_reports and maintenance_records are registered on Base.metadata."""
    assert MAINTENANCE_TABLES.issubset(Base.metadata.tables.keys())


def test_required_columns_uuid_pks_and_utc_timestamps() -> None:
    """Both tables use UUID PKs and UTC-aware timestamp columns."""
    for table_name in MAINTENANCE_TABLES:
        table = Base.metadata.tables[table_name]
        pk_cols = list(table.primary_key.columns)
        assert len(pk_cols) == 1
        assert isinstance(pk_cols[0].type, PG_UUID)
        assert pk_cols[0].server_default is not None
        assert isinstance(table.c.updated_at.type, DateTime)
        assert table.c.updated_at.type.timezone is True

    dr = Base.metadata.tables["damage_reports"]
    for col in ("reported_at", "resolved_at"):
        assert isinstance(dr.c[col].type, DateTime)
        assert dr.c[col].type.timezone is True
    assert dr.c.reported_by.nullable is False
    assert dr.c.resolved_by.nullable is True

    mr = Base.metadata.tables["maintenance_records"]
    for col in (
        "scheduled_start",
        "scheduled_end",
        "actual_start",
        "actual_end",
        "inspected_at",
        "created_at",
    ):
        assert isinstance(mr.c[col].type, DateTime)
        assert mr.c[col].type.timezone is True
    assert mr.c.created_by.nullable is False
    assert mr.c.assigned_to.nullable is True
    assert mr.c.inspected_by.nullable is True


def test_foreign_keys_restrict_and_enforce_composite_asset_consistency() -> None:
    """All FKs use RESTRICT (no cascading deletes) and lock asset to resource."""
    for table_name in MAINTENANCE_TABLES:
        table = Base.metadata.tables[table_name]
        fks = {fk.name: fk for fk in table.foreign_key_constraints}
        for fk in fks.values():
            assert fk.ondelete == "RESTRICT"

        res_fk = fks[f"fk_{table_name}_resource_type"]
        assert [e.parent.name for e in res_fk.elements] == ["resource_id", "resource_type"]
        assert [e.column.name for e in res_fk.elements] == ["id", "resource_type"]

        asset_fk = fks[f"fk_{table_name}_asset_resource"]
        assert [e.parent.name for e in asset_fk.elements] == ["asset_id", "resource_id"]
        assert [e.column.name for e in asset_fk.elements] == ["id", "resource_id"]

    # H1: DamageReport allocation/return composite FKs and referenced unique keys
    alloc_uqs = {
        c.name: [col.name for col in c.columns]
        for c in Base.metadata.tables["resource_allocations"].constraints
        if isinstance(c, UniqueConstraint)
    }
    assert alloc_uqs["uq_allocations_id_res_type"] == ["id", "resource_id", "resource_type"]

    ret_uqs = {
        c.name: [col.name for col in c.columns]
        for c in Base.metadata.tables["resource_returns"].constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ret_uqs["uq_returns_id_res_type"] == ["id", "resource_id", "resource_type"]

    dr_table = Base.metadata.tables["damage_reports"]
    dr_fks = {fk.name: fk for fk in dr_table.foreign_key_constraints}
    assert [e.parent.name for e in dr_fks["fk_damage_reports_allocation_res_type"].elements] == [
        "allocation_id",
        "resource_id",
        "resource_type",
    ]
    assert [e.parent.name for e in dr_fks["fk_damage_reports_return_res_type"].elements] == [
        "return_id",
        "resource_id",
        "resource_type",
    ]
    assert dr_table.c.allocation_id.nullable is True
    assert dr_table.c.return_id.nullable is True
    assert "asset_id" in (DamageReport.__doc__ or "")

    # M2: MaintenanceRecord damage_report composite FK and DamageReport unique key
    dr_uqs = {
        c.name: [col.name for col in c.columns]
        for c in dr_table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert dr_uqs["uq_damage_reports_id_res_type"] == ["id", "resource_id", "resource_type"]

    mr_table = Base.metadata.tables["maintenance_records"]
    mr_fks = {fk.name: fk for fk in mr_table.foreign_key_constraints}
    assert [
        e.parent.name for e in mr_fks["fk_maintenance_records_damage_report_res_type"].elements
    ] == ["damage_report_id", "resource_id", "resource_type"]
    assert mr_table.c.damage_report_id.nullable is True


def test_damage_report_constraints() -> None:
    """DamageReport validates severity, status, quantities, and resolution requirements."""
    checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["damage_reports"].constraints
        if isinstance(c, CheckConstraint)
    }
    for severity in DAMAGE_SEVERITIES:
        assert f"'{severity}'" in checks["ck_damage_reports_valid_severity"]
    for status in DAMAGE_STATUSES:
        assert f"'{status}'" in checks["ck_damage_reports_valid_status"]

    assert "quantity_affected > 0" in checks["ck_damage_reports_quantity_affected_positive"]
    assert "asset_id IS NULL OR quantity_affected = 1" in (
        checks["ck_damage_reports_serialized_asset_qty_one"]
    )
    assert "asset_id IS NULL" in checks["ck_damage_reports_consumable_no_serialized_asset"]
    assert "trunc(quantity_affected)" in checks["ck_damage_reports_non_consumable_integer_qty"]
    assert "length(btrim(description)) > 0" in checks["ck_damage_reports_description_non_empty"]
    assert "resolved_at IS NOT NULL" in checks["ck_damage_reports_resolved_requires_details"]
    assert "resolved_by IS NOT NULL" in checks["ck_damage_reports_resolved_requires_details"]
    assert "resolution_notes IS NOT NULL" in checks["ck_damage_reports_resolved_requires_details"]
    assert "resolved_at >= reported_at" in checks["ck_damage_reports_resolved_after_reported"]


def test_maintenance_constraints_timestamps_and_inspection_requirements() -> None:
    """MaintenanceRecord validates statuses, time ranges, completion, and inspection rules."""
    checks = {
        c.name: str(c.sqltext)
        for c in Base.metadata.tables["maintenance_records"].constraints
        if isinstance(c, CheckConstraint)
    }
    for m_type in MAINTENANCE_TYPES:
        assert f"'{m_type}'" in checks["ck_maintenance_records_valid_maintenance_type"]
    for status in MAINTENANCE_STATUSES:
        assert f"'{status}'" in checks["ck_maintenance_records_valid_status"]
    for outcome in INSPECTION_OUTCOMES:
        assert f"'{outcome}'" in checks["ck_maintenance_records_valid_inspection_outcome"]

    assert "scheduled_end > scheduled_start" in (
        checks["ck_maintenance_records_valid_scheduled_window"]
    )
    assert "actual_end >= actual_start" in checks["ck_maintenance_records_valid_actual_window"]
    assert "scheduled_start IS NOT NULL AND scheduled_end IS NOT NULL" in (
        checks["ck_maintenance_records_active_asset_maintenance_requires_schedule"]
    )

    completed_ck = checks["ck_maintenance_records_completed_requires_details"]
    for token in (
        "actual_start IS NOT NULL",
        "actual_end IS NOT NULL",
        "completion_notes IS NOT NULL",
        "inspection_outcome IS NOT NULL",
        "inspected_by IS NOT NULL",
        "inspected_at IS NOT NULL",
    ):
        assert token in completed_ck

    assert "asset_id IS NULL OR quantity_affected = 1" in (
        checks["ck_maintenance_records_serialized_asset_qty_one"]
    )
    assert "length(btrim(description)) > 0" in checks["ck_maintenance_records_description_non_empty"]
    assert "inspection_outcome IS NULL AND inspected_by IS NULL AND inspected_at IS NULL" in (
        checks["ck_maintenance_records_inspection_details_consistent"]
    )
    assert "inspected_at IS NULL OR actual_end IS NULL OR inspected_at >= actual_end" in (
        checks["ck_maintenance_records_inspection_after_actual_end"]
    )


def test_indexes_ddl_compilation_and_relationship_wiring() -> None:
    """PostgreSQL DDL and indexes compile cleanly and ORM relationships wire up."""
    dialect = postgresql.dialect()
    for table_name in MAINTENANCE_TABLES:
        table = Base.metadata.tables[table_name]
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table_name}" in ddl
        for idx in table.indexes:
            idx_ddl = str(CreateIndex(idx).compile(dialect=dialect))
            assert "CREATE INDEX" in idx_ddl

    now = datetime.now(UTC)
    report = DamageReport(
        resource_type="asset",
        severity="high",
        description="Extruder thermistor fault",
        quantity_affected=Decimal(1),
    )
    record = MaintenanceRecord(
        damage_report=report,
        resource_type="asset",
        maintenance_type="corrective",
        status="planned",
        description="Replace thermistor and run thermal test",
        quantity_affected=Decimal(1),
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=2),
    )
    assert record in report.maintenance_records
