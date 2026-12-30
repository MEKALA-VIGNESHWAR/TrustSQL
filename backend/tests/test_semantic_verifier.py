"""Unit and pipeline integration tests for semantic SQL verification and real retrieval features."""

from __future__ import annotations

import json
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.ask import get_llm_provider_override
from app.config import Settings
from app.core.crypto import encrypt_secret
from app.core.retrieval import (
    ColumnValueDoc,
    SchemaDoc,
    VerifiedExampleDoc,
    build_retriever,
    compute_lexical_schema_relevance,
)
from app.core.semantic_verifier import verify_sql_semantics
from app.db.adapters.sqlite import SqliteAdapter
from app.db.base import Base
from app.db.models import DataSource, SchemaMetadata, SemanticLayerVersion
from app.db.session import get_session_factory
from app.llm import FakeLLMProvider
from app.main import create_app
from app.schemas.schema import ColumnProfile, RelationshipProfile, TableProfile
from app.schemas.semantic import SemanticLayerPayload, SemanticMetricDef


def _sample_orders_tables() -> tuple[list[TableProfile], list[RelationshipProfile]]:
    """Build representative orders + order_items profiles for semantic verifier tests."""
    orders = TableProfile(
        name="orders",
        schema_name="public",
        row_count=100,
        table_role="fact",
        columns=[
            ColumnProfile(
                name="order_id",
                data_type="INTEGER",
                nullable=False,
                is_primary_key=True,
                null_pct=0.0,
                unique_pct=100.0,
                column_role="identifier",
            ),
            ColumnProfile(
                name="region",
                data_type="TEXT",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=4.0,
                column_role="dimension",
            ),
            ColumnProfile(
                name="order_date",
                data_type="DATE",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=80.0,
                column_role="date",
            ),
            ColumnProfile(
                name="quantity",
                data_type="INTEGER",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=10.0,
                column_role="measure",
            ),
            ColumnProfile(
                name="revenue_amount",
                data_type="NUMERIC",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=95.0,
                column_role="measure",
            ),
            ColumnProfile(
                name="discount_amount",
                data_type="NUMERIC",
                nullable=True,
                is_primary_key=False,
                null_pct=20.0,
                unique_pct=50.0,
                column_role="measure",
            ),
        ],
    )
    order_items = TableProfile(
        name="order_items",
        schema_name="public",
        row_count=350,
        table_role="fact",
        columns=[
            ColumnProfile(
                name="item_id",
                data_type="INTEGER",
                nullable=False,
                is_primary_key=True,
                null_pct=0.0,
                unique_pct=100.0,
                column_role="identifier",
            ),
            ColumnProfile(
                name="order_id",
                data_type="INTEGER",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=28.5,
                column_role="identifier",
            ),
            ColumnProfile(
                name="qty",
                data_type="INTEGER",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=5.0,
                column_role="measure",
            ),
            ColumnProfile(
                name="unit_prc",
                data_type="NUMERIC",
                nullable=False,
                is_primary_key=False,
                null_pct=0.0,
                unique_pct=40.0,
                column_role="measure",
            ),
        ],
    )
    rels = [
        RelationshipProfile(
            from_table="order_items",
            from_column="order_id",
            to_table="orders",
            to_column="order_id",
            origin="enforced",
            confidence=1.0,
        )
    ]
    return [orders, order_items], rels


