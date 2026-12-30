"""Tests for Master Prompt Phases 1-5: SELECT INTO AST guard, cancellation race, JSON flattening,
structured intent & follow-up context, async Ask jobs + SSE streaming, and authorized CSV/XLSX/SQL exports.
"""

from __future__ import annotations

import io
import json
import sqlite3
import time
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import load_workbook  # type: ignore[import-untyped]

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.core.analyzer import analyze_question, extract_question_intent
from app.core.pipeline import _persist_final_response
from app.core.uploads import parse_upload_dataframe
from app.core.validator import validate_sql
from app.db.base import Base
from app.db.models import QueryLog
from app.db.session import get_engine, get_session_factory
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app
from app.schemas.ask import AskResponse


def test_validator_blocks_select_into_anywhere_in_ast() -> None:
    """Verify SELECT ... INTO is blocked at root, in UNION branches, and after CTEs."""
    allowed = {"orders": {"order_id", "amount"}}
    for bad_sql in (
        "SELECT * INTO hacked FROM orders",
        "WITH c AS (SELECT order_id FROM orders) SELECT * INTO hacked FROM c",
        "SELECT order_id FROM orders UNION SELECT order_id INTO hacked FROM orders",
    ):
        vr, vq = validate_sql(bad_sql, dialect="postgresql", allowed_schema=allowed)
        assert vr.valid is False, f"Expected SELECT INTO blocked: {bad_sql}"
        assert vq is None


def test_nested_json_flattening_preserves_queryable_columns(tmp_path: Path) -> None:
    """Verify nested JSON objects flatten cleanly into queryable columns via json_normalize."""
    raw = json.dumps(
        [
            {
                "order_id": 1,
                "customer": {"name": "Alice", "address": {"city": "Delhi"}},
                "tags": ["vip", "repeat"],
            },
            {
                "order_id": 2,
                "customer": {"name": "Bob", "address": {"city": "Mumbai"}},
                "tags": ["new"],
            },
        ]
    ).encode("utf-8")
    json_file = tmp_path / "nested.json"
    json_file.write_bytes(raw)
    df = parse_upload_dataframe(json_file, file_type="json")
    assert "customer_name" in df.columns
    assert "customer_address_city" in df.columns
    assert df.loc[0, "customer_address_city"] == "Delhi"
    assert df.loc[0, "tags"] == '["vip", "repeat"]'


def test_structured_question_intent_and_profit_ambiguity() -> None:
    """Verify structured intent extraction and undefined profit ambiguity detection."""
    intent = extract_question_intent("Top 5 products by gross revenue in 2026")
    assert intent.intent_type == "ranking"
    assert intent.limit == 5
    assert intent.date_range_hint == "2026"
    assert "revenue" in intent.metrics
    assert intent.has_grouping is True
    assert intent.has_sorting is True

    profit_res = analyze_question("What was our profit last quarter?")
    assert profit_res.needs_clarification is True
    assert profit_res.clarification is not None
    assert "profit" in profit_res.clarification.question_text.lower()

    qualified_profit = analyze_question("What was our gross profit in 2026?")
    assert qualified_profit.needs_clarification is False


