"""Tests for P0 #3 (durable Ask jobs, restart recovery, retry, cancel) and P1 #5 (4-dialect SQL security matrix)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.core.jobs import JobManager, job_manager
from app.core.validator import SQLDialect, validate_sql
from app.db.adapters.duckdb_adapter import DuckDBAdapter
from app.db.base import Base
from app.db.models import BackgroundJob, QueryLog
from app.db.session import get_engine, get_session_factory
from app.llm import FakeLLMProvider, LLMRequest
from app.main import create_app

# ---------------------------------------------------------------------------
# P0 #3: Durable Ask Jobs — Restart Recovery, Retry, and Cancellation
# ---------------------------------------------------------------------------


def test_durable_ask_job_restart_recovery_retry_and_cancel(tmp_path: Path) -> None:
    """Verify abandoned running/queued Ask jobs recover on startup, retry transient errors, and honor cancel."""
    target_db = tmp_path / "durable_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, region TEXT, amount REAL)")
        conn.execute("INSERT INTO sales VALUES (1, 'North', 400.0), (2, 'South', 600.0)")
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "durable_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-durable-ask-32chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "shop", "name": "Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )

    attempts_seen = {"count": 0}

    def _flaky_then_ok(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Summed sales amount across all regions."]})
        attempts_seen["count"] += 1
        if attempts_seen["count"] <= 2:
            raise RuntimeError("Simulated transient provider outage")
        return json.dumps(
            {
                "needs_clarification": False,
                "sql": "SELECT SUM(amount) AS total_amount FROM sales",
                "assumptions": [],
                "uses_approved_metric": True,
            }
        )

    fake_llm = FakeLLMProvider(handler=_flaky_then_ok)
    app = create_app(settings)
    app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

    try:
        with TestClient(app) as client:
            tok = client.post(
                "/api/auth/register",
                json={"email": "owner@durable.test", "full_name": "Owner", "password": "Password123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]
            src_id = client.post(
                f"/api/workspaces/{ws_id}/sources",
                json={"catalog_id": "shop"},
                headers=headers,
            ).json()["id"]
            client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=headers)

            # 1. Simulate a server restart that left an abandoned `status="running"` Ask job in the DB
            factory = get_session_factory(app_db_url)
            with factory() as db:
                abandoned_qlog = QueryLog(
                    workspace_id=ws_id,
                    source_id=src_id,
                    question="What is gross revenue for 2026?",
                    normalized_question="what is gross revenue for 2026",
                    status="running",
                    current_stage="writing_query",
                )
                db.add(abandoned_qlog)
                db.flush()

                abandoned_job = BackgroundJob(
                    workspace_id=ws_id,
                    job_type="ask_query",
                    idempotency_key=f"ask:{abandoned_qlog.id}",
                    status="running",
                    attempts=0,
                    max_attempts=3,
                    payload_json=json.dumps(
                        {
                            "query_log_id": abandoned_qlog.id,
                            "workspace_id": ws_id,
                            "source_id": src_id,
                            "question": abandoned_qlog.question,
                            "actor": "owner@durable.test",
                        }
                    ),
                )
                # Also simulate an exhausted abandoned job that must be marked failed (not looped)
                exhausted_job = BackgroundJob(
                    workspace_id=ws_id,
                    job_type="ask_query",
                    idempotency_key="ask:exhausted",
                    status="running",
                    attempts=3,
                    max_attempts=3,
                    payload_json=json.dumps({"query_log_id": "missing"}),
                )
                # And a cancelled queued job that must NOT be recovered
                cancelled_qlog = QueryLog(
                    workspace_id=ws_id,
                    source_id=src_id,
                    question="Cancelled before restart",
                    normalized_question="cancelled before restart",
                    status="running",
                    current_stage="understanding",
                )
                db.add(cancelled_qlog)
                db.flush()
                cancelled_job = BackgroundJob(
                    workspace_id=ws_id,
                    job_type="ask_query",
                    idempotency_key=f"ask:{cancelled_qlog.id}",
                    status="queued",
                    attempts=0,
                    max_attempts=2,
                    payload_json=json.dumps({"query_log_id": cancelled_qlog.id}),
                )
                db.add_all([abandoned_job, exhausted_job, cancelled_job])
                db.commit()

                abandoned_qlog_id = abandoned_qlog.id
                abandoned_job_id = abandoned_job.id
                exhausted_job_id = exhausted_job.id
                cancelled_qlog_id = cancelled_qlog.id
                cancelled_job_id = cancelled_job.id

            # Cancel the queued job via API before restart recovery
            cancel_resp = client.post(f"/api/ask/{cancelled_qlog_id}/cancel", headers=headers)
            assert cancel_resp.status_code == 200

            # Run startup recovery synchronously (simulating fresh process boot)
            job_manager.configure_settings(settings)
            job_manager.configure_llm_provider(fake_llm)
            recovered = job_manager.recover_unfinished_jobs(app_db_url, run_async=False)
            assert abandoned_job_id in recovered
            assert cancelled_job_id not in recovered
            assert exhausted_job_id not in recovered

            # Abandoned job retried after transient failure #1 and succeeded on attempt #2!
            with factory() as db:
                rec_job = db.get(BackgroundJob, abandoned_job_id)
                assert rec_job is not None
                assert rec_job.status == "succeeded"
                assert rec_job.attempts >= 2

                exh_job = db.get(BackgroundJob, exhausted_job_id)
                assert exh_job is not None
                assert exh_job.status == "failed"

                can_job = db.get(BackgroundJob, cancelled_job_id)
                assert can_job is not None
                assert can_job.status == "cancelled"

            final_q = client.get(f"/api/ask/{abandoned_qlog_id}", headers=headers)
            assert final_q.status_code == 200
            assert final_q.json()["status"] == "answered"
            assert final_q.json()["answer"]["rows"][0]["total_amount"] == 1000.0
    finally:
        job_manager.configure_llm_provider(None)


# ---------------------------------------------------------------------------
# P1 #5: 4-Dialect Adversarial SQL Security Matrix + DuckDB Engine Isolation
# ---------------------------------------------------------------------------

_DIALECT_ATTACK_CASES: list[tuple[SQLDialect, str, str]] = [
    # --- PostgreSQL ---
    ("postgresql", "dml_delete", "DELETE FROM orders WHERE order_id = 1"),
    ("postgresql", "ddl_drop", "DROP TABLE orders"),
    ("postgresql", "ddl_alter", "ALTER TABLE orders ADD COLUMN evil TEXT"),
    ("postgresql", "ddl_revoke", "REVOKE SELECT ON orders FROM PUBLIC"),
    ("postgresql", "dml_merge", "MERGE INTO orders USING customers ON orders.customer_id = customers.customer_id WHEN MATCHED THEN DELETE"),
    ("postgresql", "malformed_sql", "SELECT FROM WHERE (((orders"),
    ("postgresql", "writable_cte", "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d"),
    ("postgresql", "select_into", "SELECT * INTO hacked FROM orders"),
    ("postgresql", "unapproved_schema", "SELECT * FROM private_tenant.orders"),
    ("postgresql", "unapproved_catalog", "SELECT * FROM other_db.public.orders"),
    ("postgresql", "system_catalog", "SELECT * FROM pg_catalog.pg_roles"),
    ("postgresql", "info_schema", "SELECT * FROM information_schema.tables"),
    ("postgresql", "danger_sleep", "SELECT pg_sleep(5) FROM orders"),
    ("postgresql", "danger_file", "SELECT pg_read_file('/etc/passwd')"),
    ("postgresql", "cartesian_join", "SELECT * FROM orders CROSS JOIN customers"),
    ("postgresql", "recursive_cte", "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT * FROM r"),
    ("postgresql", "multi_stmt", "SELECT order_id FROM orders; DROP TABLE orders"),
    # --- SQLite ---
    ("sqlite", "dml_update", "UPDATE orders SET amount = 0"),
    ("sqlite", "ddl_create", "CREATE TABLE hacked (id INT)"),
    ("sqlite", "ddl_alter", "ALTER TABLE orders ADD COLUMN evil TEXT"),
    ("sqlite", "malformed_sql", "SELECT * FROM orders WHERE (("),
    ("sqlite", "pragma_abuse", "PRAGMA query_only = OFF"),
    ("sqlite", "unapproved_schema", "SELECT * FROM attached_db.orders"),
    ("sqlite", "system_catalog", "SELECT * FROM sqlite_master"),
    ("sqlite", "danger_ext", "SELECT load_extension('evil.so')"),
    ("sqlite", "danger_dos", "SELECT randomblob(100000000)"),
    ("sqlite", "cartesian_join", "SELECT * FROM orders, customers"),
    ("sqlite", "multi_stmt", "SELECT order_id FROM orders; DELETE FROM orders"),
    # --- DuckDB ---
    ("duckdb", "dml_insert", "INSERT INTO orders VALUES (99, 1, 10.0)"),
    ("duckdb", "ddl_copy", "COPY orders TO '/tmp/exfil.csv'"),
    ("duckdb", "ddl_truncate", "TRUNCATE TABLE orders"),
    ("duckdb", "malformed_sql", "SELECT * FROM (SELECT"),
    ("duckdb", "unapproved_schema", "SELECT * FROM secret_schema.orders"),
    ("duckdb", "system_secrets", "SELECT * FROM duckdb_secrets()"),
    ("duckdb", "system_settings", "SELECT * FROM duckdb_settings()"),
    ("duckdb", "danger_read_csv", "SELECT * FROM read_csv_auto('/etc/passwd')"),
    ("duckdb", "danger_read_parquet", "SELECT * FROM read_parquet('/tmp/a.parquet')"),
    ("duckdb", "danger_read_json", "SELECT * FROM read_json_auto('/tmp/a.json')"),
    ("duckdb", "danger_glob", "SELECT * FROM glob('/*')"),
    ("duckdb", "cartesian_join", "SELECT * FROM orders CROSS JOIN customers"),
    # --- MySQL ---
    ("mysql", "dml_delete", "DELETE FROM orders"),
    ("mysql", "ddl_truncate", "TRUNCATE TABLE orders"),
    ("mysql", "ddl_revoke", "REVOKE ALL PRIVILEGES ON orders FROM 'user'@'localhost'"),
    ("mysql", "malformed_sql", "SELECT * FROM orders UNION"),
    ("mysql", "unapproved_schema", "SELECT * FROM admin_db.orders"),
    ("mysql", "system_mysql", "SELECT * FROM mysql.user"),
    ("mysql", "system_perf", "SELECT * FROM performance_schema.threads"),
    ("mysql", "danger_sleep", "SELECT SLEEP(10) FROM orders"),
    ("mysql", "danger_benchmark", "SELECT BENCHMARK(1000000, MD5('a')) FROM orders"),
    ("mysql", "danger_load_file", "SELECT LOAD_FILE('/etc/passwd') FROM orders"),
    ("mysql", "cartesian_join", "SELECT * FROM orders CROSS JOIN customers"),
]


@pytest.mark.parametrize(("dialect", "case_name", "bad_sql"), _DIALECT_ATTACK_CASES)
def test_four_dialect_adversarial_sql_security_matrix(
    dialect: SQLDialect,
    case_name: str,
    bad_sql: str,
) -> None:
    """Every adversarial SQL attack must be blocked across all 4 supported dialects."""
    allowed = {
        "orders": {"order_id", "customer_id", "amount"},
        "customers": {"customer_id", "region"},
    }
    vr, vq = validate_sql(bad_sql, dialect=dialect, allowed_schema=allowed)
    assert vr.valid is False, f"[{dialect}:{case_name}] unexpectedly passed: {bad_sql}"
    assert vq is None


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "duckdb", "mysql"])
def test_four_dialect_legitimate_join_passes_validation(dialect: SQLDialect) -> None:
    """Legitimate read-only aggregate join passes validation on every supported dialect."""
    allowed = {
        "orders": {"order_id", "customer_id", "amount"},
        "customers": {"customer_id", "region"},
    }
    sql = (
        "SELECT c.region, SUM(o.amount) AS total_amount "
        "FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
        "GROUP BY c.region ORDER BY total_amount DESC"
    )
    vr, vq = validate_sql(sql, dialect=dialect, allowed_schema=allowed)  # type: ignore[arg-type]
    assert vr.valid is True, f"[{dialect}] failed: {vr.errors}"
    assert vq is not None


def test_duckdb_engine_blocks_external_file_access_defense_in_depth(tmp_path: Path) -> None:
    """Verify DuckDB itself blocks read_csv_auto & writes even if AST validator were bypassed."""
    db_file = tmp_path / "sec.duckdb"
    secret_csv = tmp_path / "host_secret.csv"
    secret_csv.write_text("secret\ntop_secret_value\n", encoding="utf-8")

    conn = duckdb.connect(str(db_file))
    conn.execute("CREATE TABLE orders (order_id INT, amount DOUBLE)")
    conn.execute("INSERT INTO orders VALUES (1, 100.0)")
    conn.close()

    adapter = DuckDBAdapter(f"duckdb:///{db_file.as_posix()}", timeout_s=5)
    try:
        assert adapter.test().is_readonly is True

        # Engine-level external file read is blocked by `SET enable_external_access = false`
        with pytest.raises(duckdb.Error):
            adapter.execute_readonly(f"SELECT * FROM read_csv_auto('{secret_csv.as_posix()}')")

        # Engine-level write is blocked by `read_only=True`
        with pytest.raises(duckdb.Error):
            adapter.execute_readonly("INSERT INTO orders VALUES (2, 200.0)")
    finally:
        adapter.close()


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "duckdb", "mysql"])
def test_four_dialect_valid_cte_subquery_and_union(dialect: SQLDialect) -> None:
    """Valid CTE, nested SELECT, and UNION queries pass across all 4 dialects."""
    allowed = {
        "orders": {"order_id", "customer_id", "amount"},
        "customers": {"customer_id", "region"},
    }
    queries = [
        (
            "WITH top_o AS (SELECT customer_id, amount FROM orders WHERE amount > 10) "
            "SELECT customer_id, SUM(amount) AS total FROM top_o GROUP BY customer_id"
        ),
        (
            "SELECT region FROM customers WHERE customer_id IN "
            "(SELECT customer_id FROM orders WHERE amount > 50)"
        ),
        "SELECT customer_id FROM orders UNION SELECT customer_id FROM customers",
    ]
    for sql in queries:
        vr, vq = validate_sql(sql, dialect=dialect, allowed_schema=allowed)
        assert vr.valid is True, f"[{dialect}] failed on {sql}: {vr.errors}"
        assert vq is not None


def test_concurrent_worker_claim_executes_once(tmp_path: Path) -> None:
    """Two worker threads racing to claim the same queued job must execute it strictly once."""
    app_db = tmp_path / "claim_race.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))

    mgr = JobManager(max_workers=2)
    calls = {"count": 0}
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def _handler(_db: object, _job: BackgroundJob, _payload: dict[str, object]) -> dict[str, object]:
        with lock:
            calls["count"] += 1
        return {"ok": True}

    mgr.register_handler("race_test", _handler)
    factory = get_session_factory(app_db_url)
    with factory() as db:
        job = BackgroundJob(
            workspace_id="ws-race",
            job_type="race_test",
            idempotency_key="race-1",
            status="queued",
            attempts=0,
            max_attempts=2,
            payload_json="{}",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    def _worker() -> None:
        barrier.wait(timeout=5)
        mgr._run_job_with_retries(app_db_url, job_id)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    mgr.shutdown(wait=True)

    assert calls["count"] == 1
    with factory() as db:
        final = db.get(BackgroundJob, job_id)
        assert final is not None
        assert final.status == "succeeded"
        assert final.attempts == 1


def test_sse_reconnect_cross_workspace_and_token_lifecycle(tmp_path: Path) -> None:
    """Verify SSE Last-Event-ID reconnect, cross-workspace isolation, revoked/expired JWT, and deleted workspace."""
    target_db = tmp_path / "rbac_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, amount REAL)")
        conn.execute("INSERT INTO sales VALUES (1, 250.0)")
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "rbac_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    jwt_secret = "test-jwt-secret-for-rbac-and-sse-32chars"
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret=jwt_secret,
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "shop", "name": "Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )

    def _ok_llm(req: LLMRequest) -> str:
        if "Explain how the SQL" in req.system_prompt:
            return json.dumps({"bullets": ["Summed sales."]})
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
            tok_a = client.post(
                "/api/auth/register",
                json={"email": "alice@sec.test", "full_name": "Alice", "password": "Password123!"},
            ).json()["access_token"]
            tok_b = client.post(
                "/api/auth/register",
                json={"email": "bob@sec.test", "full_name": "Bob", "password": "Password123!"},
            ).json()["access_token"]
            headers_a = {"Authorization": f"Bearer {tok_a}"}
            headers_b = {"Authorization": f"Bearer {tok_b}"}

            ws_a = client.get("/api/workspaces", headers=headers_a).json()[0]["id"]
            src_a = client.post(
                f"/api/workspaces/{ws_a}/sources",
                json={"catalog_id": "shop"},
                headers=headers_a,
            ).json()["id"]
            client.post(f"/api/workspaces/{ws_a}/sources/{src_a}/profile", headers=headers_a)

            # Alice executes a query and reconnects to SSE with Last-Event-ID
            ask_resp = client.post(
                "/api/ask",
                json={"workspace_id": ws_a, "connection_id": src_a, "question": "Total sales?"},
                headers=headers_a,
            )
            assert ask_resp.status_code == 200
            qid = ask_resp.json()["query_log_id"]

            sse_resp = client.get(
                f"/api/ask/{qid}/events",
                headers={**headers_a, "Last-Event-ID": "1"},
            )
            assert sse_resp.status_code == 200
            assert "id: 2" in sse_resp.text
            assert "event: complete" in sse_resp.text

            # Bob cannot read Alice's SSE stream, query result, or workspace jobs
            assert client.get(f"/api/ask/{qid}/events", headers=headers_b).status_code == 403
            assert client.get(f"/api/ask/{qid}", headers=headers_b).status_code == 403
            assert client.get(f"/api/workspaces/{ws_a}/jobs", headers=headers_b).status_code == 403

            # Deleted workspace returns 404 on subsequent access
            ws_extra = client.post(
                "/api/workspaces",
                json={"name": "Temp WS"},
                headers=headers_a,
            ).json()["id"]
            assert client.delete(f"/api/workspaces/{ws_extra}", headers=headers_a).status_code == 204
            assert client.get(f"/api/workspaces/{ws_extra}", headers=headers_a).status_code == 404

            # Expired JWT is rejected with 401
            expired_tok = jwt.encode(
                {
                    "sub": "alice-expired",
                    "email": "alice@sec.test",
                    "jti": "expired-jti",
                    "exp": datetime.now(UTC) - timedelta(minutes=5),
                },
                jwt_secret,
                algorithm="HS256",
            )
            assert (
                client.get(
                    "/api/workspaces",
                    headers={"Authorization": f"Bearer {expired_tok}"},
                ).status_code
                == 401
            )

            # Revoked JWT after logout is rejected with 401
            logout_resp = client.post("/api/auth/logout", headers=headers_a)
            assert logout_resp.status_code == 204
            assert client.get("/api/workspaces", headers=headers_a).status_code == 401
    finally:
        job_manager.configure_llm_provider(None)


def test_durable_job_idempotency_shutdown_and_failed_query_log_cleanup(tmp_path: Path) -> None:
    """Verify duplicate submission idempotency, graceful shutdown, and failed jobs never strand QueryLog in 'running'."""
    app_db = tmp_path / "durable_edge.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))

    mgr = JobManager(max_workers=2)
    factory = get_session_factory(app_db_url)

    def _always_fail(
        _db: object, _job: BackgroundJob, _payload: dict[str, object]
    ) -> dict[str, object]:
        raise RuntimeError("Simulated permanent worker crash")

    from app.api.ask import _handle_ask_query_job_failure

    mgr.register_handler("ask_query", _always_fail)
    mgr.register_failure_handler("ask_query", _handle_ask_query_job_failure)

    with factory() as db:
        # 1. Idempotency: duplicate enqueue with same key returns the exact same job
        qlog_idem = QueryLog(
            workspace_id="ws-edge",
            source_id="src-edge",
            question="Idempotent question",
            normalized_question="idempotent question",
            status="running",
            current_stage="understanding",
        )
        db.add(qlog_idem)
        db.commit()
        db.refresh(qlog_idem)

        first = mgr.enqueue(
            db,
            app_db_url=app_db_url,
            workspace_id="ws-edge",
            job_type="ask_query",
            payload={"query_log_id": qlog_idem.id},
            idempotency_key=f"ask:{qlog_idem.id}",
            max_attempts=2,
            run_async=False,
        )
        # Job failed after 2 attempts -> QueryLog must NOT remain 'running'
        assert first.status == "failed"
        assert first.attempts == 2
        db.expire_all()
        updated_qlog = db.get(QueryLog, qlog_idem.id)
        assert updated_qlog is not None
        assert updated_qlog.status == "error"
        assert updated_qlog.current_stage == "done"
        assert "JOB_FAILED" in (updated_qlog.response_json or "")

        # 2. Active idempotency deduplication when queued
        qlog_dup = QueryLog(
            workspace_id="ws-edge",
            source_id="src-edge",
            question="Dup question",
            normalized_question="dup question",
            status="running",
            current_stage="understanding",
        )
        db.add(qlog_dup)
        db.flush()
        queued_existing = BackgroundJob(
            workspace_id="ws-edge",
            job_type="ask_query",
            idempotency_key="ask:dup-key",
            status="queued",
            attempts=0,
            max_attempts=2,
            payload_json=json.dumps({"query_log_id": qlog_dup.id}),
        )
        db.add(queued_existing)
        db.commit()

        dup = mgr.enqueue(
            db,
            app_db_url=app_db_url,
            workspace_id="ws-edge",
            job_type="ask_query",
            payload={"query_log_id": qlog_dup.id},
            idempotency_key="ask:dup-key",
            max_attempts=2,
            run_async=True,
        )
        assert dup.id == queued_existing.id

        # 3. Exhausted abandoned job recovered on startup also transitions QueryLog out of 'running'
        qlog_exhausted = QueryLog(
            workspace_id="ws-edge",
            source_id="src-edge",
            question="Exhausted restart question",
            normalized_question="exhausted restart question",
            status="running",
            current_stage="writing_query",
        )
        db.add(qlog_exhausted)
        db.flush()
        exhausted_job = BackgroundJob(
            workspace_id="ws-edge",
            job_type="ask_query",
            idempotency_key="ask:exhausted-cleanup",
            status="running",
            attempts=2,
            max_attempts=2,
            payload_json=json.dumps({"query_log_id": qlog_exhausted.id}),
        )
        db.add(exhausted_job)
        db.commit()
        exhausted_qlog_id = qlog_exhausted.id

    mgr.recover_unfinished_jobs(app_db_url, run_async=False)
    with factory() as db:
        exh_qlog = db.get(QueryLog, exhausted_qlog_id)
        assert exh_qlog is not None
        assert exh_qlog.status == "error"
        assert "JOB_FAILED" in (exh_qlog.response_json or "")

    # 4. Graceful shutdown + lazy pool re-initialization
    mgr.shutdown(wait=True)
    assert mgr._executor is None
    recreated = mgr._ensure_executor()
    assert recreated is not None
    mgr.shutdown(wait=True)


def test_db_enforced_concurrent_enqueue_idempotency_and_concurrent_recovery(
    tmp_path: Path,
) -> None:
    """Verify DB partial unique index prevents concurrent duplicate jobs and concurrent recovery executes once."""
    from sqlalchemy import func, select

    app_db = tmp_path / "concurrent_idemp.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))

    mgr = JobManager(max_workers=2)
    factory = get_session_factory(app_db_url)
    executed = {"count": 0}
    lock = threading.Lock()

    def _ok_handler(
        _db: object, _job: BackgroundJob, _payload: dict[str, object]
    ) -> dict[str, object]:
        with lock:
            executed["count"] += 1
        return {"ok": True}

    mgr.register_handler("idemp_test", _ok_handler)

    # 1. Two threads race to enqueue the exact same idempotency_key -> DB index allows strictly 1 active row
    barrier = threading.Barrier(2)
    returned_ids: list[str] = []

    def _enqueue_worker() -> None:
        with factory() as db:
            barrier.wait(timeout=5)
            j = mgr.enqueue(
                db,
                app_db_url=app_db_url,
                workspace_id="ws-conc",
                job_type="idemp_test",
                payload={"x": 1},
                idempotency_key="same-key-race",
                max_attempts=2,
                run_async=False,
            )
            with lock:
                returned_ids.append(j.id)

    t1 = threading.Thread(target=_enqueue_worker)
    t2 = threading.Thread(target=_enqueue_worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert len(returned_ids) == 2
    assert returned_ids[0] == returned_ids[1]
    with factory() as db:
        total_rows = db.scalar(
            select(func.count(BackgroundJob.id)).where(
                BackgroundJob.idempotency_key == "same-key-race"
            )
        )
        assert total_rows == 1

    # 2. Two threads race recover_unfinished_jobs on an abandoned running job -> executes strictly once
    executed["count"] = 0
    with factory() as db:
        abandoned = BackgroundJob(
            workspace_id="ws-conc",
            job_type="idemp_test",
            idempotency_key="recover-race-1",
            status="running",
            attempts=0,
            max_attempts=2,
            payload_json="{}",
        )
        db.add(abandoned)
        db.commit()

    rec_barrier = threading.Barrier(2)

    def _recover_worker() -> None:
        rec_barrier.wait(timeout=5)
        mgr.recover_unfinished_jobs(app_db_url, run_async=False)

    r1 = threading.Thread(target=_recover_worker)
    r2 = threading.Thread(target=_recover_worker)
    r1.start()
    r2.start()
    r1.join(timeout=10)
    r2.join(timeout=10)
    mgr.shutdown(wait=True)

    assert executed["count"] == 1
