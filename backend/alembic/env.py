"""Alembic migration environment for Makerspace V2 (SQLAlchemy 2.x)."""

import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import create_engine, pool

from alembic import context

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: E402, F401
from app.core.config import get_settings  # noqa: E402
from app.core.database import (  # noqa: E402
    Base,
    validate_v2_database_target,
    validate_v2_test_database_target,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_safe_v2_url():
    """Resolve and validate the V2 (or explicit test) PostgreSQL URL without printing secrets."""
    settings = get_settings()
    x_args = context.get_x_argument(as_dictionary=True)
    target = x_args.get("target")
    if target is None:
        return validate_v2_database_target(settings.database_url)
    if target == "test":
        return validate_v2_test_database_target(settings.test_database_url)
    raise RuntimeError(f"Unsupported Alembic target argument: '{target}'.")


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without opening a database connection."""
    url = _get_safe_v2_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode using an explicit, non-pooled connection."""
    url = _get_safe_v2_url()
    connectable = create_engine(url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
