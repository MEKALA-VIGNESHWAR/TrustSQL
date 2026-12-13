"""Tests for file upload, content sniffing, zip-bomb guard, formula sanitization, and staging."""

import io
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.api.deps import limiter
from app.config import Settings
from app.core.errors import AppError
from app.core.uploads import (
    sanitize_cell_value,
    sanitize_identifier,
    sniff_and_validate_upload,
)
from app.db.base import Base
from app.db.session import get_engine
from app.main import create_app


def _setup_app(tmp_path: Path, max_upload_mb: int = 25) -> TestClient:
    """Create isolated TestClient with temp SQLite app DB and temp staging dir."""
    app_db = tmp_path / "app.db"
    app_db_url = f"sqlite+pysqlite:///{app_db.as_posix()}"
    Base.metadata.create_all(bind=get_engine(app_db_url))
    limiter.reset()

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_db_url=app_db_url,
        auth_enabled=True,
        jwt_secret="test-jwt-secret-for-uploads-suite-32",
        encryption_key=Fernet.generate_key().decode("utf-8"),
        upload_staging_dir=str(tmp_path / "uploads"),
        max_upload_mb=max_upload_mb,
        max_zip_uncompressed_mb=5,
        chroma_persist_dir=str(tmp_path / "chroma"),
    )
    return TestClient(create_app(settings))


def _make_xlsx_bytes() -> bytes:
    """Build a valid two-sheet .xlsx file in memory."""
    wb = Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "Summary"
    ws1.append(["Metric", "Val"])
    ws1.append(["Total", 100])

    ws2 = wb.create_sheet("Sales")
    ws2.append(["Order ID", "Customer Name", "Amount"])
    ws2.append([1, "=CMD|' /C calc'!A0", 250.5])
    ws2.append([2, "Alice", -40.0])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_csv_upload_profile_import_and_delete_with_formula_sanitization(tmp_path: Path) -> None:
    """CSV upload neutralizes formulas, profiles nulls/duplicates, imports, and cleans up."""
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "u1@example.com", "full_name": "U1", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        reg2 = client.post(
            "/api/auth/register",
            json={"email": "u2@example.com", "full_name": "U2", "password": "Password123!"},
        )
        headers2 = {"Authorization": f"Bearer {reg2.json()['access_token']}"}

        # cp1252 / latin-1 encoded CSV with formula injection, duplicate row, and NULL
        csv_text = (
            "123 Col,Name,Amount\n"
            "1,Café,=1+1\n"
            "1,Café,=1+1\n"
            "2,Bob,\n"
        )
        csv_bytes = csv_text.encode("cp1252")

        up = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("99_sales.csv", csv_bytes, "text/csv")},
            headers=headers,
        )
        assert up.status_code == 201
        ds_id = up.json()["id"]

        prof = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/profile",
            headers=headers,
        )
        assert prof.status_code == 200
        p_body = prof.json()["profile"]
        assert p_body["row_count"] == 3
        assert p_body["duplicate_rows"] == 1
        assert p_body["columns"][0]["name"] == "t_123_col"
        assert p_body["columns"][2]["null_count"] == 1

        imp = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/import",
            json={"table_name": "sales_upload"},
            headers=headers,
        )
        assert imp.status_code == 200
        imp_body = imp.json()
        assert imp_body["status"] == "imported"
        assert imp_body["source_id"] is not None

        # Registered source is visible and testable via B3 sources API
        sources = client.get(f"/api/workspaces/{ws_id}/sources", headers=headers).json()
        assert any(s["id"] == imp_body["source_id"] for s in sources)

        # Cross-workspace isolation
        assert (
            client.delete(
                f"/api/workspaces/{ws_id}/datasets/{ds_id}", headers=headers2
            ).status_code
            == 403
        )

        # Delete cleans staging table, source, and file
        deleted = client.delete(f"/api/workspaces/{ws_id}/datasets/{ds_id}", headers=headers)
        assert deleted.status_code == 204
        assert client.get(f"/api/workspaces/{ws_id}/sources", headers=headers).json() == []


