"""Category hierarchy and lifecycle service (Group D / X20 + Phase 4 Task 2)."""

import re
import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.catalog import Category
from app.services.audit import record_audit_log
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.guards import require_active_user

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_UNSET: Any = object()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_name(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 100:
        raise ValidationError("Category name must be between 1 and 100 characters.")
    return cleaned


def _normalize_slug(raw: str) -> str:
    cleaned = raw.strip().lower()
    if not cleaned or len(cleaned) > 120 or not _SLUG_RE.match(cleaned):
        raise ValidationError(
            "Category slug must be lowercase alphanumeric words separated by hyphens (1-120 chars)."
        )
    return cleaned


class CategoryService:
    """Safe CRUD, soft-deactivation, and cycle-checked parent-child hierarchy management."""

    @staticmethod
    def list_categories(
        session: Session,
        *,
        limit: int = 20,
        offset: int = 0,
        is_active: bool | None = None,
        parent_id: uuid.UUID | None = None,
        root_only: bool = False,
        q: str | None = None,
    ) -> tuple[list[Category], int]:
        stmt = select(Category)
        count_stmt = select(func.count(Category.id)).select_from(Category)
        if is_active is not None:
            stmt = stmt.where(Category.is_active.is_(is_active))
            count_stmt = count_stmt.where(Category.is_active.is_(is_active))
        if root_only:
            stmt = stmt.where(Category.parent_id.is_(None))
            count_stmt = count_stmt.where(Category.parent_id.is_(None))
        elif parent_id is not None:
            stmt = stmt.where(Category.parent_id == parent_id)
            count_stmt = count_stmt.where(Category.parent_id == parent_id)
        if q is not None and q.strip():
            pattern = f"%{_escape_like(q.strip())}%"
            cond = or_(
                Category.name.ilike(pattern, escape="\\"),
                Category.slug.ilike(pattern, escape="\\"),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int(session.execute(count_stmt).scalar_one())
        rows = (
            session.execute(
                stmt.order_by(Category.name.asc(), Category.id.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return list(rows), total

    @staticmethod
    def get_category(session: Session, *, category_id: uuid.UUID) -> Category:
        category = session.execute(
            select(Category).where(Category.id == category_id)
        ).scalar_one_or_none()
        if category is None:
            raise NotFoundError(f"Category '{category_id}' not found.")
        return category

    @staticmethod
    def create_category(
        session: Session,
        *,
        name: str,
        slug: str,
        actor_id: uuid.UUID,
        description: str | None = None,
        parent_id: uuid.UUID | None = None,
    ) -> Category:
        require_active_user(session, actor_id, "Actor")
        clean_name = _normalize_name(name)
        clean_slug = _normalize_slug(slug)
        clean_desc = description.strip() if description and description.strip() else None

        existing = session.execute(
            select(Category.id).where(Category.slug == clean_slug)
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Category with slug '{clean_slug}' already exists.")

        if parent_id is not None:
            parent_exists = session.execute(
                select(Category.id).where(Category.id == parent_id)
            ).scalar_one_or_none()
            if parent_exists is None:
                raise NotFoundError(f"Parent category '{parent_id}' not found.")

        category = Category(
            name=clean_name,
            slug=clean_slug,
            description=clean_desc,
            parent_id=parent_id,
            is_active=True,
        )
        session.add(category)
        session.flush()

        record_audit_log(
            session,
            actor_id=actor_id,
            action="category.created",
            entity_type="category",
            entity_id=category.id,
            after_data={
                "name": category.name,
                "slug": category.slug,
                "parent_id": str(category.parent_id) if category.parent_id else None,
                "is_active": category.is_active,
            },
        )
        return category

    @staticmethod
    def update_category(
        session: Session,
        *,
        category_id: uuid.UUID,
        actor_id: uuid.UUID,
        name: str | None = None,
        slug: str | None = None,
        description: Any = _UNSET,
    ) -> Category:
        require_active_user(session, actor_id, "Actor")
        category = session.execute(
            select(Category).where(Category.id == category_id).with_for_update()
        ).scalar_one_or_none()
        if category is None:
            raise NotFoundError(f"Category '{category_id}' not found.")

        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        if name is not None:
            clean_name = _normalize_name(name)
            if clean_name != category.name:
                before["name"] = category.name
                category.name = clean_name
                after["name"] = clean_name

        if slug is not None:
            clean_slug = _normalize_slug(slug)
            if clean_slug != category.slug:
                dup = session.execute(
                    select(Category.id).where(
                        Category.slug == clean_slug, Category.id != category.id
                    )
                ).scalar_one_or_none()
                if dup is not None:
                    raise ConflictError(f"Category with slug '{clean_slug}' already exists.")
                before["slug"] = category.slug
                category.slug = clean_slug
                after["slug"] = clean_slug

        if description is not _UNSET:
            clean_desc = description.strip() if description and description.strip() else None
            if clean_desc != category.description:
                before["description"] = category.description
                category.description = clean_desc
                after["description"] = clean_desc

        if after:
            session.flush()
            record_audit_log(
                session,
                actor_id=actor_id,
                action="category.updated",
                entity_type="category",
                entity_id=category.id,
                before_data=before,
                after_data=after,
            )
        return category

    @staticmethod
    def deactivate_category(
        session: Session,
        *,
        category_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> Category:
        """Soft-deactivate a category (never hard-deletes or cascades to children)."""
        require_active_user(session, actor_id, "Actor")
        category = session.execute(
            select(Category).where(Category.id == category_id).with_for_update()
        ).scalar_one_or_none()
        if category is None:
            raise NotFoundError(f"Category '{category_id}' not found.")

        if not category.is_active:
            return category

        category.is_active = False
        session.flush()
        record_audit_log(
            session,
            actor_id=actor_id,
            action="category.deactivated",
            entity_type="category",
            entity_id=category.id,
            before_data={"is_active": True},
            after_data={"is_active": False},
        )
        return category

    @staticmethod
    def set_parent(
        session: Session,
        *,
        category_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        actor_id: uuid.UUID,
    ) -> Category:
        """Set or clear a category's parent after verifying no hierarchy cycle is created."""
        require_active_user(session, actor_id, "Actor")

        category = session.execute(
            select(Category).where(Category.id == category_id).with_for_update()
        ).scalar_one_or_none()
        if category is None:
            raise NotFoundError(f"Category '{category_id}' not found.")

        if parent_id is not None:
            if parent_id == category_id:
                raise ValidationError("A category cannot be its own parent.")

            visited: set[uuid.UUID] = {category_id}
            current_id: uuid.UUID | None = parent_id
            while current_id is not None:
                if current_id in visited:
                    raise ValidationError(
                        "Setting this parent would create a cycle in the category hierarchy."
                    )
                visited.add(current_id)
                parent_row = session.execute(
                    select(Category.id, Category.parent_id).where(Category.id == current_id)
                ).one_or_none()
                if parent_row is None:
                    raise NotFoundError(f"Parent category '{current_id}' not found.")
                current_id = parent_row.parent_id

        prev_parent = category.parent_id
        category.parent_id = parent_id

        record_audit_log(
            session,
            actor_id=actor_id,
            action="category.parent_updated",
            entity_type="category",
            entity_id=category.id,
            before_data={"parent_id": str(prev_parent) if prev_parent else None},
            after_data={"parent_id": str(parent_id) if parent_id else None},
        )
        return category