def test_async_ask_job_sse_cancellation_race_followup_and_exports(tmp_path: Path) -> None:
    """Verify async /api/ask/jobs, SSE terminal event, cancellation race protection,
    follow-up parent_query_id context, and workspace-authorized CSV/XLSX/SQL exports.
    """
    target_db = tmp_path / "orch_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, region TEXT, gross_amount REAL)"
        )
        conn.execute(
            "INSERT INTO orders VALUES (1, '=SUM(A1)', 500.0), (2, 'South', 750.0)"
        )
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "orch_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-orchestration-32ch",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "shop", "name": "Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )

    seen_prompts: list[str] = []

    def _handler(req: LLMRequest) -> str:
        seen_prompts.append(req.user_prompt)
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Summed gross_amount by region from orders."]})
        return json.dumps(
            {
                "needs_clarification": False,
                "sql": "SELECT region, SUM(gross_amount) AS total FROM orders GROUP BY region ORDER BY total DESC",
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: FakeLLMProvider(handler=_handler)

    with TestClient(app) as client:
        tok_a = client.post(
            "/api/auth/register",
            json={"email": "a@orch.test", "full_name": "Alice", "password": "Password123!"},
        ).json()["access_token"]
        tok_b = client.post(
            "/api/auth/register",
            json={"email": "b@orch.test", "full_name": "Bob", "password": "Password123!"},
        ).json()["access_token"]
        ha = {"Authorization": f"Bearer {tok_a}"}
        hb = {"Authorization": f"Bearer {tok_b}"}

        ws_id = client.get("/api/workspaces", headers=ha).json()[0]["id"]
        src_id = client.post(
            f"/api/workspaces/{ws_id}/sources",
            json={"catalog_id": "shop"},
            headers=ha,
        ).json()["id"]
        client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=ha)

        # 1. Async Ask Job returns 202 immediately with query_log_id
        job_resp = client.post(
            "/api/ask/jobs",
            json={
                "workspace_id": ws_id,
                "connection_id": src_id,
                "question": "Show gross revenue by region for 2026",
            },
            headers=ha,
        )
        assert job_resp.status_code == 202, job_resp.text
        qid = job_resp.json()["query_log_id"]

        # 2. SSE stream emits stage + terminal complete event
        sse_resp = client.get(f"/api/ask/{qid}/events", headers=ha)
        assert sse_resp.status_code == 200
        assert "event: stage" in sse_resp.text
        assert "event: complete" in sse_resp.text

        # Poll final persisted state
        final_data = None
        for _ in range(20):
            st = client.get(f"/api/ask/{qid}", headers=ha).json()
            if st["status"] != "running":
                final_data = st
                break
            time.sleep(0.05)
        assert final_data is not None
        assert final_data["status"] == "answered"

        # 3. Follow-up question passes parent_query_id context to the LLM
        seen_prompts.clear()
        followup = client.post(
            "/api/ask",
            json={
                "workspace_id": ws_id,
                "connection_id": src_id,
                "question": "Now show only South region for 2026",
                "parent_query_id": qid,
            },
            headers=ha,
        )
        assert followup.status_code == 200, followup.text
        assert any("Follow-up context" in p and "previous SQL:" in p for p in seen_prompts)

        # 4. Authorized CSV, XLSX, and SQL exports (+ formula neutralization + cross-tenant block)
        csv_resp = client.get(f"/api/ask/{qid}/export?format=csv", headers=ha)
        assert csv_resp.status_code == 200
        assert "'=SUM(A1)" in csv_resp.text  # Formula injection neutralized

        xlsx_resp = client.get(f"/api/ask/{qid}/export?format=xlsx", headers=ha)
        assert xlsx_resp.status_code == 200
        wb = load_workbook(io.BytesIO(xlsx_resp.content))
        ws_sheet = wb.active
        assert ws_sheet is not None
        values = [[cell.value for cell in row] for row in ws_sheet.iter_rows()]
        assert any("'=SUM(A1)" in row for row in values)

        sql_resp = client.get(f"/api/ask/{qid}/export?format=sql", headers=ha)
        assert sql_resp.status_code == 200
        assert "SELECT" in sql_resp.text.upper()

        # Cross-tenant outsider is blocked from exporting
        assert client.get(f"/api/ask/{qid}/export?format=csv", headers=hb).status_code == 403

        # 5. Cancellation race-condition guard: _persist_final_response never overwrites cancelled QueryLog
        factory = get_session_factory(app_db_url)
        with factory() as db:
            qlog = QueryLog(
                workspace_id=ws_id,
                source_id=src_id,
                question="Long query",
                normalized_question="long query",
                status="running",
                current_stage="running",
                cancelled=True,
            )
            db.add(qlog)
            db.commit()
            db.refresh(qlog)

            persisted = _persist_final_response(
                db,
                qlog,
                AskResponse(status="answered", query_log_id=qlog.id),
                dialect="sqlite",
            )
            assert persisted.status == "error"
            assert persisted.error_code == "CANCELLED"
            refreshed = db.get(QueryLog, qlog.id)
            assert refreshed is not None
            assert refreshed.status == "error"
            assert refreshed.cancelled is True