def test_two_datasets_same_table_name_are_isolated(tmp_path: Path) -> None:
    """Two datasets in one workspace with the same table name stay separate.

    Regression for per-dataset staging: previously both shared one workspace
    staging DB/schema and the second import replaced the first dataset.
    """
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "iso@example.com", "full_name": "Iso", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        def upload_and_import(filename: str, csv_text: str) -> dict:
            up = client.post(
                f"/api/workspaces/{ws_id}/datasets/upload",
                files={"file": (filename, csv_text.encode(), "text/csv")},
                headers=headers,
            )
            assert up.status_code == 201
            ds_id = up.json()["id"]
            imp = client.post(
                f"/api/workspaces/{ws_id}/datasets/{ds_id}/import",
                json={"table_name": "data"},
                headers=headers,
            )
            assert imp.status_code == 200
            return {"ds_id": ds_id, "source_id": imp.json()["source_id"]}

        first = upload_and_import("first.csv", "id,amount\n1,100\n")
        second = upload_and_import("second.csv", "id,amount\n2,200\n3,300\n")

        assert first["source_id"] != second["source_id"]
        # Each dataset has its own staging DB file under the workspace dir.
        staging_dir = tmp_path / "uploads" / ws_id
        assert (staging_dir / f"{first['ds_id']}.db").exists()
        assert (staging_dir / f"{second['ds_id']}.db").exists()

        # Both sources profile independently (row counts do not bleed across).
        def profile_rows(source_id: str) -> int:
            prof = client.post(
                f"/api/workspaces/{ws_id}/sources/{source_id}/profile",
                json={},
                headers=headers,
            )
            assert prof.status_code == 200
            tables = prof.json()["tables"]
            return tables[0]["row_count"]

        assert profile_rows(first["source_id"]) == 1
        assert profile_rows(second["source_id"]) == 2

        # Deleting the first dataset leaves the second fully intact.
        assert (
            client.delete(
                f"/api/workspaces/{ws_id}/datasets/{first['ds_id']}", headers=headers
            ).status_code
            == 204
        )
        assert profile_rows(second["source_id"]) == 2


def test_xlsx_sheet_selection_and_sanitization(tmp_path: Path) -> None:
    """Multi-sheet XLSX selects sheet, neutralizes formulas, and imports cleanly."""
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "xl@example.com", "full_name": "XL", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        xlsx_bytes = _make_xlsx_bytes()
        up = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("report.xlsx", xlsx_bytes, "application/octet-stream")},
            headers=headers,
        )
        assert up.status_code == 201
        assert up.json()["sheet_names"] == ["Summary", "Sales"]
        ds_id = up.json()["id"]

        prof = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/profile",
            json={"sheet_name": "Sales"},
            headers=headers,
        )
        assert prof.status_code == 200
        assert prof.json()["selected_sheet"] == "Sales"
        assert prof.json()["row_count"] == 2

        imp = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/import",
            json={"sheet_name": "Sales", "table_name": "sales_sheet"},
            headers=headers,
        )
        assert imp.status_code == 200
        assert imp.json()["table_name"] == "sales_sheet"


def test_upload_rejects_huge_spoofed_malformed_macros_and_zip_bombs(tmp_path: Path) -> None:
    """Adversarial uploads (oversized, spoofed, corrupt, macro, zip bomb) are rejected."""
    assert sanitize_identifier("123 bad-col!") == "t_123_bad_col"
    assert sanitize_cell_value("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_cell_value("-42.5") == "-42.5"

    # Spoofed binary renamed to .csv
    with pytest.raises(AppError) as spoofing_err:
        sniff_and_validate_upload("evil.csv", b"MZ\x90\x00binary")
    assert spoofing_err.value.code == "INVALID_FILE_CONTENT"

    # Malformed .xlsx (PK header but corrupt zip)
    with pytest.raises(AppError) as corrupt_err:
        sniff_and_validate_upload("corrupt.xlsx", b"PK\x03\x04corrupt-bytes")
    assert corrupt_err.value.code == "MALFORMED_FILE"

    # Macro-enabled archive disguised as .xlsx
    macro_buf = io.BytesIO()
    with zipfile.ZipFile(macro_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/vbaProject.bin", b"macro-payload")
    with pytest.raises(AppError) as macro_err:
        sniff_and_validate_upload("macro.xlsx", macro_buf.getvalue())
    assert macro_err.value.code == "MACROS_NOT_ALLOWED"

    # Zip bomb: small compressed payload expanding to > 5 MB
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/worksheets/sheet1.xml", b"A" * (6 * 1024 * 1024))
    with pytest.raises(AppError) as bomb_err:
        sniff_and_validate_upload(
            "bomb.xlsx", bomb_buf.getvalue(), max_zip_uncompressed_mb=5
        )
    assert bomb_err.value.code == "ZIP_BOMB_DETECTED"

    # Oversized file rejected by API with 413
    with _setup_app(tmp_path, max_upload_mb=1) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "big@example.com", "full_name": "Big", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        huge = b"a,b\n" + (b"1,2\n" * (300 * 1024))
        resp = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("huge.csv", huge, "text/csv")},
            headers=headers,
        )
        assert resp.status_code == 413
        assert resp.json()["code"] == "FILE_TOO_LARGE"
