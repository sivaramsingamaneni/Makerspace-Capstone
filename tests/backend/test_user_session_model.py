"""Unit & metadata tests for the UserSession model (Phase 7.4.1.2)."""

import app.models  # noqa: F401
from app.core.database import Base
from app.models import UserSession
from app.services.references import ENTITY_MODEL_REGISTRY
from sqlalchemy import CHAR, CheckConstraint, DateTime, String, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable


def test_user_session_registered_and_exported() -> None:
    """UserSession is registered on Base.metadata and in ENTITY_MODEL_REGISTRY."""
    assert "user_sessions" in Base.metadata.tables
    assert ENTITY_MODEL_REGISTRY.get("user_session") is UserSession


def test_user_session_columns_types_and_fk() -> None:
    """Verify UUID PK, CHAR(64) hash columns, UTC timestamps, lengths, and RESTRICT FK."""
    table = Base.metadata.tables["user_sessions"]
    pk_cols = list(table.primary_key.columns)
    assert len(pk_cols) == 1
    assert isinstance(pk_cols[0].type, PG_UUID)
    assert pk_cols[0].server_default is not None

    assert isinstance(table.c.token_hash.type, CHAR)
    assert table.c.token_hash.type.length == 64
    assert table.c.token_hash.nullable is False

    assert isinstance(table.c.csrf_token_hash.type, CHAR)
    assert table.c.csrf_token_hash.type.length == 64
    assert table.c.csrf_token_hash.nullable is False

    for ts_col in (
        "created_at",
        "last_activity_at",
        "idle_expires_at",
        "absolute_expires_at",
        "revoked_at",
    ):
        assert isinstance(table.c[ts_col].type, DateTime)
        assert table.c[ts_col].type.timezone is True

    assert table.c.revoked_at.nullable is True
    assert isinstance(table.c.revoked_reason.type, String)
    assert table.c.revoked_reason.type.length == 50
    assert isinstance(table.c.user_agent.type, String)
    assert table.c.user_agent.type.length == 255
    assert isinstance(table.c.ip_address.type, String)
    assert table.c.ip_address.type.length == 64

    fks = list(table.foreign_keys)
    assert len(fks) == 1
    assert fks[0].parent.name == "user_id"
    assert fks[0].target_fullname == "users.id"
    assert fks[0].ondelete == "RESTRICT"


def test_user_session_constraints_unique_and_partial_indexes() -> None:
    """Verify CHECKs, unique token_hash, and active-session partial indexes."""
    table = Base.metadata.tables["user_sessions"]
    checks = {c.name: str(c.sqltext) for c in table.constraints if isinstance(c, CheckConstraint)}

    expected_checks = {
        "ck_user_sessions_token_hash_hex64",
        "ck_user_sessions_csrf_token_hash_hex64",
        "ck_user_sessions_idle_after_created",
        "ck_user_sessions_absolute_after_created",
        "ck_user_sessions_idle_within_absolute",
        "ck_user_sessions_last_activity_after_created",
        "ck_user_sessions_revoked_after_created",
        "ck_user_sessions_revoked_reason_consistency",
    }
    assert expected_checks.issubset(checks.keys())

    uqs = [
        [col.name for col in c.columns]
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ["token_hash"] in uqs

    dialect = postgresql.dialect()
    ddl = str(CreateTable(table).compile(dialect=dialect))
    assert "CREATE TABLE user_sessions" in ddl

    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_user_sessions_user_active",
        "ix_user_sessions_expiry_sweep",
    }
    for idx in indexes.values():
        idx_ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert "revoked_at IS NULL" in idx_ddl
