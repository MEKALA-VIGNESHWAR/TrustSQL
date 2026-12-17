"""Tests for /schema, /profile, and /schema/privacy endpoints."""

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


def _setup_app(tmp_path: Path) -> tuple[TestClient, Path]:
    """Create isolated app + target SQLite DB and return (TestClient, target_db_path)."""
    target_db = tmp_path / "target_profile.db"
    with sqlite3.connect(target_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
        conn.execute("INSERT INTO items VALUES (1, 'Alpha'), (2, 'Beta')")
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
        jwt_secret="test-jwt-secret-for-schema-suite-32",
        encryption_key=Fernet.generate_key().decode("utf-8"),
        server_sources_json=catalog,
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings)), target_db


def test_profile_get_privacy_and_change_detection(tmp_path: Path) -> None:
    """Profile persists schema_metadata, privacy switch strips samples, DDL change is flagged."""
    client, target_db = _setup_app(tmp_path)
    with client:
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

        src = client.post(
            f"/api/workspaces/{ws_a}/sources",
            json={"catalog_id": "demo_shop"},
            headers=headers_a,
        ).json()
        src_id = src["id"]

        # Before profiling -> 404
        assert (
            client.get(
                f"/api/workspaces/{ws_a}/sources/{src_id}/schema", headers=headers_a
            ).status_code
            == 404
        )

        # Profile with samples
        prof = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/profile",
            headers=headers_a,
        )
        assert prof.status_code == 200
        body = prof.json()
        assert body["send_sample_values"] is True
        assert body["schema_changed"] is False
        assert len(body["tables"][0]["columns"][1]["sample_values"]) == 2

        # Cross-workspace isolation
        assert (
            client.get(
                f"/api/workspaces/{ws_a}/sources/{src_id}/schema", headers=headers_b
            ).status_code
            == 403
        )

        # Disable sample sharing
        priv = client.patch(
            f"/api/workspaces/{ws_a}/sources/{src_id}/schema/privacy",
            json={"send_sample_values": False},
            headers=headers_a,
        )
        assert priv.status_code == 200
        assert priv.json()["send_sample_values"] is False
        assert priv.json()["tables"][0]["columns"][1]["sample_values"] == []

        # Update table description and verify persistence
        desc_resp = client.patch(
            f"/api/workspaces/{ws_a}/sources/{src_id}/schema/tables/items",
            json={"description": "Catalog of purchasable items"},
            headers=headers_a,
        )
        assert desc_resp.status_code == 200
        assert desc_resp.json()["tables"][0]["description"] == "Catalog of purchasable items"

        # Mutate schema and re-profile
        with sqlite3.connect(target_db) as conn:
            conn.execute("ALTER TABLE items ADD COLUMN price REAL")
            conn.commit()

        prof2 = client.post(
            f"/api/workspaces/{ws_a}/sources/{src_id}/profile",
            headers=headers_a,
        )
        assert prof2.status_code == 200
        assert prof2.json()["schema_changed"] is True
        assert prof2.json()["affected_definitions"] == ["items"]
