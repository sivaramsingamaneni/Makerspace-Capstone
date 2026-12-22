"""Runtime PostgreSQL 15 tests for UserSession & runtime role grants (Phase 7.4.1.2)."""

import hashlib
import secrets
from collections.abc import Generator
from datetime import timedelta

import pytest
from app.core.config import get_settings
from app.core.database import validate_v2_test_database_target
from app.models import User, UserSession
from conftest import assert_pg_integrity_error, make_user, utc_now
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session


def _sha256_hex(raw: str | None = None) -> str:
    return hashlib.sha256((raw or secrets.token_urlsafe(32)).encode("utf-8")).hexdigest()


def _make_session(
    session: Session,
    *,
    user_id,
    token_hash: str | None = None,
    csrf_token_hash: str | None = None,
    created_at=None,
    last_activity_at=None,
    idle_expires_at=None,
    absolute_expires_at=None,
    revoked_at=None,
    revoked_reason: str | None = None,
) -> UserSession:
    now = created_at or utc_now().replace(microsecond=0)
    row = UserSession(
        user_id=user_id,
        token_hash=token_hash or _sha256_hex(),
        csrf_token_hash=csrf_token_hash or _sha256_hex(),
        created_at=now,
        last_activity_at=last_activity_at or now,
        idle_expires_at=idle_expires_at or (now + timedelta(minutes=60)),
        absolute_expires_at=absolute_expires_at or (now + timedelta(hours=24)),
        revoked_at=revoked_at,
        revoked_reason=revoked_reason,
    )
    session.add(row)
    session.flush()
    return row


def test_valid_session_creation_and_duplicate_token_hash_rejected(pg_session: Session) -> None:
    """Valid session persists; duplicate token_hash fails with 23505."""
    user = make_user(pg_session)
    tok = _sha256_hex()
    s1 = _make_session(pg_session, user_id=user.id, token_hash=tok)
    assert s1.id is not None

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(pg_session, user_id=user.id, token_hash=tok)
    assert_pg_integrity_error(
        exc_info, sqlstate="23505", constraint_name="uq_user_sessions_token_hash"
    )


def test_invalid_token_and_csrf_hash_formats_rejected(pg_session: Session) -> None:
    """Non-64-char or non-lowercase-hex hashes are rejected by CHECK constraints."""
    user = make_user(pg_session)

    for bad_hash in ("not-hex", "A" * 64, "a" * 63):
        with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
            _make_session(pg_session, user_id=user.id, token_hash=bad_hash)
        assert_pg_integrity_error(
            exc_info, sqlstate="23514", constraint_name="ck_user_sessions_token_hash_hex64"
        )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(pg_session, user_id=user.id, csrf_token_hash="G" * 64)
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_user_sessions_csrf_token_hash_hex64"
    )


def test_expiry_and_revocation_constraints(pg_session: Session) -> None:
    """Verify idle/absolute expiry, last_activity, and revocation CHECK constraints."""
    user = make_user(pg_session)
    now = utc_now().replace(microsecond=0)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(
            pg_session, user_id=user.id, created_at=now, idle_expires_at=now
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_user_sessions_idle_after_created"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(
            pg_session,
            user_id=user.id,
            created_at=now,
            idle_expires_at=now + timedelta(hours=2),
            absolute_expires_at=now + timedelta(hours=1),
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_user_sessions_idle_within_absolute"
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(
            pg_session,
            user_id=user.id,
            created_at=now,
            revoked_at=None,
            revoked_reason="logout",
        )
    assert_pg_integrity_error(
        exc_info,
        sqlstate="23514",
        constraint_name="ck_user_sessions_revoked_reason_consistency",
    )

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        _make_session(
            pg_session,
            user_id=user.id,
            created_at=now,
            revoked_at=now - timedelta(seconds=1),
            revoked_reason="logout",
        )
    assert_pg_integrity_error(
        exc_info, sqlstate="23514", constraint_name="ck_user_sessions_revoked_after_created"
    )


def test_user_fk_restrict_and_partial_indexes_present(pg_session: Session) -> None:
    """Deleting a user with sessions is restricted; partial indexes exist in pg_indexes."""
    user = make_user(pg_session)
    _make_session(pg_session, user_id=user.id)

    with pytest.raises(IntegrityError) as exc_info, pg_session.begin_nested():
        pg_session.execute(delete(User).where(User.id == user.id))
        pg_session.flush()
    assert_pg_integrity_error(
        exc_info, sqlstate="23503", constraint_name="fk_user_sessions_user_id_users"
    )

    idx_names = pg_session.execute(
        text(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname = 'public' AND tablename = 'user_sessions'"
        )
    ).scalars().all()
    assert "ix_user_sessions_user_active" in idx_names
    assert "ix_user_sessions_expiry_sweep" in idx_names


@pytest.fixture(scope="module")
def rt_engine() -> Generator[Engine, None, None]:
    url = validate_v2_test_database_target(get_settings().test_runtime_database_url)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


def test_runtime_role_user_sessions_privileges(rt_engine: Engine, pg_engine: Engine) -> None:
    """Runtime role has SELECT, INSERT, UPDATE on user_sessions; DELETE/TRUNCATE return 42501."""
    user_id = None
    session_id = None
    try:
        with Session(rt_engine) as rt:
            u = make_user(rt)
            s = _make_session(rt, user_id=u.id)
            s.revoked_at = utc_now().replace(microsecond=0)
            s.revoked_reason = "logout"
            rt.commit()
            user_id, session_id = u.id, s.id

        with Session(rt_engine) as check:
            loaded = check.execute(
                select(UserSession).where(UserSession.id == session_id)
            ).scalar_one()
            assert loaded.revoked_reason == "logout"

        for sql in (
            "DELETE FROM public.user_sessions WHERE false",
            "TRUNCATE TABLE public.user_sessions",
        ):
            with pytest.raises(ProgrammingError) as exc_info, rt_engine.connect() as conn:
                conn.execute(text(sql))
                conn.commit()
            assert exc_info.value.orig is not None
            assert exc_info.value.orig.sqlstate == "42501"
    finally:
        if user_id is not None:
            with Session(pg_engine) as cleanup:
                cleanup.execute(delete(UserSession).where(UserSession.user_id == user_id))
                cleanup.execute(delete(User).where(User.id == user_id))
                cleanup.commit()
