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


def test_messy_headers_types_and_currency_coercion(tmp_path: Path) -> None:
    """Preamble header detection, duplicate/empty headers, ₹/%/date/bool coercion."""
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "messy@example.com", "full_name": "Messy", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        csv_text = (
            "School Marks Export,,,,,,\n"
            "Generated 2026-12-01,,,,,,\n"
            "Roll No,విద్యార్థి పేరు,Maths (₹ Fees),Score %,Pass?,Exam Date, ,Maths (₹ Fees)\n"
            "1,Asha,\"₹1,23,456\",85.5%,Yes,05/01/2026,,\"₹500\"\n"
            "2,Ravi,\"₹2,000\",N/A,n,13/01/2026,,\"₹700\"\n"
            "3,Meera,3000,72%,Y,20/01/2026,,900\n"
        )
        up = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("marks.csv", csv_text.encode("utf-8"), "text/csv")},
            headers=headers,
        )
        assert up.status_code == 201
        ds_id = up.json()["id"]

        prof = client.post(f"/api/workspaces/{ws_id}/datasets/{ds_id}/profile", headers=headers)
        assert prof.status_code == 200, prof.text
        body = prof.json()["profile"]
        assert body["row_count"] == 3
        cols = {c["original_name"]: c for c in body["columns"]}
        assert "విద్యార్థి పేరు" in cols  # non-English header preserved as original
        by_clean = {c["name"]: c for c in body["columns"]}
        fees = by_clean["maths_fees"]
        assert fees["converted_type"] == "number"
        assert fees["original_name"] == "Maths (₹ Fees)"  # safe SQL identifier generated
        assert cols["Score %"]["converted_type"] == "number"
        assert cols["Score %"]["null_count"] == 1  # N/A became NULL
        assert cols["Pass?"]["converted_type"] == "boolean"
        assert cols["Exam Date"]["converted_type"] == "date"
        assert cols["Exam Date"]["date_ambiguous"] is False  # 13/20 prove day-first

        imp = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/import",
            json={"table_name": "marks"},
            headers=headers,
        )
        assert imp.status_code == 200, imp.text
        src_id = imp.json()["source_id"]
        prof2 = client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", json={}, headers=headers)
        assert prof2.status_code == 200
        tables = {t["name"]: t for t in prof2.json()["tables"]}
        assert "marks" in tables
        assert tables["marks"]["row_count"] == 3


def test_xlsx_imports_all_sheets_when_no_sheet_chosen(tmp_path: Path) -> None:
    """Workbook import without a sheet choice stages every sheet as a table."""
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "multi@example.com", "full_name": "Multi", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        up = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("report.xlsx", _make_xlsx_bytes(), "application/octet-stream")},
            headers=headers,
        )
        assert up.status_code == 201
        ds_id = up.json()["id"]

        imp = client.post(f"/api/workspaces/{ws_id}/datasets/{ds_id}/import", headers=headers)
        assert imp.status_code == 200, imp.text
        assert set(imp.json()["table_name"].split(",")) == {"summary", "sales"}
        src_id = imp.json()["source_id"]

        prof = client.post(f"/api/workspaces/{ws_id}/sources/{src_id}/profile", json={}, headers=headers)
        assert prof.status_code == 200
        assert {t["name"] for t in prof.json()["tables"]} == {"summary", "sales"}


def test_upload_filename_sanitization_and_row_limit_guard(tmp_path: Path) -> None:
    """Sanitize path-traversal filenames and enforce per-file row limits."""
    from app.core.uploads import parse_upload_dataframe, sanitize_filename

    assert sanitize_filename("../../etc/passwd.csv") == "passwd.csv"
    assert sanitize_filename("C:\\Users\\evil\\..\\sales\x00.xlsx") == "sales.xlsx"
    assert sanitize_filename("...") == "upload.csv"

    csv_file = tmp_path / "many_rows.csv"
    csv_file.write_text("id,val\n1,a\n2,b\n3,c\n4,d\n", encoding="utf-8")
    with pytest.raises(AppError) as row_err:
        parse_upload_dataframe(csv_file, "csv", max_rows=2)
    assert row_err.value.code == "ROW_LIMIT_EXCEEDED"
    assert row_err.value.status_code == 413


def test_csv_delimiter_detection_table_rename_and_reupload(tmp_path: Path) -> None:
    """Detect semicolon/pipe CSV delimiters, emit quality warnings, rename table, and re-upload."""
    with _setup_app(tmp_path) as client:
        reg = client.post(
            "/api/auth/register",
            json={"email": "m3@example.com", "full_name": "M3", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        ws_id = client.get("/api/workspaces", headers=headers).json()[0]["id"]

        # Semicolon-delimited CSV with duplicate row and high-null column
        semi_csv = (
            "order_id;customer_name;notes\n"
            "101;Alice;\n"
            "101;Alice;\n"
            "102;Bob;\n"
        ).encode("utf-8-sig")

        up = client.post(
            f"/api/workspaces/{ws_id}/datasets/upload",
            files={"file": ("eu_orders.csv", semi_csv, "text/csv")},
            headers=headers,
        )
        assert up.status_code == 201, up.text
        ds_id = up.json()["id"]

        prof = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/profile",
            headers=headers,
        )
        assert prof.status_code == 200
        p_body = prof.json()["profile"]
        assert p_body["detected_delimiter"] == ";"
        assert p_body["detected_encoding"] == "utf-8-sig"
        assert any("duplicate" in w.lower() for w in p_body["warnings"])
        assert any("notes" in w.lower() for w in p_body["warnings"])

        imp = client.post(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/import",
            json={"table_name": "eu_orders"},
            headers=headers,
        )
        assert imp.status_code == 200
        orig_source_id = imp.json()["source_id"]

        # Rename table from eu_orders -> clean_orders
        renamed = client.patch(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/tables/eu_orders",
            json={"new_name": "clean_orders"},
            headers=headers,
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["dataset"]["table_name"] == "clean_orders"
        assert renamed.json()["tables"][0]["name"] == "clean_orders"

        # Preview the renamed table
        prev = client.get(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/preview?table_name=clean_orders",
            headers=headers,
        )
        assert prev.status_code == 200
        assert prev.json()["total_rows"] == 3

        # Re-upload updated pipe-delimited CSV preserving dataset_id & source_id
        pipe_csv = b"order_id|customer_name|amount\n201|Carol|500\n202|Dave|750\n"
        reup = client.put(
            f"/api/workspaces/{ws_id}/datasets/{ds_id}/reupload",
            files={"file": ("eu_orders_v2.csv", pipe_csv, "text/csv")},
            headers=headers,
        )
        assert reup.status_code == 200, reup.text
        assert reup.json()["id"] == ds_id
        assert reup.json()["source_id"] == orig_source_id
        assert reup.json()["row_count"] == 2
        assert reup.json()["profile"]["detected_delimiter"] == "|"
