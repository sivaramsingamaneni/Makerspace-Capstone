"""Runtime PostgreSQL 15 integrity tests for notifications and audit logs.

Uses ONLY the isolated ``makerspace_v2_test`` database with SAVEPOINT rollback
isolation. Characterization tests explicitly document database observations
and limitations that belong to the service layer or future DB role policies.
"""

import uuid
from datetime import timedelta

import pytest
from app.models import AuditLog, Notification, User
from conftest import (
    assert_pg_integrity_error,
    make_unique_suffix,
    make_user,
    utc_now,
)
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _make_notification(
    session: Session,
    *,
    recipient_id: uuid.UUID,
    notification_type: str = "booking_approved",
    title: str = "Booking Approved",
    message: str = "Your booking has been approved.",
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    is_read: bool = False,
    read_at=None,
    dedupe_key: str | None = None,
    created_at=None,
) -> Notification:
    kwargs: dict[str, object] = {}
    if created_at is not None:
        kwargs["created_at"] = created_at
    notif = Notification(
        recipient_id=recipient_id,
        notification_type=notification_type,
        title=title,
        message=message,
        reference_type=reference_type,
        reference_id=reference_id,
        is_read=is_read,
        read_at=read_at,
        dedupe_key=dedupe_key,
        **kwargs,
    )
    session.add(notif)
    session.flush()
    return notif


def _make_audit_log(
    session: Session,
    *,
    actor_id: uuid.UUID,
    action: str = "resource_request.approved",
    entity_type: str = "resource_request",
    entity_id: uuid.UUID | None = None,
    before_data=None,
    after_data=None,
    metadata_=None,
    reason: str | None = None,
    correlation_id: str | None = None,
    idempotency_key: str | None = None,
    created_at=None,
) -> AuditLog:
    kwargs: dict[str, object] = {}
    if before_data is not None:
        kwargs["before_data"] = before_data
    if after_data is not None:
        kwargs["after_data"] = after_data
    if metadata_ is not None:
        kwargs["metadata_"] = metadata_
    if created_at is not None:
        kwargs["created_at"] = created_at
    entry = AuditLog(
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        reason=reason,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        **kwargs,
    )
    session.add(entry)
    session.flush()
    return entry


# ==============================================================================
# Group 1 — Notifications (Audit Cases 1–8)
# ==============================================================================


def test_01_valid_unread_and_mark_as_read_notification(pg_session: Session) -> None:
    """Case 1: Valid unread notification (with/without ref & dedupe_key) and mark-as-read."""
    user = make_user(pg_session)
    now = utc_now()

    n_plain = _make_notification(pg_session, recipient_id=user.id, created_at=now)
    assert n_plain.is_read is False
    assert n_plain.read_at is None

    ref_id = uuid.uuid4()
    dedupe = f"notif-{make_unique_suffix()}"
    n_linked = _make_notification(
        pg_session,
        recipient_id=user.id,
        reference_type="machine_booking",
        reference_id=ref_id,
        dedupe_key=dedupe,
        created_at=now,
    )
    assert n_linked.reference_type == "machine_booking"
    assert n_linked.reference_id == ref_id

    n_linked.is_read = True
    n_linked.read_at = now + timedelta(seconds=5)
    pg_session.flush()
    assert n_linked.is_read is True
    assert n_linked.read_at is not None


def test_02_notification_rejects_blank_type_title_and_message(pg_session: Session) -> None:
    """Case 2: Reject blank/whitespace-only notification_type, title, and message."""
    user = make_user(pg_session)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(pg_session, recipient_id=user.id, notification_type="   ")
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_notifications_notification_type_non_empty",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(pg_session, recipient_id=user.id, title="   ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_notifications_title_non_empty"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(pg_session, recipient_id=user.id, message="   ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_notifications_message_non_empty"
    )


def test_03_notification_rejects_half_populated_reference_pair(pg_session: Session) -> None:
    """Case 3: reference_type and reference_id must both be NULL or both populated."""
    user = make_user(pg_session)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(
            pg_session, recipient_id=user.id, reference_type="resource_request", reference_id=None
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_notifications_reference_pair_consistency",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(
            pg_session, recipient_id=user.id, reference_type=None, reference_id=uuid.uuid4()
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_notifications_reference_pair_consistency",
    )


def test_04_notification_read_state_consistency_and_read_after_created(
    pg_session: Session,
) -> None:
    """Case 4: Enforce is_read/read_at consistency and read_at >= created_at."""
    user = make_user(pg_session)
    now = utc_now()

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(
            pg_session, recipient_id=user.id, is_read=False, read_at=now, created_at=now
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_notifications_read_state_consistency"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(
            pg_session, recipient_id=user.id, is_read=True, read_at=None, created_at=now
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_notifications_read_state_consistency"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(
            pg_session,
            recipient_id=user.id,
            is_read=True,
            created_at=now,
            read_at=now - timedelta(seconds=1),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_notifications_read_after_created"
    )


