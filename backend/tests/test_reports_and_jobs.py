"""Unit, integration, security, and migration tests for Milestone 6: Jobs & Scheduled Reports."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import limiter
from app.api.reports import run_due_scheduled_reports
from app.config import Settings, get_settings
from app.core.delivery import compute_next_run_at, evaluate_alert_condition
from app.core.jobs import JobManager
from app.db.base import Base
from app.db.models import AuditLog, BackgroundJob, ScheduledReport, User, Workspace
from app.db.session import get_engine, get_session_factory
from app.main import create_app


def _setup_reports_app(tmp_path: Path) -> tuple[TestClient, Settings, Path, str]:
    """Create isolated app with SQLite target DB and local report outbox directory."""
    target_db = tmp_path / "reports_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, order_date TEXT, total_amount REAL)"
        )
        conn.execute(
            "INSERT INTO orders VALUES "
            "(1, '2026-01-10', 420.0),"
            "(2, '2026-02-15', 880.0)"
        )
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "reports_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    outbox_dir = tmp_path / "outbox"
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-reports-suite-32chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "demo_shop", "name": "Demo Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
        report_outbox_dir=str(outbox_dir),
    )
    return TestClient(create_app(settings)), settings, outbox_dir, target_dsn


def test_timezone_schedule_and_alert_evaluation_helpers() -> None:
    """Verify daily/weekly/monthly next_run_at across timezones and threshold alerts."""
    ref = datetime(2026, 4, 15, 10, 0, tzinfo=UTC)  # Wednesday 10:00 UTC

    # Daily at 09:00 UTC when ref is 10:00 UTC -> next day 09:00 UTC
    nxt_daily = compute_next_run_at(
        frequency="daily", tz_name="UTC", hour_local=9, minute_local=0, now_utc=ref
    )
    assert nxt_daily == datetime(2026, 4, 16, 9, 0, tzinfo=UTC)

    # Asia/Kolkata (+05:30) 18:30 local == 13:00 UTC (same day since ref is 10:00 UTC)
    nxt_ist = compute_next_run_at(
        frequency="daily",
        tz_name="Asia/Kolkata",
        hour_local=18,
        minute_local=30,
        now_utc=ref,
    )
    assert nxt_ist == datetime(2026, 4, 15, 13, 0, tzinfo=UTC)

    # Monthly on day 1 when ref is April 15 -> May 1
    nxt_monthly = compute_next_run_at(
        frequency="monthly",
        tz_name="UTC",
        hour_local=8,
        minute_local=15,
        day_of_month=1,
        now_utc=ref,
    )
    assert nxt_monthly == datetime(2026, 5, 1, 8, 15, tzinfo=UTC)

    triggered, msg = evaluate_alert_condition({"operator": "gt", "threshold": 1000}, [1300.0])
    assert triggered is True
    assert "ALERT" in msg

    not_trig, _ = evaluate_alert_condition({"operator": "lt", "threshold": 500}, [1300.0])
    assert not_trig is False


def test_job_manager_idempotency_retry_and_cancel(tmp_path: Path) -> None:
    """Verify durable JobManager deduplicates idempotency keys, retries transient errors, and cancels."""
    job_db = tmp_path / "job_mgr.db"
    db_url = f"sqlite+pysqlite:///{job_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(db_url))
    factory = get_session_factory(db_url)

    mgr = JobManager(max_workers=2)
    call_counter = {"flaky": 0}

    def _flaky_handler(_db: Session, _job: BackgroundJob, payload: dict[str, Any]) -> dict[str, Any]:
        call_counter["flaky"] += 1
        if call_counter["flaky"] == 1:
            raise RuntimeError("Transient SMTP timeout")
        return {"ok": True, "echo": payload.get("tag")}

    mgr.register_handler("flaky_test", _flaky_handler)

    with factory() as db:
        owner = User(email="jobs@test.local", full_name="Jobs Owner", password_hash="x")
        db.add(owner)
        db.flush()
        ws = Workspace(name="Jobs WS", owner_id=owner.id)
        db.add(ws)
        db.commit()
        db.refresh(ws)

        # Transient failure on attempt 1 succeeds on attempt 2
        job1 = mgr.enqueue(
            db,
            app_db_url=db_url,
            workspace_id=ws.id,
            job_type="flaky_test",
            payload={"tag": "alpha"},
            idempotency_key="idem-alpha-1",
            max_attempts=3,
            run_async=False,
        )
        assert job1.status == "succeeded"
        assert job1.attempts == 2

        # Duplicate idempotency key returns existing succeeded job without re-running handler
        dup = mgr.enqueue(
            db,
            app_db_url=db_url,
            workspace_id=ws.id,
            job_type="flaky_test",
            payload={"tag": "alpha"},
            idempotency_key="idem-alpha-1",
            max_attempts=3,
            run_async=False,
        )
        assert dup.id == job1.id
        assert call_counter["flaky"] == 2

        # Pre-queued job cancellation
        queued_job = BackgroundJob(
            workspace_id=ws.id,
            job_type="flaky_test",
            status="queued",
        )
        db.add(queued_job)
        db.commit()
        db.refresh(queued_job)

        cancelled = mgr.request_cancel(db, workspace_id=ws.id, job_id=queued_job.id)
        assert cancelled is not None
        assert cancelled.status == "cancelled"
        assert cancelled.cancel_requested is True

        metrics = mgr.get_worker_metrics(db)
        assert metrics["succeeded"] == 1
        assert metrics["cancelled"] == 1


def test_scheduled_reports_delivery_alerts_retry_rbac_and_no_secret_leak(
    tmp_path: Path,
) -> None:
    """Verify report CRUD, immediate run, alert banner, secret safety, failed retry, and RBAC."""
    client, settings, outbox_dir, target_dsn = _setup_reports_app(tmp_path)
    with client:
        tok_owner = client.post(
            "/api/auth/register",
            json={"email": "owner@rep.test", "full_name": "Owner", "password": "Password123!"},
        ).json()["access_token"]
        tok_viewer = client.post(
            "/api/auth/register",
            json={"email": "viewer@rep.test", "full_name": "Viewer", "password": "Password123!"},
        ).json()["access_token"]
        h_owner = {"Authorization": f"Bearer {tok_owner}"}
        h_viewer = {"Authorization": f"Bearer {tok_viewer}"}

        ws_id = client.get("/api/workspaces", headers=h_owner).json()[0]["id"]
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "viewer@rep.test", "role": "VIEWER"},
            headers=h_owner,
        )

        src_id = client.post(
            f"/api/workspaces/{ws_id}/sources",
            json={"catalog_id": "demo_shop"},
            headers=h_owner,
        ).json()["id"]
        client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=h_owner)

        sq = client.post(
            f"/api/workspaces/{ws_id}/saved-queries",
            json={
                "source_id": src_id,
                "name": "Total Order Revenue",
                "sql": "SELECT SUM(total_amount) AS revenue FROM orders",
                "default_chart_type": "kpi",
            },
            headers=h_owner,
        )
        assert sq.status_code == 201, sq.text
        sq_id = sq.json()["id"]

        # VIEWER cannot create a scheduled report
        forbidden_create = client.post(
            f"/api/workspaces/{ws_id}/reports",
            json={
                "name": "Viewer Unauthorized Report",
                "target_type": "saved_query",
                "saved_query_id": sq_id,
                "frequency": "daily",
                "timezone": "UTC",
                "recipients": ["team@rep.test"],
            },
            headers=h_viewer,
        )
        assert forbidden_create.status_code == 403

        # OWNER creates scheduled report with alert threshold (> 1000; actual sum is 1300)
        rep_resp = client.post(
            f"/api/workspaces/{ws_id}/reports",
            json={
                "name": "Daily Revenue Alert",
                "target_type": "saved_query",
                "saved_query_id": sq_id,
                "frequency": "daily",
                "timezone": "Asia/Kolkata",
                "hour_local": 9,
                "minute_local": 30,
                "recipients": ["finance@rep.test", "ops@rep.test"],
                "alert_condition": {"operator": "gt", "threshold": 1000},
                "enabled": True,
            },
            headers=h_owner,
        )
        assert rep_resp.status_code == 201, rep_resp.text
        rep_id = rep_resp.json()["id"]
        assert rep_resp.json()["next_run_at"] is not None

        # VIEWER can list reports, but cannot trigger run
        assert len(client.get(f"/api/workspaces/{ws_id}/reports", headers=h_viewer).json()) == 1
        assert (
            client.post(f"/api/workspaces/{ws_id}/reports/{rep_id}/run", headers=h_viewer).status_code
            == 403
        )

        # OWNER runs report immediately
        run_resp = client.post(
            f"/api/workspaces/{ws_id}/reports/{rep_id}/run",
            headers=h_owner,
        )
        assert run_resp.status_code == 200, run_resp.text
        exec_data = run_resp.json()
        assert exec_data["status"] == "succeeded"
        assert exec_data["alert_triggered"] is True

        # Verify outbox delivery artifact exists & NEVER exposes DB DSN or encryption key
        outbox_files = list(outbox_dir.glob("report_*.json"))
        assert len(outbox_files) == 1
        delivered_payload = json.loads(outbox_files[0].read_text(encoding="utf-8"))
        assert "[TrustSQL ALERT]" in delivered_payload["subject"]
        assert "1300" in delivered_payload["body"]
        assert target_dsn not in json.dumps(delivered_payload)
        assert settings.encryption_key not in json.dumps(delivered_payload)

        # Simulate a failed execution (by temporarily pointing report to deleted/missing saved_query_id),
        # verify failed execution is recorded, then restore saved_query_id and test /retry!
        factory = get_session_factory(settings.app_db_url)
        with factory() as db:
            rep_row = db.get(ScheduledReport, rep_id)
            assert rep_row is not None
            rep_row.saved_query_id = None
            db.add(rep_row)
            db.commit()

        failed_run = client.post(
            f"/api/workspaces/{ws_id}/reports/{rep_id}/run?max_attempts=1",
            headers=h_owner,
        )
        assert failed_run.status_code == 200
        failed_exec_id = failed_run.json()["id"]
        assert failed_run.json()["status"] == "failed"

        # Restore target saved_query_id and retry failed execution
        with factory() as db:
            rep_row = db.get(ScheduledReport, rep_id)
            assert rep_row is not None
            rep_row.saved_query_id = sq_id
            # Also set next_run_at in the past to test due scheduler tick
            rep_row.next_run_at = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
            db.add(rep_row)
            db.commit()

        retried = client.post(
            f"/api/workspaces/{ws_id}/reports/{rep_id}/executions/{failed_exec_id}/retry",
            headers=h_owner,
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "succeeded"
        assert retried.json()["trigger"] == "retry"

        # Test due scheduler tick
        with factory() as db:
            due_jobs = run_due_scheduled_reports(db, settings, run_async=False)
            assert len(due_jobs) == 1
            audits = db.scalars(
                select(AuditLog).where(
                    AuditLog.workspace_id == ws_id,
                    AuditLog.action == "report_executed",
                )
            ).all()
            assert len(audits) >= 3

        # Disable schedule -> next_run_at becomes None
        paused = client.patch(
            f"/api/workspaces/{ws_id}/reports/{rep_id}",
            json={"enabled": False},
            headers=h_owner,
        )
        assert paused.status_code == 200
        assert paused.json()["enabled"] is False
        assert paused.json()["next_run_at"] is None


def test_alembic_0013_migration_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Alembic 0013 upgrades and downgrades cleanly."""
    mig_db = tmp_path / "mig_0013.db"
    db_url = f"sqlite+pysqlite:///{mig_db.as_posix()}"
    monkeypatch.setenv("APP_DB_URL", db_url)
    get_settings.cache_clear()

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    try:
        command.upgrade(alembic_cfg, "0013_jobs_and_scheduled_reports")
        command.downgrade(alembic_cfg, "0012_saved_queries_and_dashboards")
        command.upgrade(alembic_cfg, "head")
    finally:
        get_settings.cache_clear()
