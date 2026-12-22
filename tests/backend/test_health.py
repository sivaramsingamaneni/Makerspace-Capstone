"""Tests for the FastAPI application liveness endpoint and OpenAPI schema."""

from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    """GET /api/v1/health returns HTTP 200 with expected liveness payload."""
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "makerspace-v2-backend",
        "version": "0.1.0",
    }


def test_openapi_schema_is_accessible() -> None:
    """OpenAPI schema is exposed and includes the health endpoint."""
    response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "makerspace-v2-backend"
    assert schema["info"]["version"] == "0.1.0"
    assert "/api/v1/health" in schema["paths"]
