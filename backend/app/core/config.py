"""Centralized application settings loaded from environment variables."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"


def integration_home() -> Path:
    return Path.home().resolve() / ".makerspace-v2-integration"


def require_ordinary_target() -> None:
    """Refuse explicit non-main process targets in ordinary entrypoints."""
    if os.environ.get("APP_DB_TARGET", "main") != "main":
        raise RuntimeError("Use an explicit guarded entrypoint for a non-main application target.")


class Settings(BaseSettings):
    """Application runtime configuration."""

    app_name: str = "makerspace-v2-backend"
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False

    # PostgreSQL settings (loaded from environment / root .env; no hardcoded secrets)
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433
    postgres_db: str | None = None
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None

    # Isolated PostgreSQL integration test settings (never falls back to app DB)
    test_postgres_host: str = "127.0.0.1"
    test_postgres_port: int = 5433
    test_postgres_db: str | None = None
    test_postgres_user: str | None = None
    test_postgres_password: SecretStr | None = None

    # Least-privilege non-owner runtime test role (Group E privilege tests)
    test_runtime_postgres_host: str = "127.0.0.1"
    test_runtime_postgres_port: int = 5433
    test_runtime_postgres_db: str | None = None
    test_runtime_postgres_user: str | None = None
    test_runtime_postgres_password: SecretStr | None = None

    # Authentication, opaque session, cookie, CSRF, and login rate-limit settings
    session_idle_minutes: int = 60
    session_absolute_hours: int = 24
    session_activity_throttle_minutes: int = 5
    session_cookie_name: str = "ms_session"
    cookie_secure: bool | None = None
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    allowed_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 900

    # Local RAG document ingestion storage (git-ignored directory outside repo source)
    rag_storage_dir: str = str(REPO_ROOT / "uploads" / "rag_documents")
    rag_max_upload_bytes: int = 10 * 1024 * 1024  # 10 MiB

    # Phase 9.2 local Ollama embeddings, chunking, and FAISS index settings
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_embed_dim: int = 768
    ollama_timeout_seconds: float = 60.0
    rag_chunk_size: int = 800
    rag_chunk_overlap: int = 120
    rag_embed_batch_size: int = 16
    rag_index_dir: str = str(REPO_ROOT / "faiss_index")

    # Phase 9.3 grounded RAG Q&A generation settings
    ollama_gen_model: str = "qwen2.5:3b"
    ollama_gen_timeout_seconds: float = 120.0
    rag_qa_top_k: int = 4
    rag_qa_max_context_chars: int = 4000
    # Conservative cosine-similarity floor on L2-normalized nomic-embed-text vectors.
    # Not a calibrated probability; tune against institutional evaluation data before production.
    rag_qa_min_score: float = 0.35

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def database_url(self) -> URL:
        """Build a PostgreSQL SQLAlchemy URL safely from configured settings."""
        missing: list[str] = []
        if not self.postgres_db:
            missing.append("POSTGRES_DB")
        if not self.postgres_user:
            missing.append("POSTGRES_USER")
        if self.postgres_password is None or not self.postgres_password.get_secret_value():
            missing.append("POSTGRES_PASSWORD")
        if missing:
            raise ValueError(
                f"Missing required database configuration: {', '.join(missing)}"
            )

        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def test_database_url(self) -> URL:
        """Build the isolated test PostgreSQL URL; fails closed if missing."""
        missing: list[str] = []
        if not self.test_postgres_db:
            missing.append("TEST_POSTGRES_DB")
        if not self.test_postgres_user:
            missing.append("TEST_POSTGRES_USER")
        if (
            self.test_postgres_password is None
            or not self.test_postgres_password.get_secret_value()
        ):
            missing.append("TEST_POSTGRES_PASSWORD")
        if missing:
            raise ValueError(
                f"Missing required test database configuration: {', '.join(missing)}"
            )

        return URL.create(
            drivername="postgresql+psycopg",
            username=self.test_postgres_user,
            password=self.test_postgres_password.get_secret_value(),
            host=self.test_postgres_host,
            port=self.test_postgres_port,
            database=self.test_postgres_db,
        )

    @property
    def test_runtime_database_url(self) -> URL:
        """Build the non-owner runtime test role URL; fails closed if missing."""
        missing: list[str] = []
        if not self.test_runtime_postgres_db:
            missing.append("TEST_RUNTIME_POSTGRES_DB")
        if not self.test_runtime_postgres_user:
            missing.append("TEST_RUNTIME_POSTGRES_USER")
        if (
            self.test_runtime_postgres_password is None
            or not self.test_runtime_postgres_password.get_secret_value()
        ):
            missing.append("TEST_RUNTIME_POSTGRES_PASSWORD")
        if missing:
            raise ValueError(
                f"Missing required runtime test database configuration: {', '.join(missing)}"
            )

        return URL.create(
            drivername="postgresql+psycopg",
            username=self.test_runtime_postgres_user,
            password=self.test_runtime_postgres_password.get_secret_value(),
            host=self.test_runtime_postgres_host,
            port=self.test_runtime_postgres_port,
            database=self.test_runtime_postgres_db,
        )


    @property
    def is_production(self) -> bool:
        """Return True when not running in local development or test mode."""
        return self.environment.lower() not in ("development", "dev", "test")

    @property
    def effective_cookie_secure(self) -> bool:
        """Enforce Secure cookies in production unless explicitly overridden."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production

    @property
    def effective_cookie_name(self) -> str:
        """Use __Host- prefix automatically when Secure cookies are active in production."""
        if self.is_production and self.effective_cookie_secure:
            if self.session_cookie_name.startswith("__Host-"):
                return self.session_cookie_name
            return f"__Host-{self.session_cookie_name}"
        return self.session_cookie_name

    @property
    def effective_allowed_origins(self) -> list[str]:
        """Return validated explicit CORS/CSRF origins; never permit wildcard '*'."""
        cleaned: list[str] = []
        for origin in self.allowed_origins:
            val = origin.strip().rstrip("/")
            if not val or val == "*" or not val.startswith(("http://", "https://")):
                raise ValueError(
                    f"Invalid origin in allowed_origins: '{origin}'. Explicit origins required."
                )
            if self.is_production and val.startswith("http://"):
                raise ValueError(
                    f"Insecure HTTP origin not allowed in production: '{origin}'."
                )
            cleaned.append(val)
        return cleaned


def get_settings() -> Settings:
    """Return cached ordinary settings only for an ordinary target."""
    require_ordinary_target()
    return _get_ordinary_settings()


@lru_cache
def _get_ordinary_settings() -> Settings:
    settings = Settings()
    reserved = integration_home().resolve()
    for value in (settings.rag_storage_dir, settings.rag_index_dir):
        path = Path(value).resolve()
        if path.is_relative_to(reserved) or reserved.is_relative_to(path):
            raise RuntimeError("Ordinary knowledge storage must not overlap the integration root.")
    return settings
