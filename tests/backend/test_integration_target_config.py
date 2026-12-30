"""Offline integration safety boundaries with SQL and ASGI doubles."""

import importlib.util
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest
from app.api.health import get_database_ping
from app.cli import bootstrap_admin, sync_permissions
from app.cli import integration as cli
from app.core import config, database, integration
from app.core.integration import DATABASE, OWNER, REVISION, RUNTIME, IntegrationError
from fastapi.testclient import TestClient
from sqlalchemy import Engine

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def profile(monkeypatch, tmp_path):
    for key in tuple(integration.os.environ):
        if key.startswith(("PG", "INTEGRATION_")) or key in (
            "DATABASE_URL",
            "DB_URL",
            "SQLALCHEMY_URL",
            "SQLALCHEMY_DATABASE_URI",
            "UV_ENV_FILE",
        ):
            monkeypatch.delenv(key)
    monkeypatch.setenv("APP_DB_TARGET", "integration")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for prefix, user in (
        ("INTEGRATION_POSTGRES", OWNER),
        ("INTEGRATION_RUNTIME_POSTGRES", RUNTIME),
    ):
        for field, value in (
            ("HOST", "127.0.0.1"),
            ("PORT", "5434"),
            ("DB", DATABASE),
            ("USER", user),
            ("PASSWORD", "offline-fixture-password"),
        ):
            monkeypatch.setenv(f"{prefix}_{field}", value)
    monkeypatch.setenv("INTEGRATION_ALLOWED_ORIGINS", '["http://127.0.0.1:4400"]')
    monkeypatch.setenv(
        "INTEGRATION_DOCUMENT_STORAGE_DIR",
        str(integration.integration_root() / "documents"),
    )
    monkeypatch.setenv(
        "INTEGRATION_VECTOR_INDEX_DIR", str(integration.integration_root() / "index")
    )


