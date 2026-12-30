"""Fixed local integration profile, identity checks, and operator coordination."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic_settings import SettingsConfigDict
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, integration_home

HOST = "127.0.0.1"
PORT = 5434
DATABASE = "makerspace_v2_integration"
OWNER = "makerspace_v2_integration_user"
RUNTIME = "makerspace_v2_integration_runtime"
REVISION = "d5e2a8c1f409"
IDENTITY_SQL = "SELECT current_database(), current_user, session_user"

DatabaseRole = Literal["owner", "runtime"]


class IntegrationError(RuntimeError):
    """A diagnostic safe to show without printing connection or config values."""


class IntegrationSettings(Settings):
    """Explicit settings assembled only from validated integration inputs."""

    model_config = SettingsConfigDict(env_file=None, frozen=True)
    allowed_origins: tuple[str, ...]

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        return (init_settings,)


def require_integration_target(target: str | None) -> None:
    if target != "integration" or os.environ.get("APP_DB_TARGET") != "integration":
        raise IntegrationError(
            "An explicit integration target and APP_DB_TARGET=integration are required."
        )
    if os.environ.get("INTEGRATION_CLUSTER_ADMIN_PASSWORD"):
        raise IntegrationError(
            "Keep the cluster administrator credential out of application commands."
        )
    unsafe_names = {
        "DATABASE_URL",
        "DB_URL",
        "SQLALCHEMY_URL",
        "SQLALCHEMY_DATABASE_URI",
        "UV_ENV_FILE",
    }
    for key in os.environ:
        name = key.upper()
        if (
            name.startswith("PG")
            or name in unsafe_names
            or (name.startswith("INTEGRATION_") and name.endswith(("_URL", "_DSN")))
        ):
            raise IntegrationError(
                "Remove ambient PostgreSQL, URL, or dotenv overrides before integration use."
            )


def integration_url(target: str | None, role: DatabaseRole) -> URL:
    require_integration_target(target)
    prefix = "INTEGRATION_POSTGRES" if role == "owner" else "INTEGRATION_RUNTIME_POSTGRES"
    expected_user = OWNER if role == "owner" else RUNTIME
    values = {
        field: os.environ.get(f"{prefix}_{field}")
        for field in (
            "HOST",
            "PORT",
            "DB",
            "USER",
            "PASSWORD",
        )
    }
    if any(not value or not value.strip() for value in values.values()):
        raise IntegrationError(f"All five {prefix} fields are required.")
    if (values["HOST"], values["PORT"], values["DB"], values["USER"]) != (
        HOST,
        str(PORT),
        DATABASE,
        expected_user,
    ):
        raise IntegrationError(
            f"The integration endpoint or {role} role does not match the approved target."
        )
    return URL.create(
        "postgresql+psycopg",
        host=HOST,
        port=PORT,
        database=DATABASE,
        username=expected_user,
        password=values["PASSWORD"],
    )


def integration_root() -> Path:
    root = integration_home()
    if root.resolve() != root:
        raise IntegrationError("The integration root must not be a symlink or junction.")
    return root


def _storage_path(name: str, directory: str) -> str:
    expected = integration_root() / directory
    raw = os.environ.get(name)
    if not raw:
        raise IntegrationError(f"{name} must be explicitly set to the dedicated integration path.")
    candidate = Path(raw)
    if (
        not candidate.is_absolute()
        or candidate.resolve() != expected
        or expected.resolve() != expected
    ):
        raise IntegrationError(f"{name} must resolve to its dedicated integration directory.")
    return str(expected)


def integration_settings(target: str | None) -> IntegrationSettings:
    require_integration_target(target)
    try:
        origins = json.loads(os.environ.get("INTEGRATION_ALLOWED_ORIGINS", ""))
        if not isinstance(origins, list) or not origins or len(set(origins)) != len(origins):
            raise ValueError
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or parsed.hostname not in {"localhost", HOST}
                or not parsed.port
                or origin != f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
            ):
                raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise IntegrationError(
            "Supply exact loopback frontend origins as a JSON list with explicit ports."
        ) from None
    secure = os.environ.get("INTEGRATION_COOKIE_SECURE", "false")
    if secure not in ("true", "false"):
        raise IntegrationError("INTEGRATION_COOKIE_SECURE must be true or false.")
    return IntegrationSettings(
        allowed_origins=tuple(origins),
        session_cookie_name="ms_integration_session",
        cookie_secure=secure == "true",
        rag_storage_dir=_storage_path("INTEGRATION_DOCUMENT_STORAGE_DIR", "documents"),
        rag_index_dir=_storage_path("INTEGRATION_VECTOR_INDEX_DIR", "index"),
    )


@contextmanager
def integration_lock() -> Iterator[None]:
    """Serialize guarded commands for one local OS operator; never unlink the lock."""
    root = integration_root()
    try:
        root.mkdir(mode=0o700, exist_ok=True)
        path = root / "operator.lock"
        if path.resolve() != path:
            raise IntegrationError("The integration operator lock must not be redirected.")
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        raise IntegrationError("Cannot open the integration operator lock.") from None

    with os.fdopen(fd, "r+b") as file:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise IntegrationError("Another integration command owns the operator lock.") from None
        yield


def _require_identity(row, role: DatabaseRole) -> None:
    username = OWNER if role == "owner" else RUNTIME
    if tuple(row or ()) != (DATABASE, username, username):
        raise IntegrationError(f"Connected database or {role} identity does not match integration.")


def verify_identity(connection: Connection, role: DatabaseRole) -> None:
    _require_identity(connection.execute(text(IDENTITY_SQL)).one(), role)


def _validate_integration_url(url: URL, role: DatabaseRole) -> None:
    username = OWNER if role == "owner" else RUNTIME
    if (
        (url.drivername, url.host, url.port, url.database, url.username)
        != ("postgresql+psycopg", HOST, PORT, DATABASE, username)
        or not url.password
        or url.query
    ):
        raise IntegrationError("Integration engine refused an unexpected URL or role.")


def verify_owner_revision(url: URL) -> None:
    _validate_integration_url(url, "owner")
    engine = create_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            verify_identity(connection, "owner")
            versions = (
                connection.execute(text("SELECT version_num FROM public.alembic_version"))
                .scalars()
                .all()
            )
            if versions != [REVISION]:
                raise IntegrationError(
                    "Integration migration revision does not match the required head."
                )
    finally:
        engine.dispose()


def integration_runtime_engine(url: URL) -> Engine:
    _validate_integration_url(url, "runtime")
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)

    @event.listens_for(engine, "connect")
    def check_connection(connection, _record) -> None:
        try:
            with connection.cursor() as cursor:
                cursor.execute(IDENTITY_SQL)
                _require_identity(cursor.fetchone(), "runtime")
            connection.rollback()
        except Exception:
            connection.close()
            raise IntegrationError(
                "Integration runtime connection identity check failed."
            ) from None

    return engine
