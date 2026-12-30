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
from app.core.config import get_settings, require_ordinary_target  # noqa: E402
from app.core.database import (  # noqa: E402
    Base,
    validate_v2_database_target,
    validate_v2_test_database_target,
)
from app.core.integration import (  # noqa: E402
    DATABASE,
    IntegrationError,
    integration_lock,
    integration_url,
    verify_identity,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def resolve_safe_v2_url(target: str | None, settings=None, configured_url: str | None = None):
    """Resolve and validate the explicit Alembic target URL without silent defaults.

    Never infers the target from
    ``sqlalchemy.url`` and rejects non-empty ``sqlalchemy.url`` overrides.
    """
    if configured_url is not None and configured_url.strip():
        raise RuntimeError(
            "Do not override 'sqlalchemy.url' in Alembic config. "
            "Pass an explicit main, test, or integration target instead."
        )
    if target is None or not str(target).strip():
        raise RuntimeError(
            "Explicit Alembic target required: pass '-x target=main', test, or integration."
        )
    normalized = str(target).strip()
    if normalized == "integration":
        return integration_url(normalized, "owner")
    require_ordinary_target()
    effective_settings = settings if settings is not None else get_settings()
    if normalized == "main":
        return validate_v2_database_target(effective_settings.database_url)
    if normalized == "test":
        return validate_v2_test_database_target(effective_settings.test_database_url)
    raise RuntimeError("Unsupported Alembic target argument. Expected main, test, or integration.")


def _get_safe_v2_url():
    """Resolve and validate the explicit V2 target URL without printing secrets."""
    x_args = context.get_x_argument(as_dictionary=True)
    target = x_args.get("target")
    configured_url = config.get_main_option("sqlalchemy.url")
    return resolve_safe_v2_url(target, configured_url=configured_url)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without opening a database connection."""
    url = _get_safe_v2_url()
    if url.database == DATABASE:
        raise IntegrationError(
            "Integration migrations require live owner verification, not offline SQL."
        )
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


def _configure_connection(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )


def _run_integration_migrations(url) -> None:
    with integration_lock():
        engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
        try:
            # Use the same verified connection and transaction for identity and DDL.
            with engine.begin() as connection:
                verify_identity(connection, "owner")
                _configure_connection(connection)
                with context.begin_transaction():
                    context.run_migrations()
        except IntegrationError:
            raise
        except Exception:
            raise IntegrationError(
                "Integration migration failed; connection details redacted."
            ) from None
        finally:
            engine.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode using an explicit, non-pooled connection."""
    url = _get_safe_v2_url()
    if url.database == DATABASE:
        _run_integration_migrations(url)
        return
    connectable = create_engine(url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        _configure_connection(connection)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
