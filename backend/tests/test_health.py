"""Tests for the health endpoint and application configuration."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    """GET /api/health returns HTTP 200 with expected service metadata."""
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "trustsql-backend"
    assert isinstance(body["version"], str)
    assert len(body["version"]) > 0


def test_unknown_route_returns_404_without_stack_trace() -> None:
    """Unknown API routes return 404 without leaking tracebacks."""
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert "Traceback" not in response.text


def test_settings_defaults_and_cors_parsing() -> None:
    """Settings load safe defaults without a .env file and parse CORS origins."""
    settings = Settings(_env_file=None)
    assert settings.query_timeout_s == 10
    assert settings.row_limit == 1000
    assert settings.confidence_abstain == 0.35
    assert settings.get_cors_origins_list() == [
        "http://localhost:5173",
        "http://localhost:3000",
    ]
