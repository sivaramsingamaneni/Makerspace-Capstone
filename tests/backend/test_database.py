"""Unit tests for PostgreSQL configuration, SQLAlchemy setup, and DB readiness."""

from unittest.mock import MagicMock, patch

import pytest
from app.api import health as health_module
from app.core import config as config_module
from app.core import database as database_module
from app.main import app, create_app
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

client = TestClient(app)


def test_database_url_construction() -> None:
    """URL is built with postgresql+psycopg driver and configured fields."""
    settings = config_module.Settings(
        _env_file=None,
        postgres_host="127.0.0.1",
        postgres_port=5433,
        postgres_db="makerspace_v2",
        postgres_user="v2_user",
        postgres_password=SecretStr("plainpassword"),
    )

    url = settings.database_url

    assert url.drivername == "postgresql+psycopg"
    assert url.host == "127.0.0.1"
    assert url.port == 5433
    assert url.database == "makerspace_v2"
    assert url.username == "v2_user"
    assert url.password == "plainpassword"


def test_database_url_escapes_special_characters_in_password() -> None:
    """Special characters in passwords are safely encoded by URL.create()."""
    raw_password = "p@ss:/#word?% 123"
    settings = config_module.Settings(
        _env_file=None,
        postgres_host="127.0.0.1",
        postgres_port=5433,
        postgres_db="makerspace_v2",
        postgres_user="v2_user",
        postgres_password=SecretStr(raw_password),
    )

    rendered = settings.database_url.render_as_string(hide_password=False)

    assert raw_password not in rendered
    assert settings.database_url.password == raw_password
    assert "p%40ss%3A%2F%23word%3F%25 123" in rendered


def test_database_url_missing_configuration_raises() -> None:
    """Missing required database settings raise ValueError naming missing keys."""
    settings = config_module.Settings(
        _env_file=None,
        postgres_db=None,
        postgres_user="v2_user",
        postgres_password=None,
    )

    with pytest.raises(ValueError, match="POSTGRES_DB") as exc_info:
        _ = settings.database_url

    assert "POSTGRES_PASSWORD" in str(exc_info.value)
    assert "v2_user" not in str(exc_info.value)


def test_lazy_engine_initialization_and_pooling() -> None:
    """Engine is not created during app creation and is lazily cached with pooling."""
    database_module.get_engine.cache_clear()
    database_module.get_session_factory.cache_clear()
    fake_settings = config_module.Settings(
        _env_file=None,
        postgres_host="127.0.0.1",
        postgres_port=5433,
        postgres_db="makerspace_v2",
        postgres_user="v2_user",
        postgres_password=SecretStr("unit-test-only"),
    )
    fake_engine = MagicMock()

    with (
        patch.object(database_module, "get_settings", return_value=fake_settings),
        patch.object(database_module, "create_engine", return_value=fake_engine) as mock_create,
    ):
        _ = create_app()
        mock_create.assert_not_called()

        engine_one = database_module.get_engine()
        engine_two = database_module.get_engine()

        assert engine_one is fake_engine
        assert engine_two is fake_engine
        mock_create.assert_called_once()
        _, kwargs = mock_create.call_args
        assert kwargs["pool_pre_ping"] is True
        assert kwargs["pool_size"] == 5
        assert kwargs["max_overflow"] == 10

    database_module.get_engine.cache_clear()
    database_module.get_session_factory.cache_clear()


def test_get_db_closes_session_on_normal_and_error_paths() -> None:
    """get_db yields a session and always closes it, even when an exception occurs."""
    mock_session = MagicMock()
    mock_factory = MagicMock(return_value=mock_session)

    with patch.object(database_module, "get_session_factory", return_value=mock_factory):
        gen = database_module.get_db()
        yielded = next(gen)
        assert yielded is mock_session
        mock_session.close.assert_not_called()
        with pytest.raises(StopIteration):
            next(gen)
        mock_session.close.assert_called_once()

    mock_session.reset_mock()
    with patch.object(database_module, "get_session_factory", return_value=mock_factory):
        gen = database_module.get_db()
        _ = next(gen)
        with pytest.raises(RuntimeError, match="boom"):
            gen.throw(RuntimeError("boom"))
        mock_session.close.assert_called_once()


def test_database_health_endpoint_ok() -> None:
    """GET /api/v1/health/db returns HTTP 200 when ping_database succeeds."""
    with patch.object(health_module, "ping_database", return_value=None):
        response = client.get("/api/v1/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_database_health_endpoint_unavailable_masks_details() -> None:
    """GET /api/v1/health/db returns HTTP 503 without leaking secrets or error details."""
    secret_error = OperationalError(
        "SELECT 1",
        {},
        Exception("secret-password-should-not-leak"),
    )
    with patch.object(health_module, "ping_database", side_effect=secret_error):
        response = client.get("/api/v1/health/db")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable"}
    assert "secret-password-should-not-leak" not in response.text


def test_liveness_endpoint_independent_of_database_availability() -> None:
    """GET /api/v1/health returns HTTP 200 even when database connectivity fails."""
    with patch.object(health_module, "ping_database", side_effect=RuntimeError("db down")):
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "makerspace-v2-backend",
        "version": "0.1.0",
    }