def test_05_notification_rejects_invalid_recipient_and_blocks_user_delete(
    pg_session: Session,
) -> None:
    """Case 5: Invalid recipient_id rejected; deleting referenced User is restricted."""
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(pg_session, recipient_id=uuid.uuid4())
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_notifications_recipient_id_users"
    )

    user = make_user(pg_session)
    _make_notification(pg_session, recipient_id=user.id)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(User).where(User.id == user.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_notifications_recipient_id_users"
    )


def test_06_notification_dedupe_key_unique_and_multiple_nulls_allowed(
    pg_session: Session,
) -> None:
    """Case 6 (includes N4 observation): Non-null dedupe_key unique; multiple NULLs allowed."""
    user = make_user(pg_session)
    key = f"dedupe-{make_unique_suffix()}"

    _make_notification(pg_session, recipient_id=user.id, dedupe_key=key)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_notification(pg_session, recipient_id=user.id, dedupe_key=key)
    assert_pg_integrity_error(
        exc_info, sqlstate="23505", constraint_name="uq_notifications_dedupe_key"
    )

    # DB observation (N4): nullable dedupe_key allows duplicate rows when NULL
    n1 = _make_notification(pg_session, recipient_id=user.id, dedupe_key=None)
    n2 = _make_notification(pg_session, recipient_id=user.id, dedupe_key=None)
    assert n1.id != n2.id


def test_07_n3_characterization_notification_polymorphic_nonexistent_ref_allowed(
    pg_session: Session,
) -> None:
    """Case 7 (N3 DB limitation characterization): nonexistent polymorphic target accepted.

    PostgreSQL has no foreign key on ``(reference_type, reference_id)`` and accepts
    arbitrary non-empty ``reference_type`` strings with nonexistent UUIDs.
    """
    user = make_user(pg_session)
    missing_id = uuid.uuid4()
    notif = _make_notification(
        pg_session,
        recipient_id=user.id,
        notification_type="unconstrained_type_example",
        reference_type="nonexistent_domain_entity",
        reference_id=missing_id,
    )
    assert notif.reference_id == missing_id


def test_08_n5_characterization_notification_update_and_delete_currently_allowed(
    pg_session: Session,
) -> None:
    """Case 8 (N5 DB observation): UPDATE on immutable fields and DELETE currently succeed."""
    user = make_user(pg_session)
    notif = _make_notification(pg_session, recipient_id=user.id, title="Original Title")

    pg_session.execute(
        update(Notification)
        .where(Notification.id == notif.id)
        .values(title="Mutated Title", message="Mutated Message")
    )
    pg_session.flush()
    pg_session.expire(notif)
    assert notif.title == "Mutated Title"

    pg_session.execute(delete(Notification).where(Notification.id == notif.id))
    pg_session.flush()
    assert (
        pg_session.execute(select(Notification).where(Notification.id == notif.id)).scalar_one_or_none()
        is None
    )


# ==============================================================================
# Group 2 — Audit Logs (Audit Cases 9–15)
# ==============================================================================


def test_09_valid_audit_log_creation_and_defaults(pg_session: Session) -> None:
    """Case 9: Valid audit_logs row with default metadata {}, JSON objects, and NULL entity_id."""
    actor = make_user(pg_session)

    global_entry = _make_audit_log(
        pg_session,
        actor_id=actor.id,
        action="auth.login",
        entity_type="session",
        entity_id=None,
    )
    assert global_entry.metadata_ == {}
    assert global_entry.entity_id is None

    entity_id = uuid.uuid4()
    corr_id = f"corr-{make_unique_suffix()}"
    idem_key = f"audit-idem-{make_unique_suffix()}"
    detailed = _make_audit_log(
        pg_session,
        actor_id=actor.id,
        action="resource_request.approved",
        entity_type="resource_request",
        entity_id=entity_id,
        before_data={"status": "submitted"},
        after_data={"status": "approved"},
        metadata_={"source": "integration_test"},
        reason="Approved for capstone build",
        correlation_id=corr_id,
        idempotency_key=idem_key,
    )
    assert detailed.before_data == {"status": "submitted"}
    assert detailed.after_data == {"status": "approved"}
    assert detailed.correlation_id == corr_id


def test_10_audit_log_rejects_blank_action_and_entity_type(pg_session: Session) -> None:
    """Case 10: Reject blank/whitespace-only action and entity_type."""
    actor = make_user(pg_session)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_audit_log(pg_session, actor_id=actor.id, action="   ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_audit_logs_action_non_empty"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_audit_log(pg_session, actor_id=actor.id, entity_type="   ")
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_audit_logs_entity_type_non_empty"
    )


@pytest.mark.parametrize("bad_json", [["item"], "text", 123])
@pytest.mark.parametrize("field", ["before_data", "after_data", "metadata_"])
def test_11_audit_log_rejects_non_object_jsonb_values(
    pg_session: Session,
    field: str,
    bad_json: object,
) -> None:
    """Case 11: Non-object JSONB values rejected for before_data, after_data, and metadata."""
    actor = make_user(pg_session)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_audit_log(pg_session, actor_id=actor.id, **{field: bad_json})
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_audit_logs_json_objects_only"
    )


