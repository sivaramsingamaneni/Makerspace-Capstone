"""Focused unit tests for auth settings, rate limiter, and response schemas."""

import uuid
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.rate_limit import LoginRateLimiter
from app.schemas.auth import AuthUserResponse, LoginResponse, MeResponse


def test_cookie_settings_dev_vs_production() -> None:
    dev = Settings(_env_file=None, environment="development")
    assert dev.is_production is False
    assert dev.effective_cookie_secure is False
    assert dev.effective_cookie_name == "ms_session"
    assert dev.cookie_samesite == "lax"

    prod = Settings(_env_file=None, environment="production")
    assert prod.is_production is True
    assert prod.effective_cookie_secure is True
    assert prod.effective_cookie_name == "__Host-ms_session"
    assert prod.cookie_samesite == "lax"


def test_login_rate_limiter_sliding_window_and_bounded_keys() -> None:
    limiter = LoginRateLimiter(max_keys=2)
    assert limiter.is_limited("k1", max_attempts=2, window_seconds=60) is False
    limiter.record_failure("k1", window_seconds=60)
    assert limiter.is_limited("k1", max_attempts=2, window_seconds=60) is False
    limiter.record_failure("k1", window_seconds=60)
    assert limiter.is_limited("k1", max_attempts=2, window_seconds=60) is True

    # Bounded capacity evicts oldest key when full
    limiter.record_failure("k2", window_seconds=60)
    limiter.record_failure("k3", window_seconds=60)
    assert len(limiter._attempts) <= 2

    limiter.clear_key("k3")
    assert limiter.is_limited("k3", max_attempts=1, window_seconds=60) is False
    limiter.reset()
    assert len(limiter._attempts) == 0


def test_auth_response_schemas_exclude_secret_fields() -> None:
    now = datetime.now(UTC)
    user = AuthUserResponse(
        id=uuid.uuid4(),
        email="alice@example.com",
        full_name="Alice",
        is_active=True,
    )
    login_resp = LoginResponse(
        user=user,
        csrf_token="csrf-test-token",
        idle_expires_at=now + timedelta(minutes=60),
        absolute_expires_at=now + timedelta(hours=24),
    )
    me_resp = MeResponse(
        user=user,
        roles=["student"],
        permissions=["booking.create"],
        idle_expires_at=now + timedelta(minutes=60),
        absolute_expires_at=now + timedelta(hours=24),
    )
    for dumped in (login_resp.model_dump(), me_resp.model_dump()):
        flat = str(dumped).lower()
        assert "password_hash" not in flat
        assert "token_hash" not in flat
        assert "csrf_token_hash" not in flat
