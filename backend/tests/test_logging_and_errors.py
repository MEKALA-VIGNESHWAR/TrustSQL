"""Tests for structured JSON logging, secret redaction, and unified error handlers."""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config import Settings
from app.core.errors import AppError
from app.core.logging import JsonLogFormatter, redact_secrets, request_id_ctx
from app.main import create_app


def test_redact_secrets_masks_urls_keys_and_tokens() -> None:
    """Secret redaction masks DB passwords, Bearer tokens, and Anthropic keys."""
    key_parts = ("sk", "ant", "api03", "secretkey123")
    synthetic_key = "-".join(key_parts)
    raw = (
        "Failed connecting to postgresql+psycopg://user:supersecret@db:5432/app "
        f"with Bearer abc.def.ghi and {synthetic_key} password=my_pw"
    )
    cleaned = redact_secrets(raw)
    assert "supersecret" not in cleaned
    assert "abc.def.ghi" not in cleaned
    assert "secretkey123" not in cleaned
    assert "my_pw" not in cleaned
    assert "[REDACTED]" in cleaned
    assert "[REDACTED_API_KEY]" in cleaned


def test_json_log_formatter_includes_request_id() -> None:
    """JsonLogFormatter emits valid JSON with bound request_id and redacted message."""
    formatter = JsonLogFormatter()
    token = request_id_ctx.set("req-abc-123")
    try:
        record = logging.LogRecord(
            name="trustsql.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Connecting with api_key=secret123",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["level"] == "INFO"
        assert parsed["request_id"] == "req-abc-123"
        assert "secret123" not in parsed["message"]
        assert "[REDACTED]" in parsed["message"]
    finally:
        request_id_ctx.reset(token)


def test_error_handlers_for_app_error_validation_and_unhandled(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AppError, validation errors, and unhandled exceptions return unified ErrorResponse."""
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url="sqlite+pysqlite:///:memory:",
    )
    test_app = create_app(settings)

    class Payload(BaseModel):
        count: int

    @test_app.get("/_test/app-error")
    def raise_app_error() -> None:
        raise AppError(code="INVALID_SOURCE", message="Source is invalid.", status_code=422)

    @test_app.post("/_test/validate")
    def validate_body(body: Payload) -> Payload:
        return body

    @test_app.get("/_test/crash")
    def raise_crash() -> None:
        raise RuntimeError("boom secret_db_password=xyz")

    with TestClient(test_app, raise_server_exceptions=False) as client:
        r1 = client.get("/_test/app-error", headers={"X-Request-ID": "req-1"})
        assert r1.status_code == 422
        assert r1.json() == {
            "code": "INVALID_SOURCE",
            "message": "Source is invalid.",
            "request_id": "req-1",
        }

        r2 = client.post("/_test/validate", json={"count": "bad"}, headers={"X-Request-ID": "req-2"})
        assert r2.status_code == 422
        assert r2.json()["code"] == "VALIDATION_ERROR"
        assert r2.json()["request_id"] == "req-2"

        r3 = client.get("/_test/crash", headers={"X-Request-ID": "req-3"})
        assert r3.status_code == 500
        assert r3.json() == {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected internal error occurred.",
            "request_id": "req-3",
        }
        assert "boom" not in r3.text
        err_logs = capsys.readouterr().err
        assert "Unhandled exception" in err_logs
        assert "req-3" in err_logs
        assert "secret_db_password=[REDACTED]" in err_logs
