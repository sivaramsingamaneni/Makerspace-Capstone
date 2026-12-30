"""Centralized synchronous SQLAlchemy 2.x database setup."""

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings, require_ordinary_target

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

V2_DATABASE_HOST = "127.0.0.1"
V2_DATABASE_PORT = 5433
V2_DATABASE_NAME = "makerspace_v2"
V2_TEST_DATABASE_NAME = "makerspace_v2_test"


class Base(DeclarativeBase):
    """Declarative base class for SQLAlchemy ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def validate_v2_database_target(url: URL) -> URL:
    """Ensure migration/maintenance operations target only local V2 PostgreSQL."""
    if url.host != V2_DATABASE_HOST:
        raise RuntimeError(
            f"Refusing to run against unexpected host; expected '{V2_DATABASE_HOST}'."
        )
    if url.port != V2_DATABASE_PORT:
        raise RuntimeError(
            f"Refusing to run against unexpected port; expected {V2_DATABASE_PORT}."
        )
    if url.database != V2_DATABASE_NAME:
        raise RuntimeError(
            f"Refusing to run against unexpected database; expected '{V2_DATABASE_NAME}'."
        )
    return url


def validate_v2_test_database_target(url: URL) -> URL:
    """Ensure integration tests target only local makerspace_v2_test."""
    if url.host != V2_DATABASE_HOST:
        raise RuntimeError(
            f"Refusing test run against unexpected host; expected '{V2_DATABASE_HOST}'."
        )
    if url.port != V2_DATABASE_PORT:
        raise RuntimeError(
            f"Refusing test run against unexpected port; expected {V2_DATABASE_PORT}."
        )
    if url.database != V2_TEST_DATABASE_NAME:
        raise RuntimeError(
            f"Refusing test run against unexpected database; expected '{V2_TEST_DATABASE_NAME}'."
        )
    return url


@lru_cache
def get_engine() -> Engine:
    """Lazily create and cache the SQLAlchemy engine with connection pooling."""
    settings = get_settings()
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Lazily create and cache the centralized session factory."""
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        expire_on_commit=False,
    )


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and ensure it is always closed."""
    require_ordinary_target()
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def ping_database() -> None:
    """Execute a lightweight SELECT 1 query to verify database connectivity."""
    require_ordinary_target()
    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))
