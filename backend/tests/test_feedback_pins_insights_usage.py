"""Integration tests for feedback verification, paginated history, pins, insights, and usage quotas."""

from __future__ import annotations

import json
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.ask import get_llm_provider_override
from app.config import Settings
from app.core.crypto import encrypt_secret
from app.db.adapters.sqlite import SqliteAdapter
from app.db.base import Base
from app.db.models import DataSource, QueryLog, SchemaMetadata, VerifiedExample
from app.db.session import get_session_factory
from app.llm import FakeLLMProvider
from app.main import create_app


def _setup_b12_app(
    tmp_path: Path,
    *,
    daily_question_quota: int = 500,
    daily_llm_budget_usd: float = 5.0,
    insights_enabled: bool = True,
) -> tuple[TestClient, dict[str, str], Settings]:
    """Create isolated app, SQLite DB with multi-month/multi-category data, and two users."""
    app_db = tmp_path / "app.db"
    target_db = tmp_path / "target.db"

    rw = SqliteAdapter(f"sqlite+pysqlite:///{target_db}", readonly_mode=False)
    rw.connect()
    with rw._require_engine().begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ord_hdr ("
                "ord_id INTEGER PRIMARY KEY, ord_dt TEXT, region TEXT, tot_amt REAL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO ord_hdr VALUES "
                "(1, '2026-01-10', 'North', 100.0),"
                "(2, '2026-01-15', 'South', 50.0),"
                "(3, '2026-02-10', 'North', 250.0),"
                "(4, '2026-02-20', 'West', 50.0)"
            )
        )
    rw.close()

    fernet_key = Fernet.generate_key().decode("ascii")
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{app_db}",
        target_db_url=f"sqlite+pysqlite:///{target_db}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=fernet_key,
        chroma_persist_dir=str(tmp_path / "chroma"),
        daily_question_quota=daily_question_quota,
        daily_llm_budget_usd=daily_llm_budget_usd,
        insights_enabled=insights_enabled,
    )
    app = create_app(settings)
    fake = FakeLLMProvider(
        responses=[
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(tot_amt) AS total_sales FROM ord_hdr",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps({"bullets": ["Summed tot_amt."]}),
        ]
    )
    app.dependency_overrides[get_llm_provider_override] = lambda: fake

    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)
    client = TestClient(app)

    r_a = client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "Password123!", "full_name": "Alice"},
    )
    token_a = r_a.json()["access_token"]
    r_b = client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "Password123!", "full_name": "Bob"},
    )
    token_b = r_b.json()["access_token"]

    ws_id = client.post(
        "/api/workspaces",
        json={"name": "Alice WS"},
        headers={"Authorization": f"Bearer {token_a}"},
    ).json()["id"]

    SessionLocal = get_session_factory(settings.app_db_url)
    with SessionLocal() as db:
        db.add(
            DataSource(
                id="src_1",
                workspace_id=ws_id,
                catalog_id="demo_shop",
                name="Demo Shop",
                dialect="sqlite",
                encrypted_dsn=encrypt_secret(f"sqlite+pysqlite:///{target_db}", fernet_key),
                status="verified",
                schema_hash="h1",
            )
        )
        db.add(
            SchemaMetadata(
                workspace_id=ws_id,
                source_id="src_1",
                schema_hash="h1",
                send_sample_values=True,
                tables_json=json.dumps(
                    [
                        {
                            "name": "ord_hdr",
                            "schema_name": "main",
                            "row_count": 4,
                            "columns": [
                                {"name": "ord_id", "data_type": "INTEGER", "nullable": False, "is_primary_key": True, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "ord_dt", "data_type": "DATE", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "region", "data_type": "TEXT", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 75.0},
                                {"name": "tot_amt", "data_type": "REAL", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 75.0},
                            ],
                        }
                    ]
                ),
            )
        )
        db.commit()

    return client, {"token_a": token_a, "token_b": token_b, "ws_id": ws_id, "src_id": "src_1"}, settings


