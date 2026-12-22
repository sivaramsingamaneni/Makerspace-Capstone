"""Focused unit tests for Phase 7.4.1.5 CSRF, CORS, and Origin hardening."""

import pytest
from app.api.deps import validate_origin_header
from app.core.config import Settings
from app.main import create_app
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request


def _make_request_with_origin(origin: str | None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if origin is not None:
        headers.append((b"origin", origin.encode("latin-1")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/logout",
        "headers": headers,
        "query_string": b"",
    }
    return Request(scope)


def test_effective_allowed_origins_dev_and_prod_validation() -> None:
    dev = Settings(
        _env_file=None,
        environment="development",
        allowed_origins=["http://localhost:5173/", " http://127.0.0.1:5173 "],
    )
    assert dev.effective_allowed_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]

    prod_valid = Settings(
        _env_file=None,
        environment="production",
        allowed_origins=["https://makerspace.example.edu/"],
    )
    assert prod_valid.effective_allowed_origins == ["https://makerspace.example.edu"]

    for bad_origins in (["*"], ["   "], ["ftp://example.com"], ["localhost:5173"]):
        cfg = Settings(_env_file=None, environment="development", allowed_origins=bad_origins)
        with pytest.raises(ValueError, match="Invalid origin"):
            _ = cfg.effective_allowed_origins

    prod_http = Settings(
        _env_file=None,
        environment="production",
        allowed_origins=["http://makerspace.example.edu"],
    )
    with pytest.raises(ValueError, match="Insecure HTTP origin"):
        _ = prod_http.effective_allowed_origins


def test_validate_origin_header_accepts_allowed_and_rejects_null_or_disallowed() -> None:
    dev = Settings(
        _env_file=None,
        environment="development",
        allowed_origins=["http://localhost:5173"],
    )
    # Missing Origin (e.g. non-browser / same-origin CLI) is allowed through to CSRF check
    validate_origin_header(_make_request_with_origin(None), dev)
    # Trailing slash and surrounding whitespace normalize cleanly
    validate_origin_header(_make_request_with_origin(" http://localhost:5173/ "), dev)

    for bad_origin in ("null", "   ", "https://evil.example", "*"):
        with pytest.raises(HTTPException) as exc_info:
            validate_origin_header(_make_request_with_origin(bad_origin), dev)
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Origin not allowed."


def test_cors_middleware_allows_explicit_origin_and_denies_unknown_origin() -> None:
    client = TestClient(create_app())

    allowed_preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token",
        },
    )
    assert allowed_preflight.status_code == 200
    assert allowed_preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert allowed_preflight.headers.get("access-control-allow-credentials") == "true"
    assert allowed_preflight.headers.get("access-control-allow-origin") != "*"

    denied_preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert "access-control-allow-origin" not in denied_preflight.headers