@pytest.mark.parametrize("value", (None, "", "main", "testing"))
def test_marker_is_required(profile, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("APP_DB_TARGET")
    else:
        monkeypatch.setenv("APP_DB_TARGET", value)
    with pytest.raises(IntegrationError, match="explicit integration"):
        integration.integration_url("integration", "runtime")


@pytest.mark.parametrize("argv", (["serve"], ["seed-auth", "--target", "test"]))
def test_cli_requires_explicit_target(argv):
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2


@pytest.mark.parametrize("field", ("HOST", "PORT", "DB", "USER", "PASSWORD"))
@pytest.mark.parametrize(
    "role,prefix",
    (
        ("owner", "INTEGRATION_POSTGRES"),
        ("runtime", "INTEGRATION_RUNTIME_POSTGRES"),
    ),
)
def test_missing_fields_cannot_fall_back(
    profile, monkeypatch, tmp_path, field, role, prefix
):
    synthetic_dotenv = tmp_path / "synthetic.env"
    synthetic_dotenv.write_text(
        f"{prefix}_{field}=stale-synthetic-value\n", encoding="utf-8"
    )
    monkeypatch.setitem(config.Settings.model_config, "env_file", synthetic_dotenv)
    monkeypatch.delenv(f"{prefix}_{field}")
    monkeypatch.setenv(f"POSTGRES_{field}", "ordinary-fixture")
    monkeypatch.setenv(f"TEST_POSTGRES_{field}", "test-fixture")
    with pytest.raises(IntegrationError, match="All five"):
        integration.integration_url("integration", role)


@pytest.mark.parametrize(
    "field,value",
    (
        ("HOST", "localhost"),
        ("PORT", "5433"),
        ("DB", "makerspace_v2_test"),
        ("USER", OWNER),
    ),
)
def test_wrong_endpoint_or_runtime_role_is_refused(profile, monkeypatch, field, value):
    monkeypatch.setenv(f"INTEGRATION_RUNTIME_POSTGRES_{field}", value)
    with pytest.raises(IntegrationError, match="does not match"):
        integration.integration_url("integration", "runtime")


@pytest.mark.parametrize(
    "name",
    (
        "PGHOSTADDR",
        "PGSERVICE",
        "PGOPTIONS",
        "DATABASE_URL",
        "INTEGRATION_OWNER_DSN",
        "UV_ENV_FILE",
    ),
)
def test_ambient_overrides_are_rejected(profile, monkeypatch, name):
    monkeypatch.setenv(name, "offline-fixture")
    with pytest.raises(IntegrationError, match="overrides"):
        integration.integration_url("integration", "owner")


@pytest.mark.parametrize(
    "origins",
    (
        '["*"]',
        '["https://example.invalid:4400"]',
        '["http://localhost:4400/path"]',
        '["http://any@localhost:4400"]',
        "[]",
        "oops",
    ),
)
def test_only_exact_loopback_origins(profile, monkeypatch, origins):
    monkeypatch.setenv("INTEGRATION_ALLOWED_ORIGINS", origins)
    with pytest.raises(IntegrationError, match="exact loopback"):
        integration.integration_settings("integration")


def test_stale_main_environment_and_dotenv_are_not_loaded(
    profile, monkeypatch, tmp_path
):
    synthetic = tmp_path / "synthetic.env"
    synthetic.write_text("SESSION_COOKIE_NAME=stale\n", encoding="utf-8")
    monkeypatch.setitem(config.Settings.model_config, "env_file", synthetic)
    monkeypatch.setenv("SESSION_COOKIE_NAME", "ordinary-cookie")
    monkeypatch.setenv("POSTGRES_DB", "ordinary-db")
    settings = integration.integration_settings("integration")
    assert settings.postgres_db is None
    assert settings.effective_cookie_name == "ms_integration_session"
    assert not settings.effective_cookie_secure
    assert settings.effective_allowed_origins == ["http://127.0.0.1:4400"]


def test_storage_denies_ordinary_location_and_symlink_alias(
    profile, monkeypatch, tmp_path
):
    original = integration.integration_root() / "documents"
    ordinary = tmp_path / "ordinary-documents"
    ordinary.mkdir()
    monkeypatch.setenv("INTEGRATION_DOCUMENT_STORAGE_DIR", str(ordinary))
    with pytest.raises(IntegrationError, match="dedicated"):
        integration.integration_settings("integration")
    original.parent.mkdir()
    try:
        original.symlink_to(ordinary, target_is_directory=True)
    except OSError:
        # Managed Windows may disallow symlink creation. Use the resolved alias result.
        resolve = Path.resolve
        monkeypatch.setattr(
            Path,
            "resolve",
            lambda path, *a, **kw: (
                ordinary if path == original else resolve(path, *a, **kw)
            ),
        )
    monkeypatch.setenv("INTEGRATION_DOCUMENT_STORAGE_DIR", str(original))
    with pytest.raises(IntegrationError, match="dedicated"):
        integration.integration_settings("integration")


@pytest.mark.parametrize(
    "cli_main,args",
    (
        (
            bootstrap_admin.main,
            ["--email", "synthetic@example.edu", "--full-name", "Synthetic"],
        ),
        (sync_permissions.main, []),
    ),
)
def test_ordinary_clis_refuse_integration_marker(profile, cli_main, args, monkeypatch):
    monkeypatch.setattr(
        bootstrap_admin, "get_session_factory", Mock(side_effect=AssertionError)
    )
    monkeypatch.setattr(
        sync_permissions, "get_session_factory", Mock(side_effect=AssertionError)
    )
    assert cli_main(args) == 1


def _mock_engine(identity, revisions=(REVISION,)):
    engine = MagicMock(spec=Engine)
    connection = engine.connect.return_value.__enter__.return_value
    connection.execute.return_value.one.return_value = identity
    connection.execute.return_value.scalars.return_value.all.return_value = list(
        revisions
    )
    return engine, connection


@pytest.mark.parametrize(
    "identity", ((DATABASE, RUNTIME, OWNER), ("wrong", OWNER, OWNER))
)
def test_owner_identity_precedes_metadata_read(profile, monkeypatch, identity):
    engine, connection = _mock_engine(identity)
    monkeypatch.setattr(integration, "create_engine", Mock(return_value=engine))
    with pytest.raises(IntegrationError, match="identity"):
        integration.verify_owner_revision(
            integration.integration_url("integration", "owner")
        )
    assert connection.execute.call_count == 1
    engine.dispose.assert_called_once()


@pytest.mark.parametrize("revisions", ((), ("wrong",), (REVISION, "other")))
def test_revision_must_be_exact(profile, monkeypatch, revisions):
    engine, connection = _mock_engine((DATABASE, OWNER, OWNER), revisions)
    monkeypatch.setattr(integration, "create_engine", Mock(return_value=engine))
    with pytest.raises(IntegrationError, match="revision"):
        integration.verify_owner_revision(
            integration.integration_url("integration", "owner")
        )
    assert connection.execute.call_count == 2
    engine.dispose.assert_called_once()


def test_physical_connection_guards_each_connect_event(profile, monkeypatch):
    engine = Mock(spec=Engine)
    monkeypatch.setattr(integration, "create_engine", Mock(return_value=engine))
    register = Mock(side_effect=lambda *_a: lambda fn: fn)
    monkeypatch.setattr(integration.event, "listens_for", register)
    # Capture the callback registered by the decorator.
    callbacks = []
    register.side_effect = lambda *_a: callbacks.append
    assert (
        integration.integration_runtime_engine(
            integration.integration_url("integration", "runtime")
        )
        is engine
    )
    [check] = callbacks
    assert register.call_args.args == (engine, "connect")
    for identity, allowed in (
        ((DATABASE, RUNTIME, RUNTIME), True),
        ((DATABASE, RUNTIME, OWNER), False),
    ):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = identity
        if allowed:
            check(connection, None)
            connection.rollback.assert_called_once()
            connection.close.assert_not_called()
        else:
            with pytest.raises(IntegrationError):
                check(connection, None)
            connection.close.assert_called_once()
        cursor.execute.assert_called_once_with(integration.IDENTITY_SQL)


def test_engine_app_health_binding_and_offline_openapi(profile, monkeypatch):
    engine, connection = _mock_engine((DATABASE, RUNTIME, RUNTIME))
    monkeypatch.setattr(
        database, "get_engine", Mock(side_effect=AssertionError("ordinary engine"))
    )
    monkeypatch.setattr(
        database,
        "get_session_factory",
        Mock(side_effect=AssertionError("ordinary session")),
    )
    settings = integration.integration_settings("integration")
    app = cli.build_server_app(settings, engine)
    assert app.dependency_overrides[config.get_settings]() is settings
    assert "/api/v1/inventory/resources" in app.openapi()["paths"]
    engine.connect.assert_not_called()
    gen = app.dependency_overrides[database.get_db]()
    try:
        assert next(gen).get_bind() is engine
    finally:
        gen.close()
    assert app.dependency_overrides[get_database_ping]() is not database.ping_database
    with TestClient(app) as client:
        assert client.get("/api/v1/health/db").status_code == 200
        allowed = client.options(
            "/api/v1/inventory/resources",
            headers={
                "Origin": "http://127.0.0.1:4400",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Idempotency-Key,X-CSRF-Token",
            },
        )
        assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:4400"
        assert allowed.headers["access-control-allow-credentials"] == "true"
        denied = client.options(
            "/api/v1/inventory/resources",
            headers={
                "Origin": "http://127.0.0.1:4401",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert denied.status_code == 400
    assert connection.execute.call_count == 2
    engine.dispose.assert_called_once()


def test_cached_ordinary_settings_cannot_leak_to_integration(profile, monkeypatch):
    monkeypatch.setenv("POSTGRES_DB", "makerspace_v2")
    config._get_ordinary_settings.cache_clear()
    try:
        monkeypatch.delenv("APP_DB_TARGET")
        ordinary = config.get_settings()
        assert config.get_settings() is ordinary
        monkeypatch.setenv("APP_DB_TARGET", "integration")
        with pytest.raises(RuntimeError, match="guarded entrypoint"):
            config.get_settings()
        settings = integration.integration_settings("integration")
        assert settings.postgres_db is None
        assert settings.effective_cookie_name == "ms_integration_session"
    finally:
        config._get_ordinary_settings.cache_clear()


def test_startup_rejects_wrong_identity_and_disposes_engine(profile):
    engine, _ = _mock_engine((DATABASE, OWNER, OWNER))
    app = cli.build_server_app(integration.integration_settings("integration"), engine)
    with pytest.raises(IntegrationError, match="lifespan"), TestClient(app):
        pytest.fail("wrong runtime identity accepted traffic")
    engine.dispose.assert_called_once()


def test_operator_lock_prevents_overlap_and_releases_on_error(profile):
    with pytest.raises(ValueError), integration.integration_lock():
        with (
            pytest.raises(IntegrationError, match="owns"),
            integration.integration_lock(),
        ):
            pytest.fail("overlapping operation accepted")
        raise ValueError
    with integration.integration_lock():
        pass


def test_each_server_attempt_requires_fresh_owner_revision(profile, monkeypatch):
    preflight = Mock(side_effect=IntegrationError("revision mismatch"))
    factory = Mock(side_effect=AssertionError("runtime engine started"))
    monkeypatch.setattr(cli, "verify_owner_revision", preflight)
    monkeypatch.setattr(cli, "integration_runtime_engine", factory)
    argv = ["serve", "--target", "integration"]
    assert cli.main(argv) == 1
    assert cli.main(argv) == 1
    assert preflight.call_count == 2
    factory.assert_not_called()


def test_matching_revision_starts_only_a_bound_runtime_profile(profile, monkeypatch):
    launcher = Mock()
    engine = Mock()
    monkeypatch.setattr(cli, "verify_owner_revision", Mock())
    monkeypatch.setattr(cli, "integration_runtime_engine", Mock(return_value=engine))
    monkeypatch.setattr(cli, "build_server_app", launcher)
    server = Mock(started=True)
    monkeypatch.setattr(cli.uvicorn, "Server", Mock(return_value=server))
    monkeypatch.setattr(cli.uvicorn, "Config", Mock())
    # Restore environment keys through monkeypatch after the launcher scrubs them.
    assert cli.main(["serve", "--target", "integration"]) == 0
    assert "INTEGRATION_POSTGRES_PASSWORD" not in integration.os.environ
    assert cli.integration_runtime_engine.call_args.args[0].username == RUNTIME
    assert cli.uvicorn.Config.call_args.kwargs == {
        "host": "127.0.0.1",
        "port": 8000,
        "workers": 1,
        "lifespan": "on",
        "reload": False,
    }
    server.run.assert_called_once()
    engine.dispose.assert_called_once()


def test_seed_rolls_back_and_repeat_does_not_prompt(profile, monkeypatch):
    engine = Mock()
    session = MagicMock()
    txn = session.begin.return_value
    monkeypatch.setattr(cli, "integration_runtime_engine", Mock(return_value=engine))
    monkeypatch.setattr(
        cli,
        "Session",
        Mock(return_value=MagicMock(**{"__enter__.return_value": session})),
    )
    monkeypatch.setattr(cli, "verify_identity", Mock())
    read = Mock(return_value={key: "test-" + key for key, _, _ in cli.ACTORS})
    monkeypatch.setattr(cli, "_read_passwords", read)
    monkeypatch.setattr(cli, "provision_initial_admin", Mock(return_value=Mock(id=1)))
    monkeypatch.setattr(cli, "_create_actor", Mock(side_effect=ValueError))
    session.scalar.return_value = None
    with pytest.raises(ValueError):
        cli._seed_auth("integration")
    # Session.begin owns rollback on an exception leaving the transaction context.
    assert txn.__exit__.call_args.args[0] is ValueError
    assert read.call_count == 1
    session.scalar.return_value = Mock()
    with pytest.raises(IntegrationError, match="One-shot seed refused"):
        cli._seed_auth("integration")
    assert read.call_count == 1
    assert engine.dispose.call_count == 2


def _alembic_module():
    from alembic.config import Config

    spec = importlib.util.spec_from_file_location(
        "integration_alembic_env", ROOT / "backend/alembic/env.py"
    )
    module = importlib.util.module_from_spec(spec)
    ctx = MagicMock()
    ctx.config = Config()
    ctx.config.cmd_opts = Namespace(x=[])
    ctx.get_x_argument.return_value = {"target": "integration"}
    # Refuse the offline branch during import, then exercise its loaded helpers.
    with (
        patch("alembic.context", ctx),
        pytest.raises(IntegrationError, match="not offline SQL"),
    ):
        spec.loader.exec_module(module)
    return module, ctx


def test_alembic_target_conflicts_and_url_overrides(profile, monkeypatch):
    module, _ = _alembic_module()
    assert module.resolve_safe_v2_url("integration").username == OWNER
    with pytest.raises(RuntimeError):
        module.resolve_safe_v2_url("test")
    with pytest.raises(RuntimeError, match="Do not override"):
        module.resolve_safe_v2_url("integration", configured_url="postgresql://fixture")
    monkeypatch.setenv("INTEGRATION_POSTGRES_USER", RUNTIME)
    with pytest.raises(IntegrationError):
        module.resolve_safe_v2_url("integration")
    monkeypatch.delenv("APP_DB_TARGET")
    with pytest.raises(IntegrationError):
        module.resolve_safe_v2_url("integration")


def test_alembic_verifies_same_live_connection_before_ddl(profile, monkeypatch):
    module, ctx = _alembic_module()
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value
    conn.execute.return_value.one.return_value = DATABASE, RUNTIME, RUNTIME
    monkeypatch.setattr(module, "create_engine", Mock(return_value=engine))
    with pytest.raises(IntegrationError, match="owner identity"):
        module.run_migrations_online()
    ctx.run_migrations.assert_not_called()
    engine.dispose.assert_called_once()
    conn.execute.return_value.one.return_value = DATABASE, OWNER, OWNER
    module.run_migrations_online()
    assert ctx.configure.call_args.kwargs["connection"] is conn
    ctx.run_migrations.assert_called_once()
    assert engine.dispose.call_count == 2
