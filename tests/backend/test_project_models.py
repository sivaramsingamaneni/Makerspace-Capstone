"""Isolated metadata & DDL tests for Project, ProjectMember, and ProjectResource models."""

from decimal import Decimal

import app.models  # noqa: F401
from app.core.database import Base
from app.models import Project, ProjectMember, ProjectResource, ResourceAllocation
from app.models.projects import PROJECT_MEMBER_ROLES, PROJECT_STATUSES
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable

PROJECT_TABLES = {"projects", "project_members", "project_resources"}


def test_project_models_registered_in_metadata() -> None:
    """All 3 project tables are registered on Base.metadata."""
    assert PROJECT_TABLES.issubset(Base.metadata.tables.keys())


def test_project_fields_defaults_timestamps_and_checks() -> None:
    """Project defines UUID PK, unique code, dates, UTC timestamps, and lifecycle CHECKs."""
    table = Base.metadata.tables["projects"]
    pk_cols = list(table.primary_key.columns)
    assert len(pk_cols) == 1
    assert isinstance(pk_cols[0].type, PG_UUID)
    assert pk_cols[0].server_default is not None

    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["code"] in uqs

    assert isinstance(table.c.start_date.type, Date)
    assert isinstance(table.c.target_end_date.type, Date)
    for ts_col in ("completed_at", "cancelled_at", "created_at", "updated_at"):
        assert isinstance(table.c[ts_col].type, DateTime)
        assert table.c[ts_col].type.timezone is True

    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "length(btrim(code)) > 0" in checks["ck_projects_code_non_empty"]
    assert "length(btrim(title)) > 0" in checks["ck_projects_title_non_empty"]
    for status in PROJECT_STATUSES:
        assert f"'{status}'" in checks["ck_projects_valid_status"]
    assert "target_end_date IS NULL OR start_date IS NULL OR target_end_date >= start_date" in (
        checks["ck_projects_valid_date_range"]
    )
    assert "status <> 'completed' OR completed_at IS NOT NULL" in (
        checks["ck_projects_completed_requires_timestamp"]
    )
    assert "status <> 'cancelled' OR cancelled_at IS NOT NULL" in (
        checks["ck_projects_cancelled_requires_timestamp"]
    )
    assert "NOT (completed_at IS NOT NULL AND cancelled_at IS NOT NULL)" in (
        checks["ck_projects_terminal_timestamps_mutually_exclusive"]
    )

    ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "CHECK (length(btrim(code)) > 0)" in ddl
    assert "CHECK (NOT (completed_at IS NOT NULL AND cancelled_at IS NOT NULL))" in ddl

    indexes = {idx.name: idx for idx in table.indexes}
    assert {"ix_projects_lead_status", "ix_projects_status_created_at"}.issubset(indexes.keys())


def test_project_member_constraints_and_partial_unique_indexes() -> None:
    """ProjectMember enforces role, active/left consistency, and single active lead."""
    table = Base.metadata.tables["project_members"]
    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False
    assert isinstance(table.c.joined_at.type, DateTime)
    assert table.c.joined_at.type.timezone is True
    assert isinstance(table.c.left_at.type, DateTime)
    assert table.c.left_at.type.timezone is True

    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}
    for role in PROJECT_MEMBER_ROLES:
        assert f"'{role}'" in checks["ck_project_members_valid_role"]
    assert "is_active = TRUE AND left_at IS NULL" in (
        checks["ck_project_members_active_state_consistency"]
    )
    assert "is_active = FALSE AND left_at IS NOT NULL" in (
        checks["ck_project_members_active_state_consistency"]
    )
    assert "left_at IS NULL OR left_at >= joined_at" in checks["ck_project_members_left_after_joined"]

    dialect = postgresql.dialect()
    indexes = {idx.name: idx for idx in table.indexes}
    assert indexes["uq_project_members_active_user"].unique is True
    assert "is_active = true" in str(
        CreateIndex(indexes["uq_project_members_active_user"]).compile(dialect=dialect)
    )
    assert indexes["uq_project_members_active_lead"].unique is True
    lead_ddl = str(CreateIndex(indexes["uq_project_members_active_lead"]).compile(dialect=dialect))
    assert "role = 'lead'" in lead_ddl
    assert "is_active = true" in lead_ddl
    assert "ix_project_members_user_active" in indexes


def test_project_resource_composite_fk_qty_and_no_duplicate_counters() -> None:
    """ProjectResource tracks planned_qty only with composite FK and integer rule."""
    table = Base.metadata.tables["project_resources"]
    for forbidden in ("on_hand_qty", "reserved_qty", "allocated_qty", "unavailable_qty", "used_qty"):
        assert forbidden not in table.c

    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["project_id", "resource_id"] in uqs

    fks = {fk.name: fk for fk in table.foreign_key_constraints}
    res_fk = fks["fk_project_resources_resource_type"]
    assert res_fk.ondelete == "RESTRICT"
    assert [e.parent.name for e in res_fk.elements] == ["resource_id", "resource_type"]
    assert [e.column.name for e in res_fk.elements] == ["id", "resource_type"]

    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "planned_qty > 0" in checks["ck_project_resources_planned_qty_positive"]
    assert "planned_qty = trunc(planned_qty)" in (
        checks["ck_project_resources_non_consumable_integer_qty"]
    )
    assert "ix_project_resources_resource_id" in {idx.name for idx in table.indexes}


def test_project_id_links_and_exclusions_on_workflow_tables() -> None:
    """Only requests, allocations, and bookings carry nullable RESTRICT project_id FKs."""
    for table_name, index_name in (
        ("resource_requests", "ix_resource_requests_project_id"),
        ("resource_allocations", "ix_resource_allocations_project_id"),
        ("machine_bookings", "ix_machine_bookings_project_id"),
    ):
        table = Base.metadata.tables[table_name]
        assert "project_id" in table.c
        assert table.c.project_id.nullable is True
        proj_fks = [fk for fk in table.foreign_keys if fk.parent.name == "project_id"]
        assert len(proj_fks) == 1
        assert proj_fks[0].target_fullname == "projects.id"
        assert proj_fks[0].ondelete == "RESTRICT"
        assert index_name in {idx.name for idx in table.indexes}

    for excluded in ("resource_request_items", "resource_returns", "inventory_movements"):
        assert "project_id" not in Base.metadata.tables[excluded].c

    assert "allocation.project_id == resource_request.project_id" in (
        ResourceAllocation.__doc__ or ""
    )


def test_all_project_fks_restrict_ddl_compiles_and_relationships_wire_up() -> None:
    """All project FKs use RESTRICT, DDL compiles for PostgreSQL, and relationships wire."""
    dialect = postgresql.dialect()
    for table_name in PROJECT_TABLES:
        table = Base.metadata.tables[table_name]
        for fk in table.foreign_key_constraints:
            assert fk.ondelete == "RESTRICT"
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table_name}" in ddl

    project = Project(code="PRJ-2026-001", title="Autonomous Rover")
    member = ProjectMember(project=project, role="lead")
    planned = ProjectResource(
        project=project,
        resource_type="consumable",
        planned_qty=Decimal("2.500"),
    )
    assert member in project.members
    assert planned in project.planned_resources
