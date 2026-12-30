"""Comprehensive tests for Milestone 4: WorkspaceMember RBAC, auth logout revocation, audit logging, and Alembic 0011."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.ask import get_llm_provider_override
from app.api.deps import limiter
from app.config import Settings
from app.core.audit import sanitize_audit_detail
from app.db.base import Base
from app.db.session import get_engine, get_session_factory
from app.llm import FakeLLMProvider
from app.main import create_app


def _setup_rbac_app(tmp_path: Path) -> tuple[TestClient, Settings]:
    """Create isolated app with SQLite demo source and FakeLLM for multi-role RBAC testing."""
    target_db = tmp_path / "rbac_target.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, amount REAL)")
        conn.execute("INSERT INTO orders VALUES (1, 125.0), (2, 275.0)")
        conn.commit()
    target_dsn = f"sqlite+pysqlite:///{target_db.as_posix()}"

    app_db = tmp_path / "rbac_app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-rbac-suite-at-least-32",
        encryption_key=Fernet.generate_key().decode("ascii"),
        server_sources_json=json.dumps(
            [{"id": "demo_shop", "name": "Demo Shop", "dialect": "sqlite", "dsn": target_dsn}]
        ),
        upload_staging_dir=str(tmp_path / "uploads"),
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    app = create_app(settings)
    fake = FakeLLMProvider(
        responses=[
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": "SELECT SUM(amount) AS total_amt FROM orders",
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps({"bullets": ["Summed amount across orders."]}),
        ]
    )
    app.dependency_overrides[get_llm_provider_override] = lambda: fake
    return TestClient(app), settings


def test_rbac_roles_owner_admin_analyst_viewer_and_audit_trail(tmp_path: Path) -> None:
    """Enforce OWNER, ADMIN, ANALYST, VIEWER permissions consistently and record secret-free audit logs."""
    # Verify audit secret sanitizer never leaks credentials
    scrubbed = sanitize_audit_detail(
        {
            "action": "connect",
            "encrypted_dsn": "gAAAAAB...",
            "password": "PlainPassword!",
            "nested": {"api_key": "sk-secret", "safe_field": "ok"},
        }
    )
    assert scrubbed["encrypted_dsn"] == "[REDACTED]"
    assert scrubbed["password"] == "[REDACTED]"
    assert scrubbed["nested"]["api_key"] == "[REDACTED]"
    assert scrubbed["nested"]["safe_field"] == "ok"

    client, _ = _setup_rbac_app(tmp_path)

    def _reg(email: str, name: str) -> tuple[str, dict[str, str]]:
        res = client.post(
            "/api/auth/register",
            json={"email": email, "full_name": name, "password": "Password123!"},
        )
        assert res.status_code == 201
        tok = res.json()["access_token"]
        return res.json()["user"]["id"], {"Authorization": f"Bearer {tok}"}

    owner_id, h_owner = _reg("owner@rbac.test", "Owner")
    admin_id, h_admin = _reg("admin@rbac.test", "Admin")
    analyst_id, h_analyst = _reg("analyst@rbac.test", "Analyst")
    viewer_id, h_viewer = _reg("viewer@rbac.test", "Viewer")
    _, h_outsider = _reg("outsider@rbac.test", "Outsider")
    del owner_id

    ws = client.post("/api/workspaces", json={"name": "Enterprise BI"}, headers=h_owner)
    assert ws.status_code == 201
    ws_id = ws.json()["id"]
    assert ws.json()["role"] == "OWNER"

    # Owner invites Admin; Admin invites Analyst and Viewer
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "admin@rbac.test", "role": "ADMIN"},
            headers=h_owner,
        ).status_code
        == 201
    )
    # Admin CANNOT assign OWNER role
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "analyst@rbac.test", "role": "OWNER"},
            headers=h_admin,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "analyst@rbac.test", "role": "ANALYST"},
            headers=h_admin,
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "viewer@rbac.test", "role": "VIEWER"},
            headers=h_admin,
        ).status_code
        == 201
    )

    # Duplicate active member rejected (409)
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/members",
            json={"email": "viewer@rbac.test", "role": "VIEWER"},
            headers=h_admin,
        ).status_code
        == 409
    )

    # Outsider cannot read workspace or members
    assert client.get(f"/api/workspaces/{ws_id}", headers=h_outsider).status_code == 403
    assert client.get(f"/api/workspaces/{ws_id}/members", headers=h_outsider).status_code == 403

    # Viewer sees shared workspace in GET /api/workspaces with role=VIEWER
    viewer_ws_list = client.get("/api/workspaces", headers=h_viewer).json()
    shared_entry = next(w for w in viewer_ws_list if w["id"] == ws_id)
    assert shared_entry["role"] == "VIEWER"

    # Admin registers data source and uploads a CSV dataset
    src_res = client.post(
        f"/api/workspaces/{ws_id}/sources",
        json={"catalog_id": "demo_shop"},
        headers=h_admin,
    )
    assert src_res.status_code == 201
    src_id = src_res.json()["id"]

    up_admin = client.post(
        f"/api/workspaces/{ws_id}/datasets/upload",
        files={"file": ("kpi.csv", b"id,val\n1,10\n2,20\n", "text/csv")},
        headers=h_admin,
    )
    assert up_admin.status_code == 201

    # Analyst & Viewer CANNOT upload datasets or register sources
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("no.csv", b"id,val\n1,10\n", "text/csv")},
            headers=h_analyst,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/workspaces/{ws_id}/sources",
            json={"catalog_id": "demo_shop"},
            headers=h_viewer,
        ).status_code
        == 403
    )

    # Analyst CAN execute /api/ask and create pins; Viewer CANNOT execute /api/ask or create pins
    ask_viewer = client.post(
        "/api/ask",
        json={"workspace_id": ws_id, "connection_id": src_id, "question": "Total amount in 2026?"},
        headers=h_viewer,
    )
    assert ask_viewer.status_code == 403

    ask_analyst = client.post(
        "/api/ask",
        json={"workspace_id": ws_id, "connection_id": src_id, "question": "Total amount in 2026?"},
        headers=h_analyst,
    )
    assert ask_analyst.status_code == 200
    assert ask_analyst.json()["status"] == "answered"
    qid = ask_analyst.json()["query_log_id"]

    # Viewer CAN read query state, history, sources, datasets, and overview
    assert client.get(f"/api/ask/{qid}", headers=h_viewer).status_code == 200
    assert client.get(f"/api/history?workspace_id={ws_id}", headers=h_viewer).status_code == 200
    assert client.get(f"/api/workspaces/{ws_id}/sources", headers=h_viewer).status_code == 200
    assert client.get(f"/api/workspaces/{ws_id}/datasets", headers=h_viewer).status_code == 200
    assert client.get(f"/api/workspaces/{ws_id}/overview", headers=h_viewer).status_code == 200

    # Admin CANNOT delete the workspace (OWNER only) or remove the primary owner
    assert client.delete(f"/api/workspaces/{ws_id}", headers=h_admin).status_code == 403

    # Revoking Viewer immediately blocks Viewer's read access
    rev = client.patch(
        f"/api/workspaces/{ws_id}/members/{viewer_id}",
        json={"status": "revoked"},
        headers=h_admin,
    )
    assert rev.status_code == 200
    assert client.get(f"/api/workspaces/{ws_id}/overview", headers=h_viewer).status_code == 403

    # Audit log is accessible to Admin/Owner (not Analyst) and contains tracked actions without secrets
    assert client.get(f"/api/workspaces/{ws_id}/audit-logs", headers=h_analyst).status_code == 403
    logs_res = client.get(f"/api/workspaces/{ws_id}/audit-logs", headers=h_owner)
    assert logs_res.status_code == 200
    actions = {item["action"] for item in logs_res.json()}
    assert {
        "workspace_created",
        "member_added",
        "source_registered",
        "dataset_uploaded",
        "query_executed",
        "member_permission_changed",
    }.issubset(actions)
    raw_logs_dump = json.dumps(logs_res.json())
    assert "Password123!" not in raw_logs_dump

    # Cleanup: remove Analyst & Admin, then Owner deletes workspace
    assert (
        client.delete(f"/api/workspaces/{ws_id}/members/{analyst_id}", headers=h_admin).status_code
        == 204
    )
    assert (
        client.delete(f"/api/workspaces/{ws_id}/members/{admin_id}", headers=h_owner).status_code
        == 204
    )
    assert client.delete(f"/api/workspaces/{ws_id}", headers=h_owner).status_code == 204


def test_logout_revokes_jwt_immediately(tmp_path: Path) -> None:
    """POST /api/auth/logout revokes the active JWT and blocks subsequent calls."""
    client, _ = _setup_rbac_app(tmp_path)
    reg = client.post(
        "/api/auth/register",
        json={"email": "logout@rbac.test", "full_name": "Logout", "password": "Password123!"},
    )
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=headers).status_code == 200

    out = client.post("/api/auth/logout", headers=headers)
    assert out.status_code == 204

    after = client.get("/api/auth/me", headers=headers)
    assert after.status_code == 401
    assert after.json()["code"] == "TOKEN_REVOKED"


def test_alembic_0011_migration_upgrade_backfill_and_downgrade(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Test Alembic migration 0011 upgrades from 0010, backfills OWNER members, and downgrades cleanly."""
    import pytest

    mp = monkeypatch  # type: ignore[assignment]
    assert isinstance(mp, pytest.MonkeyPatch)

    mig_db = tmp_path / "mig_0011.db"
    db_url = f"sqlite+pysqlite:///{mig_db.as_posix()}"
    mp.setenv("APP_DB_URL", db_url)
    from app.config import get_settings

    get_settings.cache_clear()

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "app" / "db" / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    try:
        command.upgrade(alembic_cfg, "0010_dataset_analytics")
        # Insert an existing user + workspace before running 0011
        SessionLocal = get_session_factory(db_url)
        with SessionLocal() as db:
            db.execute(
                text(
                    "INSERT INTO users (id, email, full_name, password_hash, is_active, created_at) "
                    "VALUES ('u_pre', 'pre@test.com', 'Pre', 'hash', 1, '2026-01-01T00:00:00Z')"
                )
            )
            db.execute(
                text(
                    "INSERT INTO workspaces (id, name, owner_id, created_at, updated_at) "
                    "VALUES ('ws_pre', 'Legacy WS', 'u_pre', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
                )
            )
            db.commit()

        command.upgrade(alembic_cfg, "0011_workspace_rbac_and_audit")
        with SessionLocal() as db:
            backfilled = db.execute(
                text(
                    "SELECT role, status FROM workspace_members WHERE workspace_id = 'ws_pre' AND user_id = 'u_pre'"
                )
            ).fetchone()
            assert backfilled == ("OWNER", "active")

        command.downgrade(alembic_cfg, "0010_dataset_analytics")
        command.upgrade(alembic_cfg, "head")
    finally:
        get_settings.cache_clear()
