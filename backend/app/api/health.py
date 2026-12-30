"""Application liveness and database readiness health check endpoints."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.database import ping_database

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Response schema for the application liveness endpoint."""

    status: Literal["ok"] = "ok"
    service: str
    version: str


class DatabaseHealthResponse(BaseModel):
    """Response schema for the database readiness endpoint."""

    status: Literal["ok", "unavailable"]
    database: Literal["ok", "unavailable"]


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Application liveness check",
)
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:  # noqa: B008
    """Return application liveness status without checking external services."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
    )


def get_database_ping() -> Callable[[], None]:
    return ping_database


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": DatabaseHealthResponse,
            "description": "Database is unavailable.",
        }
    },
    summary="Database readiness check",
)
def database_health_check(
    ping: Annotated[Callable[[], None], Depends(get_database_ping)],
) -> DatabaseHealthResponse | JSONResponse:
    """Verify PostgreSQL connectivity using SELECT 1 without exposing secrets."""
    try:
        ping()
    except (SQLAlchemyError, ValueError, OSError):
        payload = DatabaseHealthResponse(status="unavailable", database="unavailable")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
    return DatabaseHealthResponse(status="ok", database="ok")
