"""PostgreSQL runtime tests for Phase 7.3.11 (F1): AuditLog JSONB(none_as_null=True) & helpers."""

import pytest
from app.models.audit import AuditLog
from app.models.notifications import Notification
from app.services import emit_notification, record_audit_log
from conftest import (
    assert_pg_integrity_error,
    make_project,
    make_unique_suffix,
    make_user,
)
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_audit_log_both_jsonb_explicit_none_persist_as_sql_null(pg_session: Session) -> None:
    """X9 fix: explicit Python None for before_data and after_data persists as SQL NULL."""
    actor = make_user(pg_session)
    entry = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="f1.both_none",
        entity_type="user",
        entity_id=actor.id,
        before_data=None,
        after_data=None,
    )
    pg_session.flush()

    row = pg_session.execute(
        text(
            "SELECT before_data IS NULL, after_data IS NULL, jsonb_typeof(metadata) "
            "FROM audit_logs WHERE id = :id"
        ),
        {"id": entry.id},
    ).one()
    assert row == (True, True, "object")


def test_audit_log_only_before_data_or_only_after_data_set(pg_session: Session) -> None:
    """Verify one-sided JSONB objects persist alongside SQL NULL for the other column."""
    actor = make_user(pg_session)

    only_before = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="f1.only_before",
        entity_type="resource",
        before_data={"status": "active"},
        after_data=None,
    )
    only_after = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="f1.only_after",
        entity_type="resource",
        before_data=None,
        after_data={"status": "inactive"},
    )
    pg_session.flush()

    r_before = pg_session.execute(
        text("SELECT before_data IS NOT NULL, after_data IS NULL FROM audit_logs WHERE id = :id"),
        {"id": only_before.id},
    ).one()
    r_after = pg_session.execute(
        text("SELECT before_data IS NULL, after_data IS NOT NULL FROM audit_logs WHERE id = :id"),
        {"id": only_after.id},
    ).one()
    assert r_before == (True, True)
    assert r_after == (True, True)


def test_audit_log_both_valid_json_objects_persist(pg_session: Session) -> None:
    """Valid JSON objects for before_data, after_data, and metadata persist normally."""
    actor = make_user(pg_session)
    project = make_project(pg_session, actor)
    entry = record_audit_log(
        pg_session,
        actor_id=actor.id,
        action="f1.both_objects",
        entity_type="project",
        entity_id=project.id,
        before_data={"status": "proposed"},
        after_data={"status": "active"},
        metadata={"source": "integration_test"},
    )
    pg_session.flush()
    pg_session.expire(entry)

    assert entry.before_data == {"status": "proposed"}
    assert entry.after_data == {"status": "active"}
    assert entry.metadata_ == {"source": "integration_test"}


def test_audit_log_invalid_jsonb_structure_still_rejected(pg_session: Session) -> None:
    """CHECK ck_audit_logs_json_objects_only still rejects non-object JSONB values at DB level."""
    actor = make_user(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.add(
            AuditLog(
                actor_id=actor.id,
                action="f1.bad_json",
                entity_type="project",
                before_data=["not", "an", "object"],  # type: ignore[arg-type]
            )
        )
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_audit_logs_json_objects_only"
    )


def test_helpers_participate_in_caller_savepoint_rollback(pg_session: Session) -> None:
    """record_audit_log and emit_notification roll back atomically with caller savepoint."""
    user = make_user(pg_session)
    dedupe = f"f1-rb-{make_unique_suffix()}"

    sp = pg_session.begin_nested()
    entry = record_audit_log(
        pg_session,
        actor_id=user.id,
        action="f1.rollback_test",
        entity_type="user",
        entity_id=user.id,
    )
    notif = emit_notification(
        pg_session,
        recipient_id=user.id,
        notification_type="system_notice",
        title="Rollback Test",
        message="Should disappear on savepoint rollback.",
        dedupe_key=dedupe,
    )
    pg_session.flush()
    entry_id = entry.id
    notif_id = notif.id
    sp.rollback()

    assert (
        pg_session.execute(select(AuditLog).where(AuditLog.id == entry_id)).scalar_one_or_none()
        is None
    )
    assert (
        pg_session.execute(
            select(Notification).where(Notification.id == notif_id)
        ).scalar_one_or_none()
        is None
    )