def test_12_audit_log_idempotency_key_unique_and_multiple_nulls_allowed(
    pg_session: Session,
) -> None:
    """Case 12: Non-null idempotency_key is unique; multiple NULLs are allowed."""
    actor = make_user(pg_session)
    key = f"audit-key-{make_unique_suffix()}"

    _make_audit_log(pg_session, actor_id=actor.id, idempotency_key=key)
    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_audit_log(pg_session, actor_id=actor.id, idempotency_key=key)
    assert_pg_integrity_error(
        exc_info, sqlstate="23505", constraint_name="uq_audit_logs_idempotency_key"
    )

    a1 = _make_audit_log(pg_session, actor_id=actor.id, idempotency_key=None)
    a2 = _make_audit_log(pg_session, actor_id=actor.id, idempotency_key=None)
    assert a1.id != a2.id


def test_13_audit_log_blocks_referenced_user_delete(pg_session: Session) -> None:
    """Case 13: Deleting a User referenced by an AuditLog is blocked by ON DELETE RESTRICT."""
    actor = make_user(pg_session)
    _make_audit_log(pg_session, actor_id=actor.id)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(User).where(User.id == actor.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_audit_logs_actor_id_users"
    )


def test_14_n1_characterization_audit_log_update_and_delete_currently_allowed(
    pg_session: Session,
) -> None:
    """Case 14 (N1 / F7 DB observation): UPDATE and DELETE currently succeed on audit_logs.

    Append-only enforcement is NOT currently enforced by a PostgreSQL trigger or restricted
    role privileges in ``makerspace_v2_test``.
    """
    actor = make_user(pg_session)
    entry = _make_audit_log(pg_session, actor_id=actor.id, reason="Original reason")

    pg_session.execute(
        update(AuditLog).where(AuditLog.id == entry.id).values(reason="Modified reason")
    )
    pg_session.flush()
    pg_session.expire(entry)
    assert entry.reason == "Modified reason"

    pg_session.execute(delete(AuditLog).where(AuditLog.id == entry.id))
    pg_session.flush()
    assert (
        pg_session.execute(select(AuditLog).where(AuditLog.id == entry.id)).scalar_one_or_none()
        is None
    )


def test_15_n3_characterization_audit_log_polymorphic_nonexistent_entity_allowed(
    pg_session: Session,
) -> None:
    """Case 15 (N3 DB limitation characterization): nonexistent entity_id accepted."""
    actor = make_user(pg_session)
    missing_entity = uuid.uuid4()
    entry = _make_audit_log(
        pg_session,
        actor_id=actor.id,
        entity_type="nonexistent_entity",
        entity_id=missing_entity,
    )
    assert entry.entity_id == missing_entity


# ==============================================================================
# Group 3 — Cross-Module Query & Index Sanity (Audit Case 16)
# ==============================================================================


def test_16_notification_and_audit_log_query_patterns(pg_session: Session) -> None:
    """Case 16: Verify unread notification, entity history, and correlation_id queries."""
    user_a = make_user(pg_session)
    user_b = make_user(pg_session)
    now = utc_now()

    n_a_unread = _make_notification(
        pg_session, recipient_id=user_a.id, is_read=False, created_at=now - timedelta(minutes=2)
    )
    _make_notification(
        pg_session,
        recipient_id=user_a.id,
        is_read=True,
        created_at=now - timedelta(minutes=1),
        read_at=now,
    )
    _make_notification(
        pg_session, recipient_id=user_b.id, is_read=False, created_at=now
    )

    unread_for_a = pg_session.execute(
        select(Notification)
        .where(Notification.recipient_id == user_a.id, Notification.is_read.is_(False))
        .order_by(Notification.created_at.desc())
    ).scalars().all()
    assert [n.id for n in unread_for_a] == [n_a_unread.id]

    target_entity = uuid.uuid4()
    other_entity = uuid.uuid4()
    corr_id = f"trace-{make_unique_suffix()}"

    a1 = _make_audit_log(
        pg_session,
        actor_id=user_a.id,
        entity_type="project",
        entity_id=target_entity,
        correlation_id=corr_id,
        created_at=now - timedelta(seconds=10),
    )
    a2 = _make_audit_log(
        pg_session,
        actor_id=user_b.id,
        entity_type="project",
        entity_id=target_entity,
        correlation_id=corr_id,
        created_at=now,
    )
    _make_audit_log(
        pg_session,
        actor_id=user_a.id,
        entity_type="project",
        entity_id=other_entity,
        created_at=now,
    )

    by_entity = pg_session.execute(
        select(AuditLog)
        .where(AuditLog.entity_type == "project", AuditLog.entity_id == target_entity)
        .order_by(AuditLog.created_at.asc())
    ).scalars().all()
    assert [a.id for a in by_entity] == [a1.id, a2.id]

    by_corr = pg_session.execute(
        select(AuditLog)
        .where(AuditLog.correlation_id == corr_id)
        .order_by(AuditLog.created_at.asc())
    ).scalars().all()
    assert [a.id for a in by_corr] == [a1.id, a2.id]
