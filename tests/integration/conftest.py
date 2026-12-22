"""Reusable PostgreSQL 15 integration test fixtures targeting makerspace_v2_test ONLY."""

import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal

import app.models  # noqa: F401
import pytest
from app.core.config import get_settings
from app.core.database import validate_v2_test_database_target
from app.models import (
    Category,
    Project,
    Resource,
    ResourceAsset,
    User,
)
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


@pytest.fixture(scope="session")
def pg_engine() -> Generator[Engine, None, None]:
    """Create a validated engine for makerspace_v2_test; fails closed otherwise."""
    url = validate_v2_test_database_target(get_settings().test_database_url)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            db_name, db_user = conn.execute(
                text("SELECT current_database(), current_user")
            ).one()
        if db_name != "makerspace_v2_test":
            raise RuntimeError(f"Refusing to run integration tests on database '{db_name}'.")
        if db_user != "makerspace_v2_test_user":
            raise RuntimeError(f"Refusing to run integration tests as role '{db_user}'.")
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def pg_session(pg_engine: Engine) -> Generator[Session, None, None]:
    """Provide a SAVEPOINT-isolated session rolled back cleanly after every test."""
    connection = pg_engine.connect()
    outer_tx = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        if outer_tx.is_active:
            outer_tx.rollback()
        connection.close()


def assert_pg_integrity_error(
    exc_info: pytest.ExceptionInfo[IntegrityError],
    *,
    sqlstate: str,
    constraint_name: str | None = None,
) -> None:
    """Assert expected PostgreSQL SQLSTATE and optional constraint/index name."""
    orig = exc_info.value.orig
    assert orig is not None
    assert orig.sqlstate == sqlstate, f"Expected SQLSTATE {sqlstate}, got {orig.sqlstate}: {orig}"
    if constraint_name is not None:
        actual = orig.diag.constraint_name
        assert actual == constraint_name, (
            f"Expected constraint '{constraint_name}', got '{actual}'."
        )


def make_unique_suffix() -> str:
    return uuid.uuid4().hex[:10]


def make_user(session: Session, *, email: str | None = None) -> User:
    suffix = make_unique_suffix()
    user = User(
        email=email or f"user-{suffix}@example.com",
        full_name=f"Test User {suffix}",
        password_hash="non-loginable-test-hash",
    )
    session.add(user)
    session.flush()
    return user


def make_category(session: Session) -> Category:
    suffix = make_unique_suffix()
    category = Category(name=f"Cat {suffix}", slug=f"cat-{suffix}")
    session.add(category)
    session.flush()
    return category


def make_resource(
    session: Session,
    category: Category,
    *,
    resource_type: str = "asset",
    usage_mode: str = "take_away",
    on_hand_qty: Decimal = Decimal(2),
    reserved_qty: Decimal = Decimal(0),
    allocated_qty: Decimal = Decimal(0),
    unavailable_qty: Decimal = Decimal(0),
    sku: str | None = None,
) -> Resource:
    suffix = make_unique_suffix()
    resource = Resource(
        category_id=category.id,
        sku=sku or f"SKU-{suffix}",
        name=f"Resource {suffix}",
        resource_type=resource_type,
        usage_mode=usage_mode,
        on_hand_qty=on_hand_qty,
        reserved_qty=reserved_qty,
        allocated_qty=allocated_qty,
        unavailable_qty=unavailable_qty,
    )
    session.add(resource)
    session.flush()
    return resource


def make_asset(
    session: Session,
    resource: Resource,
    *,
    asset_tag: str | None = None,
    status: str = "available",
    condition: str = "good",
    is_bookable: bool = False,
    max_booking_duration_minutes: int | None = None,
) -> ResourceAsset:
    suffix = make_unique_suffix()
    asset = ResourceAsset(
        resource_id=resource.id,
        resource_type=resource.resource_type,
        usage_mode=resource.usage_mode,
        asset_tag=asset_tag or f"TAG-{suffix}",
        serial_number=f"SN-{suffix}",
        status=status,
        condition=condition,
        is_bookable=is_bookable,
        max_booking_duration_minutes=max_booking_duration_minutes,
    )
    session.add(asset)
    session.flush()
    return asset


def make_project(
    session: Session,
    lead: User,
    *,
    code: str | None = None,
    title: str | None = None,
    status: str = "proposed",
    completed_at: datetime | None = None,
    cancelled_at: datetime | None = None,
) -> Project:
    suffix = make_unique_suffix()
    project = Project(
        code=code or f"PRJ-{suffix}",
        title=title if title is not None else f"Project {suffix}",
        lead_id=lead.id,
        created_by=lead.id,
        status=status,
        completed_at=completed_at,
        cancelled_at=cancelled_at,
    )
    session.add(project)
    session.flush()
    return project


def utc_now() -> datetime:
    return datetime.now(UTC)
