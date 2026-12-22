"""Isolated metadata & DDL tests for the AuditLog model."""

import app.models  # noqa: F401
from app.core.database import Base
from app.models import AuditLog
from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable


def test_audit_log_registered_in_metadata() -> None:
    """audit_logs table is registered on Base.metadata."""
    assert "audit_logs" in Base.metadata.tables


def test_audit_log_columns_types_fk_and_append_only() -> None:
    """Verify UUID PK, JSONB columns, metadata_ mapping, RESTRICT FK, and no updated_at."""
    table = Base.metadata.tables["audit_logs"]
    pk_cols = list(table.primary_key.columns)
    assert len(pk_cols) == 1
    assert isinstance(pk_cols[0].type, PG_UUID)
    assert pk_cols[0].server_default is not None

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    assert "updated_at" not in table.c

    assert isinstance(table.c.before_data.type, JSONB)
    assert isinstance(table.c.after_data.type, JSONB)
    assert isinstance(table.c.metadata.type, JSONB)
    assert table.c.before_data.nullable is True
    assert table.c.after_data.nullable is True
    assert table.c.metadata.nullable is False
    assert AuditLog.metadata_.property.columns[0].name == "metadata"

    fks = list(table.foreign_keys)
    assert len(fks) == 1
    assert fks[0].parent.name == "actor_id"
    assert fks[0].target_fullname == "users.id"
    assert fks[0].ondelete == "RESTRICT"

    for optional in ("entity_id", "before_data", "after_data", "reason", "correlation_id", "idempotency_key"):
        assert table.c[optional].nullable is True


def test_audit_log_constraints_unique_and_indexes() -> None:
    """Verify CHECK constraints, idempotency uniqueness, and partial/regular indexes."""
    table = Base.metadata.tables["audit_logs"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}

    assert "length(btrim(action)) > 0" in checks["ck_audit_logs_action_non_empty"]
    assert "length(btrim(entity_type)) > 0" in checks["ck_audit_logs_entity_type_non_empty"]

    json_ck = checks["ck_audit_logs_json_objects_only"]
    assert "before_data IS NULL OR jsonb_typeof(before_data) = 'object'" in json_ck
    assert "after_data IS NULL OR jsonb_typeof(after_data) = 'object'" in json_ck
    assert "jsonb_typeof(metadata) = 'object'" in json_ck

    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["idempotency_key"] in uqs

    dialect = postgresql.dialect()
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "CREATE TABLE audit_logs" in ddl

    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_audit_logs_entity_created",
        "ix_audit_logs_actor_created",
        "ix_audit_logs_action_created",
        "ix_audit_logs_correlation_id",
    }
    entity_ddl = str(CreateIndex(indexes["ix_audit_logs_entity_created"]).compile(dialect=dialect))
    assert "entity_id IS NOT NULL" in entity_ddl
    corr_ddl = str(CreateIndex(indexes["ix_audit_logs_correlation_id"]).compile(dialect=dialect))
    assert "correlation_id IS NOT NULL" in corr_ddl

    entry = AuditLog(
        action="request.approved",
        entity_type="resource_request",
        metadata_={"source": "unit_test"},
    )
    assert entry.metadata_ == {"source": "unit_test"}
