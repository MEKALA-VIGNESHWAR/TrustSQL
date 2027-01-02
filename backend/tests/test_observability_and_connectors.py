"""Tests for Milestone 7: DuckDB & MySQL connectors, OpenTelemetry/Prometheus observability, and retention."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.core.errors import AppError
from app.core.observability import ASK_STAGE_NAMES, clear_recent_spans, get_recent_spans
from app.core.uploads import cleanup_expired_staging_datasets
from app.core.validator import validate_sql
from app.db.adapters.duckdb_adapter import DuckDBAdapter
from app.db.adapters.mysql import (
    MySQLAdapter,
    _normalize_mysql_dsn,
    evaluate_mysql_privileges,
)
from app.db.base import Base
from app.db.models import UploadedDataset, User, Workspace
from app.db.session import get_engine, get_session_factory
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app


def _create_seed_duckdb(db_file: Path) -> str:
    """Create a real on-disk DuckDB analytical database with PKs and FKs."""
    conn = duckdb.connect(str(db_file))
    try:
        conn.execute(
            "CREATE TABLE customers ("
            "customer_id INTEGER PRIMARY KEY, "
            "name VARCHAR NOT NULL, "
            "region VARCHAR"
            ")"
        )
        conn.execute(
            "CREATE TABLE orders ("
            "order_id INTEGER PRIMARY KEY, "
            "customer_id INTEGER REFERENCES customers(customer_id), "
            "order_date DATE, "
            "revenue DOUBLE"
            ")"
        )
        conn.execute(
            "INSERT INTO customers VALUES "
            "(1, 'Acme Corp', 'North'), "
            "(2, 'Globex', 'South')"
        )
        conn.execute(
            "INSERT INTO orders VALUES "
            "(101, 1, DATE '2026-01-15', 500.0), "
            "(102, 1, DATE '2026-02-10', 750.0), "
            "(103, 2, DATE '2026-02-20', 300.0)"
        )
    finally:
        conn.close()
    return f"duckdb:///{db_file.as_posix()}"


def test_duckdb_adapter_schema_relationships_readonly_row_limit_and_timeout(
    tmp_path: Path,
) -> None:
    """Verify real DuckDBAdapter schema/FK discovery, read-only isolation, row caps, and interrupt timeout."""
    duck_file = tmp_path / "analytics.duckdb"
    dsn = _create_seed_duckdb(duck_file)

    # Writable or in-memory DuckDB adapters fail read-only test
    assert DuckDBAdapter(dsn, readonly_mode=False).test().is_readonly is False
    assert DuckDBAdapter(":memory:", readonly_mode=True).test().is_readonly is False

    adapter = DuckDBAdapter(dsn, timeout_s=5)
    try:
        ro = adapter.test()
        assert ro.is_readonly is True, ro.reason
        assert adapter.get_dialect() == "duckdb"

        schema = adapter.get_schema()
        table_names = [t.name for t in schema]
        assert table_names == ["customers", "orders"]
        cust_tbl = next(t for t in schema if t.name == "customers")
        pk_cols = [c.name for c in cust_tbl.columns if c.is_primary_key]
        assert pk_cols == ["customer_id"]

        rels = adapter.get_relationships()
        assert len(rels) == 1
        assert rels[0].from_table == "orders"
        assert rels[0].from_column == "customer_id"
        assert rels[0].to_table == "customers"
        assert rels[0].to_column == "customer_id"

        sample = adapter.get_sample_data("orders", limit=2)
        assert len(sample.rows) == 2

        with pytest.raises(AppError) as not_found:
            adapter.get_sample_data("nonexistent_table")
        assert not_found.value.code == "TABLE_NOT_FOUND"

        # Row limit & truncation flag
        res = adapter.execute_readonly(
            "SELECT order_id, revenue FROM orders ORDER BY order_id",
            max_rows=2,
        )
        assert len(res.rows) == 2
        assert res.truncated is True
        assert res.rows[0]["revenue"] == 500.0

        # Direct write attempt on DuckDB read-only connection is blocked by DuckDB engine itself
        with pytest.raises(duckdb.Error):
            adapter.execute_readonly("DELETE FROM orders WHERE order_id = 101")

        # Expensive cross-product range query is interrupted by monotonic timer -> QUERY_TIMEOUT (408)
        with pytest.raises(AppError) as timeout_err:
            adapter.execute_readonly(
                "SELECT COUNT(*) FROM range(50000) a, range(50000) b",
                timeout_s=0.05,
            )
        assert timeout_err.value.code == "QUERY_TIMEOUT"
        assert timeout_err.value.status_code == 408

        # Subsequent queries still execute cleanly
        after = adapter.execute_readonly("SELECT SUM(revenue) AS total FROM orders")
        assert after.rows[0]["total"] == 1550.0
    finally:
        adapter.close()


def test_mysql_privilege_evaluator_and_dialect_validator() -> None:
    """Verify MySQL privilege checks, DSN normalization, and DuckDB/MySQL AST security rules."""
    assert _normalize_mysql_dsn("mysql://ro:pw@db.internal:3306/shop") == (
        "mysql+pymysql://ro:pw@db.internal:3306/shop"
    )

    # Read-only grants pass
    ro_ok = evaluate_mysql_privileges(
        [
            "GRANT USAGE ON *.* TO `ro_user`@`%`",
            "GRANT SELECT ON `analytics`.* TO `ro_user`@`%`",
        ]
    )
    assert ro_ok.is_readonly is True

    # Write or admin grants are rejected
    for bad_grant in (
        ["GRANT ALL PRIVILEGES ON *.* TO `root`@`%` WITH GRANT OPTION"],
        ["GRANT SELECT, INSERT ON `analytics`.* TO `app`@`%`"],
        ["GRANT SELECT, FILE ON *.* TO `exporter`@`%`"],
        ["GRANT SELECT ON `analytics`.* TO `mgr`@`%` WITH GRANT OPTION"],
    ):
        chk = evaluate_mysql_privileges(bad_grant)
        assert chk.is_readonly is False

    # Validator blocks DuckDB external file readers & MySQL dangerous functions/catalogs
    allowed = {"orders": {"order_id", "revenue"}}
    for dialect, bad_sql in (
        ("duckdb", "SELECT * FROM read_csv_auto('/etc/passwd')"),
        ("duckdb", "SELECT * FROM duckdb_secrets()"),
        ("mysql", "SELECT * FROM mysql.user"),
        ("mysql", "SELECT * FROM performance_schema.threads"),
        ("mysql", "SELECT SLEEP(5) FROM orders"),
        ("mysql", "SELECT LOAD_FILE('/etc/passwd') FROM orders"),
    ):
        vr, vq = validate_sql(bad_sql, dialect=dialect, allowed_schema=allowed)  # type: ignore[arg-type]
        assert vr.valid is False, f"Expected {bad_sql} on {dialect} to be blocked"
        assert vq is None

    # Legitimate queries pass on both DuckDB and MySQL dialects
    for dialect in ("duckdb", "mysql"):
        vr_ok, vq_ok = validate_sql(
            "SELECT SUM(revenue) AS rev FROM orders",
            dialect=dialect,  # type: ignore[arg-type]
            allowed_schema=allowed,
        )
        assert vr_ok.valid is True, vr_ok.errors
        assert vq_ok is not None

    # MySQLAdapter execute_readonly enforces READ ONLY session transaction and row cap
    mysql_adapter = MySQLAdapter("mysql://ro:secret@127.0.0.1:3306/shop", timeout_s=5)
    mock_conn = MagicMock()
    mock_result = MagicMock()
    mock_result.keys.return_value = ["order_id", "revenue"]
    mock_result.fetchmany.return_value = [(1, 100.0), (2, 200.0), (3, 300.0)]
    mock_conn.execute.return_value = mock_result

    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    mysql_adapter._engine = mock_engine

    qres = mysql_adapter.execute_readonly("SELECT order_id, revenue FROM orders", max_rows=2)
    assert qres.truncated is True
    assert len(qres.rows) == 2
    executed_sqls = [str(call.args[0]) for call in mock_conn.execute.call_args_list]
    assert any("SET SESSION TRANSACTION READ ONLY" in s for s in executed_sqls)


def test_duckdb_ask_pipeline_stage_timings_otel_spans_and_prometheus_metrics(
    tmp_path: Path,
) -> None:
    """Verify full Ask pipeline over DuckDB records all 6 stage timings, OTel spans, and /api/metrics."""
    duck_file = tmp_path / "ask_duck.duckdb"
    duck_dsn = _create_seed_duckdb(duck_file)

    app_db = tmp_path / "obs_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()
    clear_recent_spans()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-observability-32ch",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "duck_warehouse", "name": "Duck Warehouse", "dialect": "duckdb", "dsn": duck_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
        metrics_enabled=True,
    )

    def _duck_llm_handler(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps(
                {"bullets": ["Joined orders with customers by customer_id and summed revenue by region."]}
            )
        return json.dumps(
            {
                "needs_clarification": False,
                "clarification_question": None,
                "clarification_options": [],
                "sql": (
                    "SELECT c.region, SUM(o.revenue) AS total_revenue "
                    "FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                    "WHERE EXTRACT(YEAR FROM o.order_date) = 2026 "
                    "GROUP BY c.region ORDER BY total_revenue DESC"
                ),
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    fake_llm = FakeLLMProvider(handler=_duck_llm_handler)

    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    with TestClient(app) as client:
        tok = client.post(
            "/api/auth/register",
            json={"email": "obs@trustsql.test", "full_name": "Obs Owner", "password": "Password123!"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]
        src_resp = client.post(
            f"/api/workspaces/{ws_id}/sources",
            json={"catalog_id": "duck_warehouse"},
            headers=headers,
        )
        assert src_resp.status_code == 201, src_resp.text
        src_id = src_resp.json()["id"]
        assert src_resp.json()["dialect"] == "duckdb"

        prof = client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=headers)
        assert prof.status_code == 200, prof.text

        ask_resp = client.post(
            "/api/ask",
            json={
                "workspace_id": ws_id,
                "connection_id": src_id,
                "question": "Show gross revenue by region for 2026",
            },
            headers=headers,
        )
        assert ask_resp.status_code == 200, ask_resp.text
        body = ask_resp.json()
        assert body["status"] == "answered"
        assert body["answer"]["rows"][0]["region"] == "North"
        assert body["answer"]["rows"][0]["total_revenue"] == 1250.0

        # Verify all 6 individual Ask stages were timed
        stage_timings = body["timing"]["stage_timings_ms"]
        for expected_stage in ASK_STAGE_NAMES:
            assert expected_stage in stage_timings, f"Missing stage timing: {expected_stage}"
            assert stage_timings[expected_stage] >= 0.0

        # Verify OpenTelemetry spans were recorded
        span_names = {sp.name for sp in get_recent_spans()}
        for expected_stage in ASK_STAGE_NAMES:
            assert f"ask.{expected_stage}" in span_names
        assert "http.request" in span_names

        # Verify Prometheus metrics endpoint
        metrics_resp = client.get("/api/metrics")
        assert metrics_resp.status_code == 200
        prom_text = metrics_resp.text
        assert "trustsql_up 1" in prom_text
        assert 'trustsql_ask_queries_total{dialect="duckdb",status="answered"}' in prom_text
        assert 'trustsql_ask_stage_duration_ms_count{stage="query_execution"}' in prom_text
        assert "trustsql_http_requests_total" in prom_text
        assert "trustsql_worker_capacity" in prom_text
        assert "trustsql_background_jobs_total" in prom_text


def test_dataset_retention_cleanup(tmp_path: Path) -> None:
    """Verify abandoned temporary upload artifacts are purged while active imported datasets remain."""
    ret_db = tmp_path / "retention.db"
    db_url = f"sqlite+pysqlite:///{ret_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(db_url))
    factory = get_session_factory(db_url)

    stale_file = tmp_path / "stale_upload.csv"
    stale_file.write_text("a,b\n1,2\n", encoding="utf-8")
    active_file = tmp_path / "active_imported.db"
    active_file.write_text("keep", encoding="utf-8")

    old_ts = datetime.now(UTC) - timedelta(hours=48)
    with factory() as db:
        u = User(email="ret@test.local", full_name="Ret", password_hash="x")
        db.add(u)
        db.flush()
        ws = Workspace(name="Ret WS", owner_id=u.id)
        db.add(ws)
        db.flush()

        stale_ds = UploadedDataset(
            workspace_id=ws.id,
            original_filename="stale.csv",
            file_type="csv",
            file_size_bytes=10,
            file_path=str(stale_file),
            status="uploaded",
            created_at=old_ts,
        )
        imported_ds = UploadedDataset(
            workspace_id=ws.id,
            original_filename="active.csv",
            file_type="csv",
            file_size_bytes=10,
            file_path=str(active_file),
            status="imported",
            created_at=old_ts,
        )
        db.add_all([stale_ds, imported_ds])
        db.commit()
        imported_id = imported_ds.id

        purged = cleanup_expired_staging_datasets(db, retention_hours=24)
        assert purged == 1
        assert not stale_file.exists()
        assert active_file.exists()
        assert db.get(UploadedDataset, imported_id) is not None
