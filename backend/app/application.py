"""FastAPI application entrypoint for Makerspace V2 backend."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.allocations import router as allocations_router
from app.api.assistant import router as assistant_router
from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.bookings import router as bookings_router
from app.api.damage import router as damage_router
from app.api.documents import router as documents_router
from app.api.health import get_database_ping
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
from app.core.config import Settings, get_settings, require_ordinary_target
from app.core.database import get_db
from app.services.errors import ERR_VALIDATION_ERROR, CodedHTTPException


def _is_outcome_recovery_request(method: str, path: str) -> bool:
    return (
        method == "GET"
        and path.startswith("/api/v1/inventory/operations/")
        and path.endswith("/outcome")
    )


class _OutcomeRecoveryNoStoreASGI:
    """Ensure W11 outcome responses always send ``Cache-Control: no-store``.

    Wraps ``ServerErrorMiddleware`` so even unexpected 500 responses (in both normal
    and debug modes) carry ``no-store`` without swallowing exceptions or changing
    response bodies, logging, CORS, or non-W11 routes.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not _is_outcome_recovery_request(
            scope.get("method", ""), scope.get("path", "")
        ):
            await self.app(scope, receive, send)
            return

        async def _send(message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send)


def create_app(
    *,
    settings: Settings | None = None,
    session_dependency: Callable | None = None,
    database_ping: Callable[[], None] | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager] | None = None,
) -> FastAPI:
    """Build the existing API with an optional explicit application binding."""
    if settings is None:
        require_ordinary_target()
        settings = get_settings()
        explicit_settings = None
    else:
        explicit_settings = settings
    is_development = settings.environment.lower() == "development"

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Backend API service for Makerspace V2 — Integrated Resource Planning "
            "and Operations Management System."
        ),
        debug=settings.debug,
        lifespan=lifespan,
        docs_url="/docs" if is_development else None,
        redoc_url="/redoc" if is_development else None,
        openapi_url="/openapi.json" if is_development else None,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.effective_allowed_origins
        if not settings.is_production
        else (
            settings.effective_allowed_origins
            if all(o.startswith("https://") for o in settings.allowed_origins)
            else []
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID", "Idempotency-Key"],
    )

    @application.exception_handler(CodedHTTPException)
    async def _coded_http_exception_handler(
        _request: Request, exc: CodedHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "code": exc.code},
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def _inventory_validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        path = request.url.path
        if path == "/api/v1/inventory" or path.startswith("/api/v1/inventory/"):
            headers: dict[str, str] = {}
            if _is_outcome_recovery_request(request.method, path):
                headers["Cache-Control"] = "no-store"
            return JSONResponse(
                status_code=422,
                content={
                    "detail": jsonable_encoder(exc.errors()),
                    "code": ERR_VALIDATION_ERROR,
                },
                headers=headers or None,
            )
        return await request_validation_exception_handler(request, exc)

    original_build_middleware_stack = application.build_middleware_stack

    def _build_middleware_stack():
        return _OutcomeRecoveryNoStoreASGI(original_build_middleware_stack())

    application.build_middleware_stack = _build_middleware_stack  # type: ignore[method-assign]

    if explicit_settings is not None:
        if session_dependency is None or database_ping is None:
            raise ValueError("An explicit app profile requires both database bindings.")
        application.dependency_overrides[get_settings] = lambda: explicit_settings
        application.dependency_overrides[get_db] = session_dependency
        application.dependency_overrides[get_database_ping] = lambda: database_ping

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
