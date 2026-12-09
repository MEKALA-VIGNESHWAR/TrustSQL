"""Tests for auth endpoints, rate limiting, and cross-user workspace isolation."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.deps import limiter
from app.config import Settings
from app.db.base import Base
from app.db.session import get_engine
from app.main import create_app


def _make_client(tmp_path: Path, auth_enabled: bool = True) -> TestClient:
    """Create an isolated TestClient backed by a fresh SQLite database file."""
    db_file = tmp_path / f"app_{'auth' if auth_enabled else 'dev'}.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    engine = get_engine(db_url)
    Base.metadata.create_all(bind=engine)
    limiter.reset()
    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=db_url,
        auth_enabled=auth_enabled,
        jwt_secret="test-jwt-secret-for-auth-suite-32",
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings))


def test_register_login_and_me_flow(tmp_path: Path) -> None:
    """Register creates user + default workspace, login verifies password, /me returns user."""
    with _make_client(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={
                "email": "Alice@Example.com",
                "full_name": "Alice Analyst",
                "password": "StrongPassword123!",
            },
        )
        assert reg.status_code == 201
        reg_body = reg.json()
        assert reg_body["user"]["email"] == "alice@example.com"
        assert "password_hash" not in reg_body["user"]
        token = reg_body["access_token"]

        # Duplicate email rejected
        dup = client.post(
            "/api/auth/register",
            json={
                "email": "alice@example.com",
                "full_name": "Alice Two",
                "password": "StrongPassword123!",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "EMAIL_ALREADY_REGISTERED"

        # Wrong password rejected
        bad_login = client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "wrong-password"},
        )
        assert bad_login.status_code == 401
        assert bad_login.json()["code"] == "INVALID_CREDENTIALS"

        # Valid login succeeds
        ok_login = client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "StrongPassword123!"},
        )
        assert ok_login.status_code == 200

        # /me requires valid Bearer token
        assert client.get("/api/auth/me").status_code == 401
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["email"] == "alice@example.com"


def test_workspace_crud_and_cross_user_isolation(tmp_path: Path) -> None:
    """User B cannot read, list, update, or delete User A's workspaces."""
    with _make_client(tmp_path) as client:
        r_a = client.post(
            "/api/auth/register",
            json={"email": "a@example.com", "full_name": "User A", "password": "Password123!"},
        )
        token_a = r_a.json()["access_token"]
        headers_a = {"Authorization": f"Bearer {token_a}"}

        r_b = client.post(
            "/api/auth/register",
            json={"email": "b@example.com", "full_name": "User B", "password": "Password123!"},
        )
        token_b = r_b.json()["access_token"]
        headers_b = {"Authorization": f"Bearer {token_b}"}

        # User A creates a workspace
        created = client.post(
            "/api/workspaces",
            json={"name": "A Secret Analytics"},
            headers=headers_a,
        )
        assert created.status_code == 201
        ws_a_id = created.json()["id"]

        # User A lists 2 workspaces (default + created); User B only sees their own 1
        list_a = client.get("/api/workspaces", headers=headers_a).json()
        list_b = client.get("/api/workspaces", headers=headers_b).json()
        assert len(list_a) == 2
        assert len(list_b) == 1
        assert all(w["id"] != ws_a_id for w in list_b)

        # User B cannot GET, PATCH, or DELETE User A's workspace
        assert client.get(f"/api/workspaces/{ws_a_id}", headers=headers_b).status_code == 403
        assert (
            client.patch(
                f"/api/workspaces/{ws_a_id}",
                json={"name": "Hacked"},
                headers=headers_b,
            ).status_code
            == 403
        )
        assert client.delete(f"/api/workspaces/{ws_a_id}", headers=headers_b).status_code == 403

        # User A can GET, PATCH, and DELETE their workspace
        assert client.get(f"/api/workspaces/{ws_a_id}", headers=headers_a).status_code == 200
        patched = client.patch(
            f"/api/workspaces/{ws_a_id}",
            json={"name": "A Renamed"},
            headers=headers_a,
        )
        assert patched.status_code == 200
        assert patched.json()["name"] == "A Renamed"
        assert client.delete(f"/api/workspaces/{ws_a_id}", headers=headers_a).status_code == 204
        assert client.get(f"/api/workspaces/{ws_a_id}", headers=headers_a).status_code == 404


def test_auth_disabled_dev_fallback(tmp_path: Path) -> None:
    """When AUTH_ENABLED=false in non-prod, requests resolve to the local dev user."""
    with _make_client(tmp_path, auth_enabled=False) as client:
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "dev@trustsql.local"
        ws = client.post("/api/workspaces", json={"name": "Dev Workspace"})
        assert ws.status_code == 201


def test_login_rate_limiting_returns_429(tmp_path: Path) -> None:
    """Exceeding the login rate limit returns HTTP 429 RATE_LIMITED."""
    with _make_client(tmp_path) as client:
        for _ in range(10):
            resp = client.post(
                "/api/auth/login",
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            assert resp.status_code == 401

        limited = client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password"},
        )
        assert limited.status_code == 429
        assert limited.json()["code"] == "RATE_LIMITED"