def test_feedback_verification_history_pins_and_insights(tmp_path: Path) -> None:
    """Test feedback -> explicit verify -> verified_examples, history pagination, pins refresh, and insights."""
    client, ctx, settings = _setup_b12_app(tmp_path)
    ha = {"Authorization": f"Bearer {ctx['token_a']}"}
    hb = {"Authorization": f"Bearer {ctx['token_b']}"}

    ask_res = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "What is net revenue in 2026?"},
        headers=ha,
    )
    assert ask_res.status_code == 200
    qid = ask_res.json()["query_log_id"]

    # Submit feedback with corrected SQL -> NOT verified yet
    fb = client.post(
        "/api/feedback",
        json={
            "workspace_id": ctx["ws_id"],
            "query_log_id": qid,
            "rating": "down",
            "corrected_sql": "SELECT SUM(tot_amt) AS net_sales FROM ord_hdr",
            "comment": "Use net_sales alias",
        },
        headers=ha,
    )
    assert fb.status_code == 200
    fb_id = fb.json()["id"]
    assert fb.json()["verified"] is False

    SessionLocal = get_session_factory(settings.app_db_url)
    with SessionLocal() as db:
        assert db.query(VerifiedExample).count() == 0

    # Explicit verification promotes to workspace-scoped verified_examples
    ver = client.post(
        f"/api/feedback/{fb_id}/verify",
        json={"workspace_id": ctx["ws_id"]},
        headers=ha,
    )
    assert ver.status_code == 200
    assert ver.json()["verified"] is True
    with SessionLocal() as db:
        assert db.query(VerifiedExample).filter(VerifiedExample.workspace_id == ctx["ws_id"]).count() == 1

    # Paginated history with filter + cross-user isolation
    hist = client.get(
        f"/api/history?workspace_id={ctx['ws_id']}&status=answered&page=1&page_size=10",
        headers=ha,
    )
    assert hist.status_code == 200
    assert hist.json()["total"] == 1
    assert client.get(f"/api/history?workspace_id={ctx['ws_id']}", headers=hb).status_code == 403

    # Create pin & refresh (re-validates SQL on every refresh)
    pin = client.post(
        "/api/pins",
        json={
            "workspace_id": ctx["ws_id"],
            "source_id": ctx["src_id"],
            "query_log_id": qid,
            "title": "Total Sales",
            "sql": "SELECT SUM(tot_amt) AS total_sales FROM ord_hdr",
        },
        headers=ha,
    )
    assert pin.status_code == 200
    pin_id = pin.json()["id"]

    refreshed = client.post(f"/api/pins/{pin_id}/refresh?workspace_id={ctx['ws_id']}", headers=ha)
    assert refreshed.status_code == 200
    assert refreshed.json()["last_result"]["rows"][0]["total_sales"] == 450.0

    # Unsafe SQL cannot be pinned
    bad_pin = client.post(
        "/api/pins",
        json={
            "workspace_id": ctx["ws_id"],
            "source_id": ctx["src_id"],
            "title": "Bad",
            "sql": "DROP TABLE ord_hdr",
        },
        headers=ha,
    )
    assert bad_pin.status_code == 400

    # Cross-schema or unapproved table SQL cannot be pinned
    cross_schema_pin = client.post(
        "/api/pins",
        json={
            "workspace_id": ctx["ws_id"],
            "source_id": ctx["src_id"],
            "title": "Cross Schema Leak",
            "sql": "SELECT * FROM other_tenant.ord_hdr",
        },
        headers=ha,
    )
    assert cross_schema_pin.status_code == 400

    # Deterministic insights with stored evidence SQL
    ins = client.post(
        f"/api/insights/generate?workspace_id={ctx['ws_id']}&source_id={ctx['src_id']}",
        headers=ha,
    )
    assert ins.status_code == 200
    kinds = {item["kind"] for item in ins.json()}
    assert "period_over_period" in kinds
    assert "concentration" in kinds
    for item in ins.json():
        assert item["evidence_sql"]


def test_usage_metering_and_quota_enforcement(tmp_path: Path) -> None:
    """Daily question quota and LLM budget cap block excess requests with clear 429 error."""
    client, ctx, settings = _setup_b12_app(
        tmp_path, daily_question_quota=1, daily_llm_budget_usd=5.0, insights_enabled=False
    )
    ha = {"Authorization": f"Bearer {ctx['token_a']}"}

    # Feature-flagged insights return 403 when disabled
    assert (
        client.post(
            f"/api/insights/generate?workspace_id={ctx['ws_id']}&source_id={ctx['src_id']}",
            headers=ha,
        ).status_code
        == 403
    )

    # First question succeeds
    r1 = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "What is net revenue in 2026?"},
        headers=ha,
    )
    assert r1.status_code == 200

    usage = client.get(f"/api/usage?workspace_id={ctx['ws_id']}", headers=ha)
    assert usage.status_code == 200
    assert usage.json()["questions_used"] == 1
    assert usage.json()["quota_remaining"] == 0

    # Second question hits daily quota -> 429 DAILY_QUOTA_EXCEEDED
    r2 = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "Another question in 2026?"},
        headers=ha,
    )
    assert r2.status_code == 429
    assert r2.json()["code"] == "DAILY_QUOTA_EXCEEDED"

    # Also verify budget cap
    SessionLocal = get_session_factory(settings.app_db_url)
    with SessionLocal() as db:
        row = db.query(QueryLog).first()
        assert row is not None
        row.cost_usd = 10.0
        db.commit()
    usage2 = client.get(f"/api/usage?workspace_id={ctx['ws_id']}", headers=ha)
    assert usage2.json()["budget_remaining_usd"] == 0.0
