"""Shared ownership, lifecycle, asset-lock, and active-user guard helpers."""

import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Resource, ResourceAsset
from app.models.identity import User
from app.models.projects import Project
from app.services.errors import ConflictError, InactiveUserError, NotFoundError, ValidationError

TERMINAL_PROJECT_STATUSES = ("completed", "cancelled")
BOOKABLE_USAGE_MODES = ("onsite_only", "both")
NON_OPERATIONAL_CONDITIONS: frozenset[str] = frozenset({"damaged", "unusable"})
RESTORABLE_CONDITIONS: frozenset[str] = frozenset({"new", "good", "fair"})


def require_active_resource(resource: Resource) -> None:
    """Reject new outbound activity against an inactive resource (INV-004)."""
    if not resource.is_active:
        raise ConflictError(
            f"Resource '{resource.id}' is inactive and cannot accept new activity."
        )


def require_active_user(
    session: Session,
    user_id: uuid.UUID,
    label: str = "User",
    *,
    allow_system_user_id: uuid.UUID | None = None,
) -> User:
    """Validate that a user exists and is active (unless matching approved system actor).

    Distinguishes missing users (``NotFoundError``) from inactive human users
    (``InactiveUserError``).
    """
    user = session.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise NotFoundError(f"{label} user '{user_id}' not found.")
    if not user.is_active and (allow_system_user_id is None or user.id != allow_system_user_id):
        raise InactiveUserError(f"{label} user '{user_id}' is inactive.")
    return user


def require_open_project(
    session: Session,
    project_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Project:
    """Validate that a project exists and is not in a terminal status (X16)."""
    stmt = select(Project).where(Project.id == project_id)
    if for_update:
        stmt = stmt.with_for_update()
    project = session.execute(stmt).scalar_one_or_none()
    if project is None:
        raise NotFoundError(f"Project '{project_id}' not found.")
    if project.status in TERMINAL_PROJECT_STATUSES:
        raise ConflictError(
            f"Project '{project_id}' is in terminal status '{project.status}' "
            "and cannot accept new operational changes."
        )
    return project


def lock_assets(
    session: Session,
    asset_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, ResourceAsset]:
    """Lock one or more ``resource_assets`` rows in deterministic ascending ID order.

    Common serialization point for booking and maintenance conflict checks (Group B).
    """
    ordered_ids = sorted(set(asset_ids))
    if not ordered_ids:
        return {}
    rows = (
        session.execute(
            select(ResourceAsset)
            .where(ResourceAsset.id.in_(ordered_ids))
            .order_by(ResourceAsset.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    found = {row.id: row for row in rows}
    missing = [str(aid) for aid in ordered_ids if aid not in found]
    if missing:
        raise NotFoundError(f"Asset(s) not found: {', '.join(missing)}")
    return found


def assert_asset_bookable(
    asset: ResourceAsset,
    *,
    start_time: datetime,
    end_time: datetime,
) -> None:
    """Enforce X3 booking eligibility rules against a locked ``ResourceAsset``."""
    if end_time <= start_time:
        raise ValidationError("Booking end_time must be after start_time.")
    if not asset.is_bookable:
        raise ConflictError(f"Asset '{asset.id}' is not bookable.")
    if asset.usage_mode not in BOOKABLE_USAGE_MODES:
        raise ConflictError(
            f"Asset '{asset.id}' has usage_mode '{asset.usage_mode}' and cannot be booked onsite."
        )
    if asset.status != "available":
        raise ConflictError(
            f"Asset '{asset.id}' in status '{asset.status}' is not eligible for booking."
        )
    if asset.condition in NON_OPERATIONAL_CONDITIONS:
        raise ConflictError(
            f"Asset '{asset.id}' in condition '{asset.condition}' is not eligible for booking."
        )
    if asset.max_booking_duration_minutes is not None:
        duration_minutes = (end_time - start_time).total_seconds() / 60.0
        if duration_minutes > asset.max_booking_duration_minutes:
            raise ValidationError(
                f"Booking duration exceeds asset max of {asset.max_booking_duration_minutes} min."
            )
