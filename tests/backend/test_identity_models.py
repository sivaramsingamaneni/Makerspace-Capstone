"""Isolated schema & metadata tests for Identity and RBAC SQLAlchemy models."""

import app.models  # noqa: F401
from app.core.database import Base
from app.models import Permission, Role, RolePermission, User, UserRole
from sqlalchemy import DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.schema import CreateIndex, CreateTable

EXPECTED_TABLES = {"roles", "permissions", "role_permissions", "users", "user_roles"}


def test_identity_models_registered_in_metadata() -> None:
    """All 5 identity/RBAC tables are registered on Base.metadata."""
    assert EXPECTED_TABLES.issubset(Base.metadata.tables.keys())


def test_uuid_primary_keys_and_utc_timestamps() -> None:
    """Entity tables use UUID PKs and timezone-aware timestamp columns."""
    for table_name in ("roles", "permissions", "users"):
        table = Base.metadata.tables[table_name]
        pk_cols = list(table.primary_key.columns)
        assert len(pk_cols) == 1
        assert pk_cols[0].name == "id"
        assert isinstance(pk_cols[0].type, PG_UUID)
        assert pk_cols[0].server_default is not None
        assert isinstance(table.c.created_at.type, DateTime)
        assert table.c.created_at.type.timezone is True

    users = Base.metadata.tables["users"]
    assert isinstance(users.c.updated_at.type, DateTime)
    assert users.c.updated_at.type.timezone is True
    assert isinstance(users.c.last_login_at.type, DateTime)
    assert users.c.last_login_at.type.timezone is True


def test_user_password_hash_and_case_insensitive_email_uniqueness() -> None:
    """Users store password_hash only, track is_active, and enforce lower(email) uniqueness."""
    users = Base.metadata.tables["users"]
    assert "password" not in users.c
    assert "password_hash" in users.c
    assert users.c.password_hash.nullable is False
    assert users.c.is_active.nullable is False
    assert users.c.is_active.server_default is not None

    email_indexes = [idx for idx in users.indexes if idx.name == "uq_users_email_lower"]
    assert len(email_indexes) == 1
    idx = email_indexes[0]
    assert idx.unique is True

    compiled_idx = str(CreateIndex(idx).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))" in compiled_idx


def test_duplicate_role_and_permission_assignments_prevented() -> None:
    """Composite primary keys block duplicate user_roles and role_permissions rows."""
    user_roles = Base.metadata.tables["user_roles"]
    assert [col.name for col in user_roles.primary_key.columns] == ["user_id", "role_id"]

    role_permissions = Base.metadata.tables["role_permissions"]
    assert [col.name for col in role_permissions.primary_key.columns] == [
        "role_id",
        "permission_id",
    ]


def test_foreign_key_delete_behaviors_preserve_audit_history() -> None:
    """Foreign keys prevent cascading deletion of users and roles."""
    user_roles = Base.metadata.tables["user_roles"]
    ur_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in user_roles.foreign_keys}
    assert ur_fks["user_id"] == ("users.id", "RESTRICT")
    assert ur_fks["role_id"] == ("roles.id", "RESTRICT")
    assert ur_fks["assigned_by"] == ("users.id", "SET NULL")

    role_permissions = Base.metadata.tables["role_permissions"]
    rp_fks = {
        fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in role_permissions.foreign_keys
    }
    assert rp_fks["role_id"] == ("roles.id", "RESTRICT")
    assert rp_fks["permission_id"] == ("permissions.id", "CASCADE")


def test_naming_convention_applied_and_postgresql_ddl_compiles() -> None:
    """All constraints follow the naming convention and compile for PostgreSQL."""
    dialect = postgresql.dialect()
    for table_name in EXPECTED_TABLES:
        table = Base.metadata.tables[table_name]
        assert table.primary_key.name == f"pk_{table_name}"
        for fk in table.foreign_key_constraints:
            assert fk.name is not None
            assert fk.name.startswith(f"fk_{table_name}_")
        for uq in (c for c in table.constraints if isinstance(c, UniqueConstraint)):
            assert uq.name is not None
            assert uq.name.startswith(f"uq_{table_name}_")

        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table_name}" in ddl


def test_orm_model_relationships_instantiate_cleanly() -> None:
    """Model instances and bidirectional relationships wire up without circular imports."""
    role = Role(name="lab_manager", description="Manages lab resources")
    permission = Permission(code="requests:approve", description="Approve requests")
    role_perm = RolePermission(role=role, permission=permission)
    user = User(
        email="member@example.com",
        full_name="Test Member",
        password_hash="hashed-value-only",
    )
    user_role = UserRole(user=user, role=role)

    assert role_perm in role.role_permissions
    assert role_perm in permission.role_permissions
    assert user_role in user.user_roles
    assert user_role in role.user_roles
