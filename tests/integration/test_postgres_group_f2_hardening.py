"""Runtime PostgreSQL 15 integration & concurrency tests for Group F2 hardening.

Runs strictly against ``makerspace_v2_test``.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from app.models import AuditLog, Notification, User
from app.services import (
    DuplicateOperationError,
    NotFoundError,
    NotificationService,
    ValidationError,
    emit_notification,
    record_audit_log,
)
from conftest import make_project, make_unique_suffix, make_user
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session


def test_record_audit_log_validates_references_and_blocks_sensitive_payloads(
    pg_session: Session,
) -> None:
    """X14a & X14b: Reject sensitive payloads, unknown types, and nonexistent entity IDs."""
    actor = make_user(pg_session)
    project = make_project(pg_session, actor)

    # Valid entity reference succeeds
    entry = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="project.viewed",
        entity_type="project",
        entity_id=project.id,
        after_data={"status": project.status},
    )
    pg_session.flush()
    assert entry.id is not None

    # Valid system event with entity_id=None succeeds
    sys_entry = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="auth.login",
        entity_type="session",
        entity_id=None,
    )
    pg_session.flush()
    assert sys_entry.entity_id is None

    # Nonexistent entity_id rejected
    with pytest.raises(NotFoundError):
        record_audit_log(
            pg_session,
            actor_id=actor.id,
            action="project.missing",
            entity_type="project",
            entity_id=uuid.uuid4(),
        )

    # Sensitive key rejected before flush
    with pytest.raises(ValidationError):
        record_audit_log(
            pg_session,
            actor_id=actor.id,
            action="user.updated",
            entity_type="user",
            entity_id=actor.id,
            after_data={"passwordHash": "should-never-persist"},
        )


def test_emit_notification_validates_refs_and_mark_as_read_protects_immutable_fields(
    pg_session: Session,
) -> None:
    """N5, N6, X14b, X15: Canonical types, ref existence, owner check, immutable content."""
    owner = make_user(pg_session)
    other = make_user(pg_session)
    project = make_project(pg_session, owner)

    # Nonexistent reference rejected
    with pytest.raises(NotFoundError):
        emit_notification(
            pg_session,
            recipient_id=owner.id,
            notification_type="project_completed",
            title="Done",
            message="Project done.",
            reference_type="project",
            reference_id=uuid.uuid4(),
        )

    dedupe = f"f2-notif-{make_unique_suffix()}"
    notif = emit_notification(
        pg_session,
        recipient_id=owner.id,
        notification_type="project_completed",
        title="Original Title",
        message="Original Message",
        reference_type="project",
        reference_id=project.id,
        dedupe_key=dedupe,
    )
    pg_session.flush()

    # Duplicate dedupe_key raises DuplicateOperationError WITHOUT poisoning transaction
    with pytest.raises(DuplicateOperationError):
        emit_notification(
            pg_session,
            recipient_id=owner.id,
            notification_type="project_completed",
            title="Dup Title",
            message="Dup Message",
            reference_type="project",
            reference_id=project.id,
            dedupe_key=dedupe,
        )

    # Non-owner cannot mark as read
    with pytest.raises(ValidationError):
        NotificationService.mark_as_read(
            pg_session, notification_id=notif.id, recipient_id=other.id
        )

    # Owner marks as read; ONLY is_read and read_at change
    read_notif = NotificationService.mark_as_read(
        pg_session, notification_id=notif.id, recipient_id=owner.id
    )
    pg_session.flush()
    assert read_notif.is_read is True
    assert read_notif.read_at is not None
    assert read_notif.title == "Original Title"
    assert read_notif.message == "Original Message"
    assert read_notif.recipient_id == owner.id
    assert read_notif.reference_id == project.id
    assert read_notif.dedupe_key == dedupe


def test_concurrent_duplicate_dedupe_key_allows_exactly_one_insert(pg_engine: Engine) -> None:
    """X15 concurrency: Two independent sessions racing on same dedupe_key -> exactly 1 row."""
    dedupe = f"f2-race-{make_unique_suffix()}"
    with Session(pg_engine) as setup:
        user = make_user(setup)
        setup.commit()
        user_id = user.id

    def _emit(_tag: str) -> str:
        with Session(pg_engine) as sess:
            try:
                emit_notification(
                    sess,
                    recipient_id=user_id,
                    notification_type="system_notice",
                    title="Race Notice",
                    message="Concurrent insert test.",
                    dedupe_key=dedupe,
                )
                sess.commit()
                return "ok"
            except DuplicateOperationError:
                sess.rollback()
                return "duplicate"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_emit, ["t1", "t2"]))
        assert sorted(results) == ["duplicate", "ok"]

        with Session(pg_engine) as check:
            rows = check.execute(
                select(Notification).where(Notification.dedupe_key == dedupe)
            ).scalars().all()
            assert len(rows) == 1
    finally:
        with Session(pg_engine) as cleanup:
            cleanup.execute(delete(Notification).where(Notification.recipient_id == user_id))
            cleanup.execute(delete(AuditLog).where(AuditLog.actor_id == user_id))
            cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()
