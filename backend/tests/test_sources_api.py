"""Tests for workspace-scoped data source registration, secret protection, and testing."""

import json
import sqlite3
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api.deps import limiter
from app.config import Settings
from app.db.base import Base
from app.db.session import get_engine
from app.main import create_app


def _setup_app(tmp_path: Path) -> tuple[TestClient, str]:
    """Create isolated app + target SQLite DB and return (TestClient, target_dsn)."""
    target_db = tmp_path / "target_demo.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL)")
        conn.execute("INSERT INTO orders VALUES (1, 100.0)")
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
        jwt_secret="test-jwt-secret-for-sources-suite-32",
        encryption_key=Fernet.generate_key().decode("utf-8"),
        server_sources_json=catalog,
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings)), target_dsn


def test_sources_catalog_register_test_and_isolation(tmp_path: Path) -> None:
    """Sources register from server config, hide secrets, test schema hash, and isolate tenants."""
    client, _ = _setup_app(tmp_path)
    with client:
        reg_a = client.post(
            "/api/auth/register",
            json={"email": "owner@example.com", "full_name": "Owner", "password": "Password123!"},
        )
        headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
        ws_a = client.get("/api/workspaces", headers=headers_a).json()[0]["id"]

        reg_b = client.post(
            "/api/auth/register",
            json={"email": "other@example.com", "full_name": "Other", "password": "Password123!"},
        )
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

        # Catalog lists server sources without DSNs
        cat_resp = client.get("/api/sources/catalog", headers=headers_a)
        assert cat_resp.status_code == 200
        assert cat_resp.json() == [{"id": "demo_shop", "name": "Demo Shop", "dialect": "sqlite"}]

        # Reject unknown catalog_id
        bad_reg = client.post(
            f"/api/workspaces/{ws_a}/sources",
            json={"catalog_id": "attacker_host"},
            headers=headers_a,
        )
        assert bad_reg.status_code == 400
        assert bad_reg.json()["code"] == "UNKNOWN_SOURCE_CATALOG_ID"

        # Register valid source
        created = client.post(
            f"/api/workspaces/{ws_a}/sources",
            json={"catalog_id": "demo_shop"},
            headers=headers_a,
        )
        assert created.status_code == 201
        body = created.json()
        assert "encrypted_dsn" not in body
        assert "dsn" not in body
        assert len(body["schema_hash"]) == 64
        src_id = body["id"]

        # Test connection & unchanged schema hash
        tested = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/test",
            headers=headers_a,
        )
        assert tested.status_code == 200
        assert tested.json()["is_readonly"] is True
        assert tested.json()["schema_changed"] is False

        # User B cannot read or delete User A's sources
        assert (
            client.get(f"/api/workspaces/{ws_a}/sources", headers=headers_b).status_code == 403
        )
        assert (
            client.delete(
                f"/api/workspaces/{ws_a}/sources/{src_id}", headers=headers_b
            ).status_code
            == 403
        )

        # User A can delete
        assert (
            client.delete(
                f"/api/workspaces/{ws_a}/sources/{src_id}", headers=headers_a
            ).status_code
            == 204
        )
