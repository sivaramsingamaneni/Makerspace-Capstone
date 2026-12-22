"""Category hierarchy service preventing direct and multi-hop cycles (Group D / X20)."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Category
from app.services.audit import record_audit_log
from app.services.errors import NotFoundError, ValidationError
from app.services.guards import require_active_user


class CategoryService:
    """Safe parent-child category updates preventing direct and multi-hop cycles."""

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
