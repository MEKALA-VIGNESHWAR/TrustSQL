"""Tests for health, readiness, settings validation, and production OpenAPI."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import app, create_app

client = TestClient(app)


def test_health_endpoint_returns_ok() -> None:
    """GET /api/health returns HTTP 200 with expected service metadata and X-Request-ID."""
    response = client.get("/api/health")
    assert response.status_code == 200
    assert "X-Request-ID" in response.headers
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "trustsql-backend"
    assert isinstance(body["version"], str)
    assert len(body["version"]) > 0


def test_runtime_endpoint_returns_guardrails_without_secrets() -> None:
    """GET /api/runtime returns execution guardrails without exposing secrets."""
    response = client.get("/api/runtime")
    assert response.status_code == 200
    body = response.json()
    assert "num_candidates" in body
    assert "query_timeout_s" in body
    assert "row_limit" in body
    assert "confidence_abstain" in body
    assert "llm_api_key" not in body
    assert "jwt_secret" not in body
    assert "encryption_key" not in body


def test_ready_endpoint_succeeds_with_sqlite_and_temp_dir(tmp_path: Path) -> None:
    """GET /api/ready returns 200 when app_db and vector_store are reachable."""
    test_settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url="sqlite+pysqlite:///:memory:",
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    test_app = create_app(test_settings)
    with TestClient(test_app) as c:
        resp = c.get("/api/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"] == {
        "app_db": True,
        "target_db": True,
        "vector_store": True,
    }


def test_ready_endpoint_returns_503_when_target_db_unreachable(tmp_path: Path) -> None:
    """GET /api/ready returns 503 if target_db is configured but unreachable."""
    test_settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url="sqlite+pysqlite:///:memory:",
        target_db_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/nonexistent",
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    test_app = create_app(test_settings)
    with TestClient(test_app) as c:
        resp = c.get("/api/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["app_db"] is True
    assert body["checks"]["target_db"] is False


def test_unknown_route_returns_404_structured_error_with_request_id() -> None:
    """Unknown API routes return structured 404 JSON with request_id and no traceback."""
    response = client.get("/api/does-not-exist", headers={"X-Request-ID": "req-test-404"})
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "HTTP_404"
    assert body["request_id"] == "req-test-404"
    assert "Traceback" not in response.text


def test_settings_fail_fast_when_app_db_url_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings raise ValidationError if APP_DB_URL is missing."""
    monkeypatch.delenv("APP_DB_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_refuse_auth_disabled_in_production() -> None:
    """Production environment refuses AUTH_ENABLED=false."""
    with pytest.raises(ValidationError, match="AUTH_ENABLED"):
        Settings(
            _env_file=None,
            app_env="production",
            app_db_url="sqlite+pysqlite:///:memory:",
            auth_enabled=False,
            jwt_secret="valid-prod-jwt-secret-32-chars-min",
            encryption_key="valid-test-key",
        )


def test_production_disables_openapi_docs(tmp_path: Path) -> None:
    """OpenAPI JSON and Swagger UI are disabled when APP_ENV=production."""
    # Production startup refuses pending migrations, so migrate a temp DB first.
    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig

    db_url = f"sqlite+pysqlite:///{tmp_path / 'prod_docs.db'}"
    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    alembic_cfg = AlembicConfig(str(alembic_ini))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    alembic_command.upgrade(alembic_cfg, "head")

    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        app_db_url=db_url,
        auth_enabled=True,
        jwt_secret="valid-prod-jwt-secret-32-chars-min",
        encryption_key="valid-prod-key",
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    prod_app = create_app(prod_settings)
    with TestClient(prod_app) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/redoc").status_code == 404
        assert c.get("/openapi.json").status_code == 404
