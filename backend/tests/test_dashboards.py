"""Integration, security, and migration tests for Milestone 5: Saved Queries and BI Dashboards."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.deps import limiter
from app.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_engine
from app.main import create_app


def _setup_dash_app(tmp_path: Path) -> TestClient:
    """Create isolated app with a multi-date SQLite target source."""
    target_db = tmp_path / "dash_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            "CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, sale_date TEXT, region TEXT, revenue REAL)"
        )
        conn.execute(
            "INSERT INTO sales VALUES "
            "(1, '2026-01-10', 'North', 100.0),"
            "(2, '2026-02-15', 'South', 250.0),"
            "(3, '2026-03-20', 'North', 400.0)"
        )
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "dash_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-dashboards-suite-32",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "demo_shop", "name": "Demo Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings))


def test_saved_queries_dashboards_widgets_date_filters_and_rbac(tmp_path: Path) -> None:
    """Verify SavedQuery + Dashboard + Widget CRUD, reorder, live date filtering, and RBAC."""
    with _setup_dash_app(tmp_path) as client:
        tok_owner = client.post(
            "/api/auth/register",
            json={"email": "owner@dash.test", "full_name": "Owner", "password": "Password123!"},
        ).json()["access_token"]
        tok_viewer = client.post(
            "/api/auth/register",
            json={"email": "viewer@dash.test", "full_name": "Viewer", "password": "Password123!"},
        ).json()["access_token"]
        h_owner = {"Authorization": f"Bearer {tok_owner}"}
        h_viewer = {"Authorization": f"Bearer {tok_viewer}"}

        ws_id = client.get("/api/workspaces", headers=h_owner).json()[0]["id"]
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "viewer@dash.test", "role": "VIEWER"},
            headers=h_owner,
        )

        src_id = client.post(
            f"/api/workspaces/{ws_id}/sources",
            json={"catalog_id": "demo_shop"},
            headers=h_owner,
        ).json()["id"]
        client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", headers=h_owner)

        # Unsafe or cross-schema SQL cannot be saved
        bad_sq = client.post(
            f"/api/workspaces/{ws_id}/saved-queries",
            json={
                "source_id": src_id,
                "name": "Evil",
                "sql": "SELECT * FROM other_schema.sales",
            },
            headers=h_owner,
        )
        assert bad_sq.status_code == 400

        # Create reusable SavedQuery with date_column
        sq = client.post(
            f"/api/workspaces/{ws_id}/saved-queries",
            json={
                "source_id": src_id,
                "name": "Total Revenue",
                "question": "What is total revenue?",
                "sql": "SELECT SUM(revenue) AS total_rev FROM sales",
                "default_chart_type": "kpi",
                "date_column": "sale_date",
            },
            headers=h_owner,
        )
        assert sq.status_code == 201, sq.text
        sq_id = sq.json()["id"]

        # Create Dashboard
        dash = client.post(
            f"/api/workspaces/{ws_id}/dashboards",
            json={"name": "Q1 Sales Board", "description": "Live sales metrics", "is_shared": True},
            headers=h_owner,
        )
        assert dash.status_code == 201
        dash_id = dash.json()["id"]

        # Add KPI widget referencing SavedQuery + Pie widget from validated SQL
        w1 = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets",
            json={"title": "Revenue KPI", "widget_type": "kpi", "saved_query_id": sq_id, "width_cols": 4},
            headers=h_owner,
        )
        assert w1.status_code == 201
        assert w1.json()["result"]["rows"][0]["total_rev"] == 750.0
        w1_id = w1.json()["id"]

        w2 = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets",
            json={
                "title": "Revenue by Region",
                "widget_type": "pie",
                "source_id": src_id,
                "sql": "SELECT region, SUM(revenue) AS rev FROM sales GROUP BY region",
                "chart_config": {"date_column": "sale_date"},
                "width_cols": 8,
            },
            headers=h_owner,
        )
        assert w2.status_code == 201
        w2_id = w2.json()["id"]

        # Reorder widgets (w2 before w1)
        reordered = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets/reorder",
            json={"widget_ids": [w2_id, w1_id]},
            headers=h_owner,
        )
        assert reordered.status_code == 200
        assert [w["id"] for w in reordered.json()["widgets"]] == [w2_id, w1_id]

        # Edit widget type from pie -> area
        edited = client.patch(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets/{w2_id}",
            json={"widget_type": "area"},
            headers=h_owner,
        )
        assert edited.status_code == 200
        assert edited.json()["widget_type"] == "area"

        # Viewer CAN view and execute shared dashboard with date filters, but CANNOT modify it
        assert (
            client.patch(
                f"/api/workspaces/{ws_id}/dashboards/{dash_id}",
                json={"name": "Unauthorized Rename"},
                headers=h_viewer,
            ).status_code
            == 403
        )

        filtered = client.post(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}/execute",
            json={"date_from": "2026-02-01", "date_to": "2026-03-31"},
            headers=h_viewer,
        )
        assert filtered.status_code == 200
        kpi_widget = next(w for w in filtered.json()["widgets"] if w["id"] == w1_id)
        # Feb (250) + Mar (400) = 650.0 (Jan 100 excluded by AST date filter!)
        assert kpi_widget["result"]["rows"][0]["total_rev"] == 650.0

        # Private dashboard is hidden from Viewer
        client.patch(
            f"/api/workspaces/{ws_id}/dashboards/{dash_id}",
            json={"is_shared": False},
            headers=h_owner,
        )
        assert client.get(f"/api/workspaces/{ws_id}/dashboards/{dash_id}", headers=h_viewer).status_code == 403

        # Remove widget and delete dashboard
        assert (
            client.delete(
                f"/api/workspaces/{ws_id}/dashboards/{dash_id}/widgets/{w2_id}",
                headers=h_owner,
            ).status_code
            == 204
        )
        assert (
            client.delete(f"/api/workspaces/{ws_id}/dashboards/{dash_id}", headers=h_owner).status_code
            == 204
        )


def test_alembic_0012_migration_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Alembic 0012 upgrades and downgrades cleanly."""
    mig_db = tmp_path / "mig_0012.db"
    db_url = f"sqlite+pysqlite:///{mig_db.as_posix()}"
    monkeypatch.setenv("APP_DB_URL", db_url)
    get_settings.cache_clear()

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    try:
        command.upgrade(alembic_cfg, "0012_saved_queries_and_dashboards")
        command.downgrade(alembic_cfg, "0011_workspace_rbac_and_audit")
        command.upgrade(alembic_cfg, "head")
    finally:
        get_settings.cache_clear()
