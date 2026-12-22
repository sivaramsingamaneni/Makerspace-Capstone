"""Tests for Alembic configuration, V2 safety guards, and SQLAlchemy metadata conventions."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from app.core.config import Settings
from app.core.database import (
    NAMING_CONVENTION,
    Base,
    validate_v2_database_target,
    validate_v2_test_database_target,
)
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
VERSIONS_DIR = BACKEND_DIR / "alembic" / "versions"


def test_metadata_naming_convention_is_configured() -> None:
    """Base.metadata defines predictable naming templates for constraints and indexes."""
    convention = Base.metadata.naming_convention
    for key in ("ix", "uq", "ck", "fk", "pk"):
        assert key in convention
        assert convention[key] == NAMING_CONVENTION[key]


def test_alembic_ini_has_no_hardcoded_credentials_or_v1_port() -> None:
    """alembic.ini leaves sqlalchemy.url blank and never references V1 port 5432."""
    content = ALEMBIC_INI.read_text(encoding="utf-8")
    assert "sqlalchemy.url =" in content
    assert "5432" not in content
    assert "password" not in content.lower() or "never hardcode" in content.lower()

    cfg = Config(str(ALEMBIC_INI))
    assert cfg.get_main_option("sqlalchemy.url") == ""


def test_alembic_loads_script_directory_with_single_head() -> None:
    """Alembic configuration loads cleanly and exposes the single latest revision."""
    cfg = Config(str(ALEMBIC_INI))
    script_dir = ScriptDirectory.from_config(cfg)

    assert Path(script_dir.dir).resolve() == (BACKEND_DIR / "alembic").resolve()
    assert VERSIONS_DIR.exists()
    heads = script_dir.get_heads()
    assert len(heads) == 1
    assert heads[0] == "9a9a7e530518"


def test_validate_v2_database_target_allows_v2_only() -> None:
    """Safety guard permits only 127.0.0.1:5433/makerspace_v2."""
    v2_url = URL.create(
        drivername="postgresql+psycopg",
        username="v2_user",
        password="fake",
        host="127.0.0.1",
        port=5433,
        database="makerspace_v2",
    )
    assert validate_v2_database_target(v2_url) is v2_url

    wrong_host_url = URL.create(
        drivername="postgresql+psycopg",
        username="v2_user",
        password="fake",
        host="localhost",
        port=5433,
        database="makerspace_v2",
    )
    with pytest.raises(RuntimeError, match="127.0.0.1"):
        validate_v2_database_target(wrong_host_url)

    v1_port_url = URL.create(
        drivername="postgresql+psycopg",
        username="v1_user",
        password="fake",
        host="127.0.0.1",
        port=5432,
        database="makerspace_v2",
    )
    with pytest.raises(RuntimeError, match="5433"):
        validate_v2_database_target(v1_port_url)

    unexpected_port_url = URL.create(
        drivername="postgresql+psycopg",
        username="v2_user",
        password="fake",
        host="127.0.0.1",
        port=5499,
        database="makerspace_v2",
    )
    with pytest.raises(RuntimeError, match="5433"):
        validate_v2_database_target(unexpected_port_url)

    wrong_db_url = URL.create(
        drivername="postgresql+psycopg",
        username="other_user",
        password="fake",
        host="127.0.0.1",
        port=5433,
        database="makerspace_v1",
    )
    with pytest.raises(RuntimeError, match="makerspace_v2"):
        validate_v2_database_target(wrong_db_url)

    test_db_url = URL.create(
        drivername="postgresql+psycopg",
        username="test_user",
        password="fake",
        host="127.0.0.1",
        port=5433,
        database="makerspace_v2_test",
    )
    with pytest.raises(RuntimeError, match="makerspace_v2"):
        validate_v2_database_target(test_db_url)


def test_validate_v2_test_database_target_allows_test_db_only() -> None:
    """Test target guard permits only 127.0.0.1:5433/makerspace_v2_test."""
    valid_test_url = URL.create(
        drivername="postgresql+psycopg",
        username="test_user",
        password="fake",
        host="127.0.0.1",
        port=5433,
        database="makerspace_v2_test",
    )
    assert validate_v2_test_database_target(valid_test_url) is valid_test_url

    for bad_host, bad_port, bad_db, match in (
        ("localhost", 5433, "makerspace_v2_test", "127.0.0.1"),
        ("127.0.0.1", 5432, "makerspace_v2_test", "5433"),
        ("127.0.0.1", 5433, "makerspace_v2", "makerspace_v2_test"),
        ("127.0.0.1", 5433, "arbitrary_db", "makerspace_v2_test"),
    ):
        bad_url = URL.create(
            drivername="postgresql+psycopg",
            username="test_user",
            password="fake",
            host=bad_host,
            port=bad_port,
            database=bad_db,
        )
        with pytest.raises(RuntimeError, match=match):
            validate_v2_test_database_target(bad_url)


def test_test_database_url_fails_closed_when_missing() -> None:
    """test_database_url never falls back to app DB settings when unset."""
    settings = Settings(
        _env_file=None,
        postgres_db="makerspace_v2",
        postgres_user="v2_user",
        postgres_password="fake-app-password",
        test_postgres_db=None,
        test_postgres_user=None,
        test_postgres_password=None,
    )
    with pytest.raises(ValueError, match="TEST_POSTGRES_DB"):
        _ = settings.test_database_url
