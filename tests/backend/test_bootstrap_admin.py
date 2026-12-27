"""Focused unit tests for Phase 7.6 initial admin bootstrap and .env.example coverage."""

from pathlib import Path
from unittest.mock import patch

from app.cli.bootstrap_admin import main as bootstrap_main
from app.cli.sync_permissions import main as sync_main
from app.core.config import Settings
from app.core.permissions import PERM_INVENTORY_BROWSE, PERM_INVENTORY_MANAGE
from app.services.bootstrap import ALL_CANONICAL_PERMISSIONS


def test_all_canonical_permissions_count_and_format() -> None:
    assert len(ALL_CANONICAL_PERMISSIONS) == 27
    assert len(set(ALL_CANONICAL_PERMISSIONS)) == 27
    assert ALL_CANONICAL_PERMISSIONS.count(PERM_INVENTORY_BROWSE) == 1
    assert ALL_CANONICAL_PERMISSIONS.count(PERM_INVENTORY_MANAGE) == 1
    for code in ALL_CANONICAL_PERMISSIONS:
        assert "." in code
        assert ":" not in code
        assert code == code.lower()


def test_bootstrap_cli_rejects_empty_inputs_and_password_mismatch() -> None:
    assert bootstrap_main(["--email", "   ", "--full-name", "Admin"]) == 1
    assert bootstrap_main(["--email", "admin@example.edu", "--full-name", "   "]) == 1

    with patch("app.cli.bootstrap_admin.getpass.getpass", side_effect=["abc123456789", "diff"]):
        assert bootstrap_main(["--email", "admin@example.edu", "--full-name", "Admin"]) == 1


def test_sync_permissions_cli_rejects_blank_role_name() -> None:
    assert sync_main(["--role-name", "   "]) == 1


def test_env_example_documents_optional_auth_and_cors_settings() -> None:
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    content = env_example.read_text(encoding="utf-8")
    for key in (
        "ENVIRONMENT=",
        "DEBUG=",
        "SESSION_IDLE_MINUTES=",
        "SESSION_ABSOLUTE_HOURS=",
        "SESSION_ACTIVITY_THROTTLE_MINUTES=",
        "SESSION_COOKIE_NAME=",
        "COOKIE_SAMESITE=",
        "ALLOWED_ORIGINS=",
        "LOGIN_RATE_LIMIT_MAX_ATTEMPTS=",
        "LOGIN_RATE_LIMIT_WINDOW_SECONDS=",
    ):
        assert key in content

    # Safe defaults parse cleanly without a .env file
    s = Settings(_env_file=None, environment="development")
    assert s.effective_cookie_secure is False
    assert s.login_rate_limit_max_attempts == 5
