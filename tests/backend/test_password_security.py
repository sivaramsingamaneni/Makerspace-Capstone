"""Unit tests for password hashing (Argon2id), policy, dummy verify, and opaque tokens."""

import re

import pytest
from app.core.security import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_password_policy,
    verify_and_update_password,
    verify_dummy_password,
    verify_password,
)
from app.services.errors import AuthenticationError, ValidationError
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher


def test_authentication_error_default_message() -> None:
    err = AuthenticationError()
    assert str(err) == "Invalid email or password."


def test_password_policy_boundaries_and_no_secret_leakage() -> None:
    # Exact min and max boundaries accepted
    validate_password_policy("a" * PASSWORD_MIN_LENGTH)
    validate_password_policy("b" * PASSWORD_MAX_LENGTH)
    # Whitespace and unicode preserved (not stripped)
    validate_password_policy("  café ☕ 🚀  ")

    too_short = "short-pw!"
    with pytest.raises(ValidationError) as exc_short:
        validate_password_policy(too_short)
    assert too_short not in str(exc_short.value)

    too_long = "x" * (PASSWORD_MAX_LENGTH + 1)
    with pytest.raises(ValidationError) as exc_long:
        validate_password_policy(too_long)
    assert "xxx" not in str(exc_long.value)


def test_hash_and_verify_argon2id_including_unicode() -> None:
    pw = "  Makerspace café 🔒 2026  "
    h1 = hash_password(pw)
    h2 = hash_password(pw)

    assert h1.startswith("$argon2id$")
    assert h2.startswith("$argon2id$")
    assert h1 != h2  # unique random salt per call

    assert verify_password(pw, h1) is True
    assert verify_password(pw.strip(), h1) is False  # never trims passwords
    assert verify_password("wrong-password-1234", h1) is False


def test_verify_password_handles_malformed_unsupported_and_unusable_hashes() -> None:
    for bad_hash in (
        "",
        "!unusable-system-hash!",
        "not-a-hash",
        "$bcrypt$fake",
        "$argon2id$bad",
    ):
        assert verify_password("valid-test-password-123", bad_hash) is False

    assert verify_password("", hash_password("valid-test-password-123")) is False
    assert (
        verify_password(
            "a" * (PASSWORD_MAX_LENGTH + 1),
            hash_password("valid-test-password-123"),
        )
        is False
    )


def test_verify_and_update_password_detects_rehash_needed() -> None:
    pw = "rehash-test-password-99"
    # Hash with lower-cost Argon2 parameters to trigger rehash recommendation
    weak_hasher = PasswordHash(
        (Argon2Hasher(time_cost=1, memory_cost=8192, parallelism=1),)
    )
    old_hash = weak_hasher.hash(pw)

    ok, new_hash = verify_and_update_password(pw, old_hash)
    assert ok is True
    assert new_hash is not None
    assert new_hash.startswith("$argon2id$")
    assert new_hash != old_hash
    assert verify_password(pw, new_hash) is True

    # Current-parameter hash requires no rehash
    ok_current, update_current = verify_and_update_password(pw, new_hash)
    assert ok_current is True
    assert update_current is None

    # Wrong password returns (False, None)
    assert verify_and_update_password("wrong-password-1234", old_hash) == (False, None)


def test_verify_dummy_password_runs_safely() -> None:
    assert verify_dummy_password("unknown-user-password") is None
    assert verify_dummy_password("") is None
    assert verify_dummy_password("x" * (PASSWORD_MAX_LENGTH + 50)) is None


def test_opaque_token_and_sha256_digest() -> None:
    t1 = generate_opaque_token()
    t2 = generate_opaque_token()
    assert t1 != t2
    assert len(t1) >= 40
    assert re.fullmatch(r"[A-Za-z0-9_-]+", t1)

    d1 = hash_token(t1)
    d2 = hash_token(t1)
    assert d1 == d2  # deterministic for same input
    assert len(d1) == 64
    assert re.fullmatch(r"[0-9a-f]{64}", d1)
    assert d1 != hash_token(t2)

    with pytest.raises(ValueError):
        hash_token("")
