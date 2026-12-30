"""Serialize changes to active category dependencies in PostgreSQL."""

import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.catalog import Category
from app.services.errors import ERR_LIFECYCLE_CONFLICT, ConflictError, NotFoundError


def lock_category_hierarchy(session: Session) -> None:
    """Take the shared transaction lock before locking category or resource rows."""
    if session.get_bind().dialect.name == "postgresql":
        with session.no_autoflush:
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))")
            )


def assert_active_category_ancestors(
    session: Session,
    start_parent_id: uuid.UUID | None,
    *,
    inactive_code: str,
    visited: set[uuid.UUID] | None = None,
) -> None:
    """Walk ``start_parent_id`` upward and reject missing, cyclic, or inactive ancestors.

    Callers must hold ``lock_category_hierarchy(session)`` and validate the immediate
    target category first so existing immediate-category error messages and codes
    remain unchanged.
    """
    seen: set[uuid.UUID] = set() if visited is None else set(visited)
    current_id = start_parent_id
    while current_id is not None:
        if current_id in seen:
            raise ConflictError(
                "Category hierarchy contains a cycle.",
                code=ERR_LIFECYCLE_CONFLICT,
            )
        seen.add(current_id)
        row = session.execute(
            select(Category.id, Category.parent_id, Category.is_active).where(
                Category.id == current_id
            )
        ).one_or_none()
        if row is None:
            raise NotFoundError(f"Ancestor category '{current_id}' not found.")
        if not row.is_active:
            raise ConflictError(
                f"Ancestor category '{current_id}' is inactive.",
                code=inactive_code,
            )
        current_id = row.parent_id
