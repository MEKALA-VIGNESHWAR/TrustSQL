"""Tests for automatic CSV upload analytics, streaming, preview pagination, and persistence."""

from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.dataset_analytics import compute_dataset_analytics, query_dataset_preview
from app.db.base import Base
from app.db.session import get_session_factory
from app.main import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, str, str, str]:
    """Create isolated FastAPI client with two users and one workspace."""
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{tmp_path / 'analytics_app.db'}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
        upload_staging_dir=str(tmp_path / "uploads"),
    )
    app = create_app(settings)
    engine = get_session_factory(settings.app_db_url).kw["bind"]
    Base.metadata.create_all(engine)
    client = TestClient(app)

    tok_a = client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "Password123!", "full_name": "Alice"},
    ).json()["access_token"]
    tok_b = client.post(
        "/api/auth/register",
        json={"email": "bob@example.com", "password": "Password123!", "full_name": "Bob"},
    ).json()["access_token"]
    ws_id = client.post(
        "/api/workspaces",
        json={"name": "Analytics WS"},
        headers={"Authorization": f"Bearer {tok_a}"},
    ).json()["id"]
    return client, tok_a, tok_b, ws_id


def test_csv_upload_triggers_analytics_detail_refresh_preview_and_isolation(tmp_path: Path) -> None:
    """Uploading a CSV automatically computes and persists overview, stats, correlation, and preview."""
    client, tok_a, tok_b, ws_id = _make_client(tmp_path)
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}

    csv_bytes = (
        b"region,amount,qty\n"
        b"North,10,1\n"
        b"North,20,2\n"
        b"South,30,3\n"
        b"South,40,4\n"
        b"West,500,50\n"
        b"North,10,1\n"
        b",25,\n"
    )
    up = client.post(
        f"/api/workspaces/{ws_id}/datasets/upload",
        files={"file": ("sales_metrics.csv", csv_bytes, "text/csv")},
        headers=ha,
    )
    assert up.status_code == 201, up.text
    up_body = up.json()
    ds_id = up_body["id"]
    assert up_body["status"] == "analyzed"
    assert up_body["file_size_bytes"] == len(csv_bytes)
    assert up_body["row_count"] == 7

    # Retrieve persisted dataset details + analytics + preview
    detail = client.get(f"/api/workspaces/{ws_id}/datasets/{ds_id}", headers=ha)
    assert detail.status_code == 200
    body = detail.json()
    analytics = body["analytics"]
    assert analytics["file_name"] == "sales_metrics.csv"
    assert analytics["row_count"] == 7
    assert analytics["column_count"] == 3
    assert analytics["duplicate_rows"] == 1
    assert analytics["total_null_cells"] == 2

    # Numeric stats (min, max, mean, median, std, outliers, histogram)
    amt_stats = next(s for s in analytics["numeric_stats"] if s["column"] == "amount")
    assert amt_stats["min"] == 10.0
    assert amt_stats["max"] == 500.0
    assert amt_stats["outlier_count"] >= 1
    assert len(amt_stats["histogram"]) >= 1

    # Categorical stats (unique count + top values with pct)
    reg_stats = next(s for s in analytics["categorical_stats"] if s["column"] == "region")
    assert reg_stats["unique_count"] == 3
    assert reg_stats["top_values"][0]["value"] == "North"
    assert reg_stats["top_values"][0]["count"] == 3

    # Correlation matrix across amount & qty
    assert analytics["correlation"] is not None
    assert analytics["correlation"]["columns"] == ["amount", "qty"]
    assert analytics["correlation"]["matrix"][0][1] > 0.9

    # Searchable, paginated preview
    prev = client.get(
        f"/api/workspaces/{ws_id}/datasets/{ds_id}/preview?search=South&page=1&page_size=10",
        headers=ha,
    )
    assert prev.status_code == 200
    assert prev.json()["total_rows"] == 2

    # Refresh analytics endpoint
    ref = client.post(
        f"/api/workspaces/{ws_id}/datasets/{ds_id}/analytics/refresh",
        headers=ha,
    )
    assert ref.status_code == 200
    assert ref.json()["row_count"] == 7

    # Cross-workspace isolation
    assert client.get(f"/api/workspaces/{ws_id}/datasets/{ds_id}", headers=hb).status_code == 403
    assert (
        client.get(f"/api/workspaces/{ws_id}/datasets/{ds_id}/preview", headers=hb).status_code
        == 403
    )


def test_large_csv_chunked_streaming_analytics_and_preview(tmp_path: Path) -> None:
    """Large CSVs stream in chunks without loading the entire file into RAM."""
    csv_path = tmp_path / "large.csv"
    lines = ["category,price\n"] + [f"cat_{i % 5},{i * 1.5}\n" for i in range(120)]
    csv_path.write_text("".join(lines), encoding="utf-8")

    analytics = compute_dataset_analytics(
        csv_path,
        file_type="csv",
        original_filename="large.csv",
        chunk_threshold_bytes=100,
    )
    assert analytics.chunked_streaming is True
    assert analytics.row_count == 120
    assert analytics.column_count == 2

    preview = query_dataset_preview(
        csv_path,
        file_type="csv",
        dataset_id="ds_large",
        search="cat_3",
        page=2,
        page_size=5,
    )
    assert preview.total_rows == 24
    assert len(preview.rows) == 5