def test_semantic_verifier_catches_revenue_vs_quantity_and_missing_date_filter() -> None:
    """Catch 'total revenue last month' answered by SUM(quantity) or without date filter."""
    tables, rels = _sample_orders_tables()

    # Classic prompt example: "What was our total revenue last month?" -> SELECT SUM(quantity) FROM orders
    bad_metric = verify_sql_semantics(
        question="What was our total revenue last month?",
        sql="SELECT SUM(quantity) FROM orders",
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert bad_metric.verified is False
    codes = {i.code for i in bad_metric.issues}
    assert "METRIC_COLUMN_MISMATCH" in codes
    assert "MISSING_DATE_FILTER" in codes
    assert bad_metric.suggested_repair is not None

    # Correct monetary column + date filter passes verification
    good_sql = verify_sql_semantics(
        question="What was our total revenue last month?",
        sql=(
            "SELECT SUM(revenue_amount) AS total_rev FROM orders "
            "WHERE order_date >= '2026-11-01' AND order_date < '2026-12-01'"
        ),
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert good_sql.verified is True
    assert good_sql.score >= 0.9


def test_semantic_verifier_catches_fanout_group_by_agg_nulls_and_confirmed_metrics() -> None:
    """Catch 1-to-many fan-out inflation, missing GROUP BY, wrong agg, '= NULL', and semantic defs."""
    tables, rels = _sample_orders_tables()

    # 1. 1-to-many fan-out duplicate aggregation risk
    fanout = verify_sql_semantics(
        question="What is total revenue across order items?",
        sql=(
            "SELECT SUM(o.revenue_amount) AS rev "
            "FROM orders o JOIN order_items oi ON o.order_id = oi.order_id"
        ),
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert fanout.verified is False
    assert any(i.code == "FANOUT_DUPLICATE_AGGREGATION_RISK" for i in fanout.issues)

    # 2. Missing GROUP BY when question asks "by region"
    no_gb = verify_sql_semantics(
        question="Show total revenue_amount by region",
        sql="SELECT SUM(revenue_amount) AS rev FROM orders",
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert no_gb.verified is False
    assert any(i.code == "MISSING_GROUP_BY_DIMENSION" for i in no_gb.issues)

    # 3. Wrong aggregation function ('how many' answered with SUM)
    wrong_agg = verify_sql_semantics(
        question="How many orders are there?",
        sql="SELECT SUM(quantity) FROM orders",
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert wrong_agg.verified is False
    assert any(i.code == "WRONG_AGGREGATION_FUNCTION" for i in wrong_agg.issues)

    # 4. Unsafe '= NULL' predicate
    bad_null = verify_sql_semantics(
        question="Count orders with missing discount",
        sql="SELECT COUNT(*) FROM orders WHERE discount_amount = NULL",
        dialect="postgresql",
        tables=tables,
        relationships=rels,
    )
    assert bad_null.verified is False
    assert any(i.code == "UNSAFE_NULL_COMPARISON" for i in bad_null.issues)

    # 5. Confirmed semantic-layer metric definition mismatch
    sem_layer = SemanticLayerPayload(
        metrics=[
            SemanticMetricDef(
                id="net_revenue",
                name="Net Revenue",
                table_name="orders",
                sql_expression="SUM(revenue_amount - COALESCE(discount_amount, 0))",
                synonyms=["net sales"],
                status="confirmed",
            )
        ]
    )
    sem_mismatch = verify_sql_semantics(
        question="What is our net sales?",
        sql="SELECT COUNT(*) AS net_sales FROM orders",
        dialect="postgresql",
        tables=tables,
        relationships=rels,
        semantic_layer=sem_layer,
    )
    assert sem_mismatch.verified is False
    assert any(i.code == "SEMANTIC_DEFINITION_MISMATCH" for i in sem_mismatch.issues)


def test_real_retrieval_similarity_scores_not_hardcoded(tmp_path: Path) -> None:
    """ChromaRetriever computes real [0, 1] cosine similarity scores and lexical overlap."""
    retriever = build_retriever(
        str(tmp_path / "chroma"), "all-MiniLM-L6-v2", preload_embeddings=False
    )
    retriever.index_schema_items(
        "ws_1",
        "src_1",
        [
            SchemaDoc(table_name="orders", column_name="revenue_amount", text="orders revenue_amount total sales"),
            SchemaDoc(table_name="customers", column_name="city", text="customers city region"),
        ],
    )
    retriever.index_column_values(
        "ws_1", "src_1", [ColumnValueDoc(table_name="customers", column_name="city", value="Mumbai")]
    )
    retriever.index_verified_examples(
        "ws_1",
        "src_1",
        [
            VerifiedExampleDoc(
                example_id="ex_1",
                question="What is total revenue from orders?",
                sql="SELECT SUM(revenue_amount) FROM orders",
            )
        ],
    )

    hit = retriever.retrieve("ws_1", "src_1", "What is total revenue from orders?")
    assert 0.5 < hit.top_schema_score <= 1.0
    assert 0.9 < hit.top_example_similarity <= 1.0

    # Empty store returns 0.0, never a fabricated 0.7 / 0.85
    empty_hit = retriever.retrieve("ws_other", "src_other", "Unrelated query")
    assert empty_hit.top_schema_score == 0.0
    assert empty_hit.top_example_similarity == 0.0

    lex_hi = compute_lexical_schema_relevance(
        "total revenue_amount in orders", ["orders"], ["order_id", "revenue_amount"]
    )
    lex_lo = compute_lexical_schema_relevance(
        "astronaut moon crater telemetry", ["orders"], ["order_id", "revenue_amount"]
    )
    assert lex_hi > 0.5
    assert lex_lo == 0.0


def test_ask_pipeline_repairs_semantic_mismatch_and_abstains_when_unfixable(
    tmp_path: Path,
) -> None:
    """Pipeline rejects SUM(qty) for net revenue, repairs to SUM(tot_amt), and abstains if unfixable."""
    app_db = tmp_path / "app.db"
    target_db = tmp_path / "target.db"

    rw = SqliteAdapter(f"sqlite+pysqlite:///{target_db}", readonly_mode=False)
    rw.connect()
    with rw._require_engine().begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ord_hdr ("
                "ord_id INTEGER PRIMARY KEY, qty INTEGER, tot_amt REAL, status_cd INTEGER)"
            )
        )
        conn.execute(
            text("INSERT INTO ord_hdr VALUES (1, 5, 200.0, 3), (2, 3, 120.0, 3)")
        )
    rw.close()

    fake = FakeLLMProvider(
        responses=[
            # Question 1: 3 candidates wrongly sum `qty` for net revenue -> triggers 1-step semantic repair!
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr WHERE status_cd = 3", "assumptions": [], "uses_approved_metric": True}),
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr WHERE status_cd = 3", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr WHERE status_cd = 3", "assumptions": [], "uses_approved_metric": False}),
            # Repair call fixes it to SUM(tot_amt)!
            json.dumps({"sql": "SELECT SUM(tot_amt) AS rev FROM ord_hdr WHERE status_cd = 3", "assumptions": []}),
            # Explain call
            json.dumps({"bullets": ["Summed tot_amt for completed orders."]}),
            # Question 2: Repair ALSO insists on SUM(qty) -> pipeline MUST abstain, never return wrong answer!
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"needs_clarification": False, "sql": "SELECT SUM(qty) AS rev FROM ord_hdr", "assumptions": [], "uses_approved_metric": False}),
            json.dumps({"sql": "SELECT SUM(qty) AS rev FROM ord_hdr", "assumptions": []}),
        ]
    )

    fernet_key = Fernet.generate_key().decode("ascii")
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{app_db}",
        target_db_url=f"sqlite+pysqlite:///{target_db}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=fernet_key,
        chroma_persist_dir=str(tmp_path / "chroma"),
        confidence_abstain=0.25,
    )
    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake
    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)
    client = TestClient(app)

    tok = client.post(
        "/api/auth/register",
        json={"email": "sem@example.com", "password": "Password123!", "full_name": "Sem"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}
    ws_id = client.post("/api/workspaces", json={"name": "Sem WS"}, headers=headers).json()["id"]

    SessionLocal = get_session_factory(settings.app_db_url)
    with SessionLocal() as db:
        db.add(
            DataSource(
                id="src_sem",
                workspace_id=ws_id,
                catalog_id="demo_shop",
                name="Demo Shop",
                dialect="sqlite",
                encrypted_dsn=encrypt_secret(f"sqlite+pysqlite:///{target_db}", fernet_key),
                status="verified",
                schema_hash="h_sem",
            )
        )
        db.add(
            SchemaMetadata(
                workspace_id=ws_id,
                source_id="src_sem",
                schema_hash="h_sem",
                send_sample_values=True,
                tables_json=json.dumps(
                    [
                        {
                            "name": "ord_hdr",
                            "schema_name": "main",
                            "row_count": 2,
                            "columns": [
                                {"name": "ord_id", "data_type": "INTEGER", "nullable": False, "is_primary_key": True, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "qty", "data_type": "INTEGER", "nullable": False, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "tot_amt", "data_type": "REAL", "nullable": False, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 100.0},
                                {"name": "status_cd", "data_type": "INTEGER", "nullable": False, "is_primary_key": False, "null_pct": 0.0, "unique_pct": 50.0},
                            ],
                        }
                    ]
                ),
            )
        )
        db.add(
            SemanticLayerVersion(
                workspace_id=ws_id,
                source_id="src_sem",
                version=1,
                status="inferred",
                definition_json=json.dumps({"metrics": [], "dimensions": [], "relationships": [], "glossary": []}),
                created_by="seed",
            )
        )
        db.commit()

    # 1. Semantic verifier blocks SUM(qty), repair fixes to SUM(tot_amt) = 320.0
    r1 = client.post(
        "/api/ask",
        json={"workspace_id": ws_id, "connection_id": "src_sem", "question": "What is total net revenue in 2026?"},
        headers=headers,
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["status"] == "answered"
    assert b1["answer"]["rows"][0]["rev"] == 320.0
    assert b1["semantic_verification"]["verified"] is True

    # 2. Unrepaired semantic mismatch MUST abstain rather than return SUM(qty) = 8!
    r2 = client.post(
        "/api/ask",
        json={"workspace_id": ws_id, "connection_id": "src_sem", "question": "Show total gross revenue in 2026"},
        headers=headers,
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["status"] == "abstained"
    assert b2["semantic_verification"]["verified"] is False
    assert any("METRIC_COLUMN_MISMATCH" == i["code"] for i in b2["semantic_verification"]["issues"])
