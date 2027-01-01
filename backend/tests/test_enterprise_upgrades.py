"""Tests for Phase 3-5 enterprise upgrades: PII masking, POST /api/ask/stream, and Gemini/OpenAI providers."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.core.jobs import job_manager
from app.core.validator import mask_pii_rows
from app.db.base import Base
from app.db.session import get_engine
from app.llm import (
    FakeLLMProvider,
    GeminiProvider,
    LLMRequest,
    OpenAIProvider,
    build_llm_provider,
)
from app.main import create_app


def test_mask_pii_rows_redacts_sensitive_columns_only() -> None:
    """PII masking redacts matching columns while preserving business metrics and NULLs."""
    columns = ["customer_name", "user_ssn", "password_hash", "revenue"]
    rows = [
        {"customer_name": "Alice", "user_ssn": "123-45-6789", "password_hash": "argon2$abc", "revenue": 420.5},
        {"customer_name": "Bob", "user_ssn": None, "password_hash": "argon2$xyz", "revenue": 180.0},
    ]
    masked, masked_cols = mask_pii_rows(columns, rows)
    assert set(masked_cols) == {"user_ssn", "password_hash"}
    assert masked[0]["user_ssn"] == "[REDACTED_PII]"
    assert masked[0]["password_hash"] == "[REDACTED_PII]"
    assert masked[0]["customer_name"] == "Alice"
    assert masked[0]["revenue"] == 420.5
    assert masked[1]["user_ssn"] is None


def test_gemini_and_openai_providers_with_mock_transport_and_retry() -> None:
    """GeminiProvider and OpenAIProvider handle 429 retries, token counts, and cost accounting."""
    gemini_calls = {"n": 0}

    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        gemini_calls["n"] += 1
        if gemini_calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate_limited"})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"sql": "SELECT 1"}'}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 50},
            },
        )

    gemini = GeminiProvider(
        api_key="test-gemini-key",
        cost_table={"gemini-2.5-flash": {"input_per_1m": 1.0, "output_per_1m": 2.0}},
        transport=httpx.MockTransport(_gemini_handler),
    )
    req_g = LLMRequest(system_prompt="sys", user_prompt="usr", model="gemini-2.5-flash")
    resp_g = asyncio.run(gemini.complete(req_g))
    assert gemini_calls["n"] == 2
    assert resp_g.text == '{"sql": "SELECT 1"}'
    assert resp_g.input_tokens == 100
    assert resp_g.output_tokens == 50
    assert resp_g.cost_usd > 0

    openai_calls = {"n": 0}

    def _openai_handler(request: httpx.Request) -> httpx.Response:
        openai_calls["n"] += 1
        if openai_calls["n"] == 1:
            return httpx.Response(503, json={"error": "overloaded"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"sql": "SELECT 2"}'}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 80},
            },
        )

    openai_prov = OpenAIProvider(
        api_key="test-openai-key",
        cost_table={"gpt-4.1": {"input_per_1m": 2.0, "output_per_1m": 8.0}},
        transport=httpx.MockTransport(_openai_handler),
    )
    req_o = LLMRequest(system_prompt="sys", user_prompt="usr", model="gpt-4.1")
    resp_o = asyncio.run(openai_prov.complete(req_o))
    assert openai_calls["n"] == 2
    assert resp_o.text == '{"sql": "SELECT 2"}'
    assert resp_o.input_tokens == 200
    assert resp_o.output_tokens == 80
    assert resp_o.cost_usd > 0

    # Factory registration check
    s_g = Settings(_env_file=None, app_env="test", app_db_url="sqlite:///:memory:", llm_provider="gemini", gemini_api_key="k")
    s_o = Settings(_env_file=None, app_env="test", app_db_url="sqlite:///:memory:", llm_provider="openai", openai_api_key="k")
    assert isinstance(build_llm_provider(s_g), GeminiProvider)
    assert isinstance(build_llm_provider(s_o), OpenAIProvider)


def test_post_ask_stream_emits_sse_stage_and_complete_events(tmp_path: Path) -> None:
    """POST /api/ask/stream creates a durable job and streams SSE stage + terminal complete events."""
    target_db = tmp_path / "stream_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, amount REAL)")
        conn.execute("INSERT INTO sales VALUES (1, 150.0), (2, 350.0)")
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "stream_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-stream-ask-32chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "shop", "name": "Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )

    def _ok_llm(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Summed sales amounts."]})
        return json.dumps(
            {
                "needs_clarification": False,
                "sql": "SELECT SUM(amount) AS total_amount FROM sales",
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    fake_llm = FakeLLMProvider(handler=_ok_llm)
    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    try:
        with TestClient(app) as client:
            tok = client.post(
                "/api/auth/register",
                json={"email": "stream@test.dev", "full_name": "Streamer", "password": "Password123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]
            src_id = client.post(
                f"/api/workspaces/{ws_id}/sources",
                json={"catalog_id": "shop"},
                headers=headers,
            ).json()["id"]
            client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=headers)

            resp = client.post(
                "/api/ask/stream",
                json={
                    "workspace_id": ws_id,
                    "connection_id": src_id,
                    "question": "What is gross revenue for 2026?",
                },
                headers=headers,
            )
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")
            assert "event: stage" in resp.text
            assert "event: complete" in resp.text
            assert "500.0" in resp.text
    finally:
        job_manager.configure_llm_provider(None)
