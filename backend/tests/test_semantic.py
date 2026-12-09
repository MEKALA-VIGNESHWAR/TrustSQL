"""Tests for semantic layer versioning, approval status, synonyms, YAML I/O, and metric tests."""

import json
import sqlite3
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.deps import limiter
from app.config import Settings
from app.core.semantic import is_approved, match_semantic_terms, validate_metric_sql
from app.db.base import Base
from app.db.session import get_engine
from app.main import create_app
from app.schemas.semantic import (
    SemanticDimensionDef,
    SemanticGlossaryDef,
    SemanticLayerPayload,
    SemanticMetricDef,
)


def _setup_app(tmp_path: Path) -> TestClient:
    """Create isolated TestClient with a profiled demo SQLite target source."""
    target_db = tmp_path / "target_sem.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            "CREATE TABLE ord_hdr (ord_id INTEGER PRIMARY KEY, status_cd INTEGER, net_amt REAL)"
        )
        conn.execute("INSERT INTO ord_hdr VALUES (1, 3, 150.0), (2, 3, 250.0), (3, 4, 99.0)")
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    catalog = json.dumps(
        [{"id": "demo_shop", "name": "Demo Shop", "dialect": "sqlite", "dsn": target_dsn}]
    )
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-semantic-suite-32",
        encryption_key=Fernet.generate_key().decode("utf-8"),
        server_sources_json=catalog,
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings))


def test_semantic_approval_synonym_matching_and_sql_guard() -> None:
    """Only confirmed definitions are approved; synonyms match; unsafe SQL is blocked."""
    assert is_approved("confirmed") is True
    assert is_approved("inferred") is False
    assert is_approved("needs_review") is False

    layer = SemanticLayerPayload(
        metrics=[
            SemanticMetricDef(
                id="net_revenue",
                name="Net Revenue",
                sql_expression="SUM(net_amt)",
                table_name="ord_hdr",
                synonyms=["turnover", "net sales"],
                status="confirmed",
            )
        ],
        dimensions=[
            SemanticDimensionDef(
                id="order_status",
                name="Order Status",
                table_name="ord_hdr",
                column_name="status_cd",
                synonyms=["status"],
                status="inferred",
            )
        ],
        glossary=[
            SemanticGlossaryDef(
                term="completed orders",
                definition="Orders with status_cd = 3",
                synonyms=["approved orders"],
                status="confirmed",
            )
        ],
    )
    matches = match_semantic_terms("Show turnover for approved orders by status", layer)
    assert matches["metrics"] == ["net_revenue"]
    assert matches["dimensions"] == ["order_status"]
    assert matches["glossary"] == ["completed orders"]

    assert validate_metric_sql("SELECT SUM(net_amt) FROM ord_hdr")[0] is True
    assert validate_metric_sql("DROP TABLE ord_hdr")[0] is False
    assert validate_metric_sql("SELECT 1; DELETE FROM ord_hdr")[0] is False
    assert validate_metric_sql("WITH x AS (DELETE FROM ord_hdr RETURNING *) SELECT * FROM x")[0] is False


def test_semantic_api_bootstrap_versioning_test_metric_yaml_and_isolation(
    tmp_path: Path,
) -> None:
    """Semantic API bootstraps inferred drafts, versions updates, tests metrics, and isolates tenants."""
    with _setup_app(tmp_path) as client:
        reg_a = client.post(
            "/api/auth/register",
            json={"email": "a@example.com", "full_name": "A", "password": "Password123!"},
        )
        headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
        ws_a = client.get("/api/workspaces", headers=headers_a).json()[0]["id"]

        reg_b = client.post(
            "/api/auth/register",
            json={"email": "b@example.com", "full_name": "B", "password": "Password123!"},
        )
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

        src_id = client.post(
            f"/api/workspaces/{ws_a}/sources",
            json={"catalog_id": "demo_shop"},
            headers=headers_a,
        ).json()["id"]

        # Bootstrap requires profiled schema
        assert (
            client.post(
                f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/bootstrap",
                headers=headers_a,
            ).status_code
            == 400
        )

        client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/profile",
            headers=headers_a,
        )

        # Bootstrap creates v1 marked inferred
        boot = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/bootstrap",
            headers=headers_a,
        )
        assert boot.status_code == 201
        v1 = boot.json()
        assert v1["version"] == 1
        assert v1["status"] == "inferred"
        assert v1["approved_count"] == 0
        assert v1["unverified_count"] > 0

        # Confirm one metric -> creates v2 with status needs_review
        updated_layer = v1["layer"]
        updated_layer["metrics"][0]["status"] = "confirmed"
        upd = client.put(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic",
            json=updated_layer,
            headers=headers_a,
        )
        assert upd.status_code == 200
        assert upd.json()["version"] == 2
        assert upd.json()["approved_count"] == 1
        assert upd.json()["status"] == "needs_review"

        # test-metric valid & blocked
        ok_test = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/test-metric",
            json={"sql_expression": "SUM(net_amt)", "table_name": "ord_hdr", "filters": "status_cd = 3"},
            headers=headers_a,
        )
        assert ok_test.status_code == 200
        assert ok_test.json()["valid"] is True
        assert float(ok_test.json()["sample_value"]) == 400.0

        bad_test = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/test-metric",
            json={"sql_expression": "1); DROP TABLE ord_hdr; --", "table_name": "ord_hdr"},
            headers=headers_a,
        )
        assert bad_test.status_code == 200
        assert bad_test.json()["valid"] is False

        # YAML export & import creates v3
        yaml_exp = client.get(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/export-yaml",
            headers=headers_a,
        )
        assert yaml_exp.status_code == 200
        yaml_imp = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/semantic/import-yaml",
            json={"yaml_text": yaml_exp.json()["yaml_text"]},
            headers=headers_a,
        )
        assert yaml_imp.status_code == 200
        assert yaml_imp.json()["version"] == 3

        # Cross-workspace isolation
        assert (
            client.get(
                f"/api/workspaces/{ws_a}/sources/{src_id}/semantic",
                headers=headers_b,
            ).status_code
            == 403
        )
