"""Tests for production hardening: security headers, request limits, metrics, and migration guard."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.session import check_migrations_current
from app.main import create_app


def test_security_headers_metrics_and_request_size_limit(tmp_path: Path) -> None:
    """Verify security headers, /api/metrics, and 413 on oversized requests."""
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{tmp_path / 'prod_test.db'}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
        max_request_bytes=1024,
        metrics_enabled=True,
    )
    app = create_app(settings)
    client = TestClient(app)

    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "no-referrer"

    metrics = client.get("/api/metrics")
    assert metrics.status_code == 200
    assert "trustsql_up 1" in metrics.text

    oversized = client.post(
        "/api/health",
        headers={"Content-Length": "4096"},
        content=b"x" * 2048,
    )
    assert oversized.status_code == 413
    assert oversized.json()["code"] == "REQUEST_TOO_LARGE"


def test_production_safety_and_pending_migrations_refusal(tmp_path: Path) -> None:
    """Production refuses placeholders/disabled auth, and startup refuses pending migrations."""
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(
            app_env="production",
            app_db_url="sqlite+pysqlite:///:memory:",
            auth_enabled=True,
            jwt_secret="CHANGE_ME_SECRET",
            encryption_key=Fernet.generate_key().decode("ascii"),
        )

    db_url = f"sqlite+pysqlite:///{tmp_path / 'unmigrated.db'}"
    assert check_migrations_current(db_url) is False

    settings = Settings(
        app_env="test",
        app_db_url=db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        enforce_migrations=True,
    )
    app = create_app(settings)
    with pytest.raises(RuntimeError, match="Pending Alembic migrations"), TestClient(app):
        pass
