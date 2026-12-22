"""Hardened notification helper and service (Phase 7.3.16 / Group F2: X15, N5, N6).

NOTE: Polymorphic ``(reference_type, reference_id)`` validation is enforced at
the service layer only; PostgreSQL does not have foreign keys for polymorphic columns.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.notifications import Notification
from app.services.errors import DuplicateOperationError, NotFoundError, ValidationError
from app.services.guards import require_active_user
from app.services.references import CANONICAL_NOTIFICATION_TYPES, validate_entity_reference


def emit_notification(
    session: Session,
    *,
    recipient_id: uuid.UUID,
    notification_type: str,
    title: str,
    message: str,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
) -> Notification:
    """Validate and enqueue an in-app ``Notification`` in the caller's transaction.

    For non-null ``dedupe_key``, inserts inside a SAVEPOINT so concurrent duplicate
    inserts raise ``DuplicateOperationError`` without poisoning the caller's transaction.
    Unrelated database errors are always propagated.
    """
    if notification_type not in CANONICAL_NOTIFICATION_TYPES:
        raise ValidationError(f"Unknown canonical notification_type: '{notification_type}'.")
    if not title or not title.strip():
        raise ValidationError("Notification title must be non-empty.")
    if not message or not message.strip():
        raise ValidationError("Notification message must be non-empty.")
    if (reference_type is None) != (reference_id is None):
        raise ValidationError("reference_type and reference_id must both be set or both None.")
    if reference_type is not None and reference_id is not None:
        validate_entity_reference(
            session,
            entity_type=reference_type,
            entity_id=reference_id,
            allow_system_without_id=False,
        )

    cleaned_dedupe: str | None = None
    if dedupe_key is not None:
        cleaned_dedupe = dedupe_key.strip()
        if not cleaned_dedupe:
            raise ValidationError("dedupe_key cannot be blank or whitespace-only.")

    notification = Notification(
        recipient_id=recipient_id,
        notification_type=notification_type,
        title=title.strip(),
        message=message.strip(),
        reference_type=reference_type,
        reference_id=reference_id,
        dedupe_key=cleaned_dedupe,
    )

    if cleaned_dedupe is None:
        session.add(notification)
        return notification

    try:
        with session.begin_nested():
            session.add(notification)
            session.flush()
    except IntegrityError as exc:
        orig = exc.orig
        sqlstate = getattr(orig, "sqlstate", None)
        diag = getattr(orig, "diag", None)
        constraint = getattr(diag, "constraint_name", None)
        if sqlstate == "23505" and constraint == "uq_notifications_dedupe_key":
            raise DuplicateOperationError(
                f"Notification with dedupe_key '{cleaned_dedupe}' already exists."
            ) from exc
        raise
    return notification


class NotificationService:
    """Controlled notification state transitions protecting immutable fields (N5)."""

    @staticmethod
    def mark_as_read(
        session: Session,
        *,
        notification_id: uuid.UUID,
        recipient_id: uuid.UUID,
        read_at: datetime | None = None,
    ) -> Notification:
        """Mark a recipient's notification as read, updating ONLY ``is_read`` and ``read_at``."""
        require_active_user(session, recipient_id, "Recipient")

        notification = session.execute(
            select(Notification).where(Notification.id == notification_id).with_for_update()
        ).scalar_one_or_none()
        if notification is None:
            raise NotFoundError(f"Notification '{notification_id}' not found.")
        if notification.recipient_id != recipient_id:
            raise ValidationError("Users can only mark their own notifications as read.")

        if notification.is_read:
            return notification

        effective_read_at = read_at or datetime.now(UTC)
        if effective_read_at < notification.created_at:
            raise ValidationError("read_at cannot precede created_at.")

        notification.is_read = True
        notification.read_at = effective_read_at
        return notification

    @staticmethod
    def mark_all_as_read(
        session: Session,
        *,
        recipient_id: uuid.UUID,
        read_at: datetime | None = None,
    ) -> int:
        """Atomically mark all unread notifications for ``recipient_id`` as read."""
        require_active_user(session, recipient_id, "Recipient")
        effective_read_at = read_at or datetime.now(UTC)
        result = session.execute(
            update(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.is_read.is_(False),
            )
            .values(
                is_read=True,
                read_at=func.greatest(effective_read_at, Notification.created_at),
            )
        )
        return int(result.rowcount or 0)
