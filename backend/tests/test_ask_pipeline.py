"""Integration tests for the Ask pipeline API, all 5 statuses, SSE, polling, cancel, and isolation."""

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
from app.db.models import DataSource, SchemaMetadata, SemanticLayerVersion
from app.db.session import get_session_factory
from app.llm import FakeLLMProvider
from app.main import create_app


def _make_app_and_data(tmp_path: Path, fake_llm: FakeLLMProvider) -> tuple[TestClient, dict[str, str]]:
    """Create isolated test app, SQLite target DB, two users, workspace, and source."""
    app_db = tmp_path / "app.db"
    target_db = tmp_path / "target.db"

    rw = SqliteAdapter(f"sqlite+pysqlite:///{target_db}", readonly_mode=False)
    rw.connect()
    with rw._require_engine().begin() as conn:
        conn.execute(text("CREATE TABLE cust_mst (cust_id INTEGER PRIMARY KEY, nm TEXT)"))
        conn.execute(
            text("CREATE TABLE ord_hdr (ord_id INTEGER PRIMARY KEY, cust_id INTEGER, tot_amt REAL, status_cd INTEGER)")
        )
        conn.execute(text("INSERT INTO cust_mst VALUES (1, 'Alice'), (2, 'Bob')"))
        conn.execute(
            text("INSERT INTO ord_hdr VALUES (10, 1, 150.0, 3), (11, 2, 250.0, 3), (12, 2, 50.0, 4)")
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
        cache_ttl_s=3600,
    )
    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    from app.db.base import Base

    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)

    client = TestClient(app)

    # Register user A & user B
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

    ws_res = client.post(
        "/api/workspaces",
        json={"name": "Alice BI"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    ws_id = ws_res.json()["id"]

    # Seed source, schema metadata, and confirmed semantic layer directly
    SessionLocal = get_session_factory(settings.app_db_url)
    with SessionLocal() as db:
        src = DataSource(
            id="src_1",
            workspace_id=ws_id,
            catalog_id="demo_shop",
            name="Demo Shop",
            dialect="sqlite",
            encrypted_dsn=encrypt_secret(f"sqlite+pysqlite:///{target_db}", fernet_key),
            status="verified",
            schema_hash="hash_v1",
        )
        db.add(src)
        db.flush()
        db.add(
            SchemaMetadata(
                workspace_id=ws_id,
                source_id="src_1",
                schema_hash="hash_v1",
                send_sample_values=True,
                tables_json=json.dumps(
                    [
                        {
                            "name": "ord_hdr",
                            "schema_name": "main",
                            "row_count": 3,
                            "columns": [
                                {"name": "ord_id", "data_type": "INTEGER", "nullable": False, "is_primary_key": True, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "cust_id", "data_type": "INTEGER", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 66.7},
                                {"name": "tot_amt", "data_type": "REAL", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "status_cd", "data_type": "INTEGER", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 66.7},
                            ],
                        },
                        {
                            "name": "cust_mst",
                            "schema_name": "main",
                            "row_count": 2,
                            "columns": [
                                {"name": "cust_id", "data_type": "INTEGER", "nullable": False, "is_primary_key": True, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "nm", "data_type": "TEXT", "nullable": True, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 100.0},
                            ],
                        },
                    ]
                ),
            )
        )
        db.add(
            SemanticLayerVersion(
                workspace_id=ws_id,
                source_id="src_1",
                version=1,
                status="inferred",
                definition_json=json.dumps({"metrics": [], "dimensions": [], "relationships": [], "glossary": []}),
                created_by="seed",
            )
        )
        db.commit()

    return client, {"token_a": token_a, "token_b": token_b, "ws_id": ws_id, "src_id": "src_1"}


def test_ask_answered_early_exit_cache_polling_sse_cancel_and_isolation(tmp_path: Path) -> None:
    """Test answered path with early-exit, cache hit, polling, SSE, cancel, and isolation."""
    fake = FakeLLMProvider(
        responses=[
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(tot_amt) AS net_rev FROM ord_hdr WHERE status_cd = 3",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps({"bullets": ["Summed tot_amt for completed orders (status_cd = 3)."]}),
        ]
    )
    client, ctx = _make_app_and_data(tmp_path, fake)
    headers_a = {"Authorization": f"Bearer {ctx['token_a']}"}
    headers_b = {"Authorization": f"Bearer {ctx['token_b']}"}

    res = client.post(
        "/api/ask",
        json={
            "workspace_id": ctx["ws_id"],
            "connection_id": ctx["src_id"],
            "question": "What is net revenue for 2026?",
        },
        headers=headers_a,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "answered"
    assert body["answer"]["rows"][0]["net_rev"] == 400.0
    assert body["chart_hint"] == "kpi"
    assert "400.0" in body["headline"]
    assert body["reproducibility"]["schema_hash"] == "hash_v1"
    # Early exit used 1 gen call + 1 explain call = 2 calls total
    assert len(fake.calls) == 2

    qid = body["query_log_id"]

    # Polling fallback works and survives
    poll = client.get(f"/api/ask/{qid}", headers=headers_a)
    assert poll.status_code == 200
    assert poll.json()["status"] == "answered"

    # SSE endpoint streams stage event
    sse = client.get(f"/api/ask/{qid}/events", headers=headers_a)
    assert sse.status_code == 200
    assert "event: stage" in sse.text

    # Cancel endpoint
    cancel = client.post(f"/api/ask/{qid}/cancel", headers=headers_a)
    assert cancel.status_code == 200
    assert cancel.json()["cancelled"] is True

    # User B cannot access User A's query
    assert client.get(f"/api/ask/{qid}", headers=headers_b).status_code == 403

    # Cache hit on identical question does NOT invoke LLM again
    cached_res = client.post(
        "/api/ask",
        json={
            "workspace_id": ctx["ws_id"],
            "connection_id": ctx["src_id"],
            "question": "what is net revenue for 2026",
        },
        headers=headers_a,
    )
    assert cached_res.status_code == 200
    assert cached_res.json()["status"] == "answered"
    assert len(fake.calls) == 2


def test_ask_clarify_blocked_abstain_and_error_statuses(tmp_path: Path) -> None:
    """Cover needs_clarification -> clarify, blocked, abstained (after repair), and error."""
    fake = FakeLLMProvider(
        responses=[
            # 1) Clarify response -> SQL after clarification (temp 0, 0.5, 0.7) + explain
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(tot_amt) AS rev FROM ord_hdr WHERE status_cd = 3",
                    "assumptions": ["Completed orders only"],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(tot_amt) AS rev FROM ord_hdr WHERE status_cd = 3",
                    "assumptions": ["Completed orders only"],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(tot_amt) AS rev FROM ord_hdr WHERE status_cd = 3",
                    "assumptions": ["Completed orders only"],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps({"bullets": ["Calculated net revenue."]}),
            # 2) Repair-fail abstain flow: 3 invalid SQLs + 1 invalid repair SQL
            json.dumps({"needs_clarification": False, "sql": "SELECT bad_col FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"needs_clarification": False, "sql": "SELECT bad_col FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"needs_clarification": False, "sql": "SELECT bad_col FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"sql": "SELECT still_bad FROM ord_hdr", "assumptions": []}),
        ]
    )
    client, ctx = _make_app_and_data(tmp_path, fake)
    headers_a = {"Authorization": f"Bearer {ctx['token_a']}"}

    # Blocked status
    blocked = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "DROP TABLE ord_hdr"},
        headers=headers_a,
    )
    assert blocked.status_code == 200
    assert blocked.json()["status"] == "blocked"

    # Needs clarification -> clarify -> answered (never re-triggers)
    clar = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "What is revenue in 2026?"},
        headers=headers_a,
    )
    assert clar.status_code == 200
    clar_body = clar.json()
    assert clar_body["status"] == "needs_clarification"
    assert clar_body["clarification"] is not None

    resumed = client.post(
        "/api/ask/clarify",
        json={
            "workspace_id": ctx["ws_id"],
            "query_log_id": clar_body["query_log_id"],
            "selected_option_id": "net_revenue",
        },
        headers=headers_a,
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "answered"

    # Abstained status (after 1 repair attempt fails)
    abstained = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": ctx["src_id"], "question": "Show impossible column for 2026"},
        headers=headers_a,
    )
    assert abstained.status_code == 200
    assert abstained.json()["status"] == "abstained"

    # Missing source returns 404 structured error
    err = client.post(
        "/api/ask",
        json={"workspace_id": ctx["ws_id"], "connection_id": "missing_src", "question": "Count orders in 2026"},
        headers=headers_a,
    )
    assert err.status_code == 404
    assert err.json()["code"] == "SOURCE_NOT_FOUND"
