"""FastAPI application entrypoint for Makerspace V2 backend."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.allocations import router as allocations_router
from app.api.assistant import router as assistant_router
from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.bookings import router as bookings_router
from app.api.damage import router as damage_router
from app.api.documents import router as documents_router
from app.api.health import router as health_router
from app.api.intelligence import router as intelligence_router
from app.api.inventory import router as inventory_router
from app.api.maintenance import router as maintenance_router
from app.api.notifications import router as notifications_router
from app.api.projects import router as projects_router
from app.api.reports import router as reports_router
from app.api.requests import router as requests_router
from app.api.roles import router as roles_router
from app.api.users import router as users_router
from app.core.config import get_settings


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    is_development = settings.environment.lower() == "development"

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Backend API service for Makerspace V2 — Integrated Resource Planning "
            "and Operations Management System."
        ),
        debug=settings.debug,
        docs_url="/docs" if is_development else None,
        redoc_url="/redoc" if is_development else None,
        openapi_url="/openapi.json" if is_development else None,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.effective_allowed_origins if not settings.is_production else (
            settings.effective_allowed_origins
            if all(o.startswith("https://") for o in settings.allowed_origins)
            else []
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID"],
    )
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(users_router, prefix="/api/v1")
    application.include_router(roles_router, prefix="/api/v1")
    application.include_router(projects_router, prefix="/api/v1")
    application.include_router(requests_router, prefix="/api/v1")
    application.include_router(allocations_router, prefix="/api/v1")
    application.include_router(inventory_router, prefix="/api/v1")
    application.include_router(bookings_router, prefix="/api/v1")
    application.include_router(damage_router, prefix="/api/v1")
    application.include_router(maintenance_router, prefix="/api/v1")
    application.include_router(notifications_router, prefix="/api/v1")
    application.include_router(audit_router, prefix="/api/v1")
    application.include_router(reports_router, prefix="/api/v1")
    application.include_router(intelligence_router, prefix="/api/v1")
    application.include_router(documents_router, prefix="/api/v1")
    application.include_router(assistant_router, prefix="/api/v1")
    return application


app = create_app()
