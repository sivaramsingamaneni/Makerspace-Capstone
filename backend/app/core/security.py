"""Password hashing (Argon2id), policy validation, and opaque token utilities."""

import contextlib
import hashlib
import hmac
import secrets

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128

_PASSWORD_HASHER = PasswordHash.recommended()
# Initialized once at module import to keep dummy verification cost consistent.
_DUMMY_PASSWORD_HASH: str = _PASSWORD_HASHER.hash(secrets.token_urlsafe(32))


def validate_password_policy(password: str) -> None:
    """Validate password length bounds without trimming or normalizing input.

    Raises ``ValidationError`` with a safe message that never echoes the password.
    """
    from app.services.errors import ValidationError

    if not isinstance(password, str):
        raise ValidationError("Password must be a string.")
    length = len(password)
    if length < PASSWORD_MIN_LENGTH:
        raise ValidationError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if length > PASSWORD_MAX_LENGTH:
        raise ValidationError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters long.")


def hash_password(password: str) -> str:
    """Validate policy and return an Argon2id encoded password hash."""
    validate_password_policy(password)
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash safely.

    Returns ``False`` for malformed, unsupported, empty, overlong, or unusable hashes.
    """
    if (
        not isinstance(password, str)
        or not isinstance(password_hash, str)
        or not password
        or not password_hash
        or len(password) > PASSWORD_MAX_LENGTH
    ):
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(password, password_hash))
    except (UnknownHashError, ValueError):
        return False


def verify_and_update_password(
    password: str,
    password_hash: str,
) -> tuple[bool, str | None]:
    """Verify password and return a replacement Argon2id hash if rehashing is needed.

    Does not mutate any database record.
    """
    if (
        not isinstance(password, str)
        or not isinstance(password_hash, str)
        or not password
        or not password_hash
        or len(password) > PASSWORD_MAX_LENGTH
    ):
        return False, None
    try:
        verified, updated_hash = _PASSWORD_HASHER.verify_and_update(password, password_hash)
    except (UnknownHashError, ValueError):
        return False, None
    return bool(verified), updated_hash


def verify_dummy_password(password: str) -> None:
    """Execute a dummy Argon2id verification for unknown accounts to reduce timing leaks."""
    candidate = password if isinstance(password, str) and password else "dummy-password"
    if len(candidate) > PASSWORD_MAX_LENGTH:
        candidate = candidate[:PASSWORD_MAX_LENGTH]
    with contextlib.suppress(UnknownHashError, ValueError):
        _PASSWORD_HASHER.verify(candidate, _DUMMY_PASSWORD_HASH)


def generate_opaque_token(num_bytes: int = 32) -> str:
    """Generate a high-entropy URL-safe opaque token using ``secrets``."""
    if num_bytes < 16:
        raise ValueError("num_bytes must be at least 16 for cryptographic tokens.")
    return secrets.token_urlsafe(num_bytes)


def hash_token(token: str) -> str:
    """Return lowercase 64-character SHA-256 hex digest for high-entropy tokens only."""
    if not isinstance(token, str) or not token:
        raise ValueError("Token must be a non-empty string.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_CSRF_DERIVATION_DOMAIN = b"makerspace-v2-csrf-v1"


def derive_csrf_token(raw_session_token: str) -> str:
    """Derive a stable, domain-separated synchronizer CSRF token from the session token.

    Properties (Phase 8.2 / F3):
    - ``raw_session_token`` is a 256-bit secret held strictly in the ``HttpOnly`` cookie.
    - Knowing the derived CSRF token reveals nothing about ``raw_session_token``.
    - Knowing ``token_hash`` or ``csrf_token_hash`` in PostgreSQL reveals nothing about either.
    - Repeated ``GET /api/v1/auth/csrf`` calls across concurrent tabs or React Strict Mode
      return the same valid token without invalidating other tabs.
    """
    if not isinstance(raw_session_token, str) or not raw_session_token:
        raise ValueError("Session token must be a non-empty string.")
    return hmac.new(
        raw_session_token.encode("utf-8"),
        _CSRF_DERIVATION_DOMAIN,
        hashlib.sha256,
    ).hexdigest()
