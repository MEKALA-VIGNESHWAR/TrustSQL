"""Tests for ZIP dataset upload, security guards, multi-file profiling, relationship detection, and NL querying."""

from __future__ import annotations

import io
import json
import stat
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import Workbook  # type: ignore[import-untyped]

from app.api.ask import get_llm_provider_override
from app.config import Settings
from app.core.errors import AppError
from app.core.zip_bundle import extract_zip_bundle_securely
from app.db.base import Base
from app.db.session import get_session_factory
from app.llm import FakeLLMProvider
from app.main import create_app


def _make_xlsx_bytes(sheet_name: str, headers: list[str], rows: list[list[object]]) -> bytes:
    """Create an in-memory .xlsx workbook."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    """Build an in-memory .zip archive from (filename, content_bytes) pairs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def _create_test_client(tmp_path: Path, fake_llm: FakeLLMProvider | None = None) -> tuple[TestClient, str, str, str]:
    """Create isolated FastAPI TestClient with two registered users and one workspace."""
    settings = Settings(
        app_env="test",
        app_db_url=f"sqlite+pysqlite:///{tmp_path / 'zip_app.db'}",
        auth_enabled=True,
        jwt_secret="test-jwt-secret-with-at-least-32-chars",
        encryption_key=Fernet.generate_key().decode("ascii"),
        chroma_persist_dir=str(tmp_path / "chroma"),
        upload_staging_dir=str(tmp_path / "uploads"),
    )
    app = create_app(settings)
    if fake_llm is not None:
        app.dependency_overrides[get_llm_provider_override] = lambda: fake_llm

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
        json={"name": "Alice ZIP WS"},
        headers={"Authorization": f"Bearer {tok_a}"},
    ).json()["id"]
    return client, tok_a, tok_b, ws_id


def test_zip_upload_multi_file_relationships_review_ask_and_delete(tmp_path: Path) -> None:
    """Upload CSV+XLSX+JSON ZIP, detect relationships, confirm/edit, query via /api/ask, and delete."""
    fake = FakeLLMProvider(
        responses=[
            json.dumps(
                {
                    "needs_clarification": False,
                    "sql": (
                        "SELECT c.name, SUM(o.amount) AS total_spent "
                        "FROM orders o JOIN customers c ON o.cust_id = c.cust_id "
                        "GROUP BY c.name ORDER BY total_spent DESC"
                    ),
                    "assumptions": [],
                    "uses_approved_metric": True,
                }
            ),
            json.dumps({"bullets": ["Joined orders with customers on cust_id and summed amount."]}),
        ]
    )
    client, tok_a, tok_b, ws_id = _create_test_client(tmp_path, fake_llm=fake)
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}

    customers_csv = b"cust_id,name,city\n1,Alice,Delhi\n2,Bob,Mumbai\n3,Carol,Pune\n"
    orders_xlsx = _make_xlsx_bytes(
        "Orders",
        ["ord_id", "cust_id", "amount"],
        [[101, 1, 200.0], [102, 1, 150.0], [103, 2, 90.0], [104, 3, 50.0]],
    )
    payments_json = json.dumps(
        [
            {"pay_id": 1001, "ord_id": 101, "mode": "UPI"},
            {"pay_id": 1002, "ord_id": 102, "mode": "Card"},
            {"pay_id": 1003, "ord_id": 103, "mode": "UPI"},
        ]
    ).encode("utf-8")

    bundle = _make_zip_bytes(
        [
            ("customers.csv", customers_csv),
            ("orders.xlsx", orders_xlsx),
            ("payments.json", payments_json),
            ("README.txt", b"Ignore unsupported text file"),
            ("broken.csv", b"\x00\x01\x02binary"),
        ]
    )

    res = client.post(
        f"/api/workspaces/{ws_id}/datasets/upload-zip",
        files={"file": ("shop_bundle.zip", bundle, "application/zip")},
        headers=ha,
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["dataset"]["file_type"] == "zip"
    assert len(body["files_processed"]) == 3
    assert len(body["skipped_files"]) == 2
    assert {t["name"] for t in body["tables"]} == {"customers", "orders", "payments"}

    rels = {(r["from_table"], r["from_column"], r["to_table"], r["to_column"]) for r in body["relationships"]}
    assert ("orders", "cust_id", "customers", "cust_id") in rels
    assert ("payments", "ord_id", "orders", "ord_id") in rels

    dataset_id = body["dataset"]["id"]
    source_id = body["source_id"]

    # Cross-workspace isolation
    assert (
        client.put(
            f"/api/workspaces/{ws_id}/datasets/{dataset_id}/relationships",
            json={"relationships": []},
            headers=hb,
        ).status_code
        == 403
    )

    # Confirm one relationship and reject the other
    confirm = client.put(
        f"/api/workspaces/{ws_id}/datasets/{dataset_id}/relationships",
        json={
            "relationships": [
                {
                    "from_table": "orders",
                    "from_column": "cust_id",
                    "to_table": "customers",
                    "to_column": "cust_id",
                    "cardinality": "many_to_one",
                    "confirmed": True,
                },
                {
                    "from_table": "payments",
                    "from_column": "ord_id",
                    "to_table": "orders",
                    "to_column": "ord_id",
                    "cardinality": "many_to_one",
                    "confirmed": False,
                },
            ]
        },
        headers=ha,
    )
    assert confirm.status_code == 200
    assert len(confirm.json()) == 1
    assert confirm.json()[0]["origin"] == "user_confirmed"

    # Multi-table ZIP detail and per-table preview work cleanly
    zip_detail = client.get(
        f"/api/workspaces/{ws_id}/datasets/{dataset_id}",
        headers=ha,
    )
    assert zip_detail.status_code == 200
    assert len(zip_detail.json()["tables"]) == 3
    assert zip_detail.json()["relationships"][0]["origin"] == "user_confirmed"

    orders_preview = client.get(
        f"/api/workspaces/{ws_id}/datasets/{dataset_id}/preview?table_name=orders",
        headers=ha,
    )
    assert orders_preview.status_code == 200
    assert orders_preview.json()["total_rows"] == 4

    # Query the unified ZIP dataset in plain English via /api/ask
    ask_res = client.post(
        "/api/ask",
        json={
            "workspace_id": ws_id,
            "connection_id": source_id,
            "question": "Which customers spent the most in 2026?",
        },
        headers=ha,
    )
    assert ask_res.status_code == 200
    ask_body = ask_res.json()
    assert ask_body["status"] == "answered"
    assert ask_body["answer"]["rows"][0]["name"] == "Alice"
    assert ask_body["answer"]["rows"][0]["total_spent"] == 350.0

    # Delete cleans up staging tables, source, and extracted directory
    del_res = client.delete(f"/api/workspaces/{ws_id}/datasets/{dataset_id}", headers=ha)
    assert del_res.status_code == 204


def test_zip_duplicate_filenames_and_security_guards(tmp_path: Path) -> None:
    """Duplicate filenames resolve cleanly; corrupted, traversal, symlink, and zip bombs are blocked."""
    # 1. Duplicate filenames in subdirectories
    dup_zip = _make_zip_bytes(
        [
            ("dir_a/items.csv", b"id,val\n1,a\n"),
            ("dir_b/items.csv", b"id,val\n2,b\n"),
        ]
    )
    extracted = extract_zip_bundle_securely(dup_zip, tmp_path / "dup")
    assert len(extracted.entries) == 2
    assert {e.disk_path.name for e in extracted.entries} == {"items.csv", "items_2.csv"}

    # 2. Corrupted ZIP
    with pytest.raises(AppError) as exc_bad:
        extract_zip_bundle_securely(b"PK\x03\x04corrupted_data", tmp_path / "bad")
    assert exc_bad.value.code == "MALFORMED_FILE"

    # 3. Path traversal
    trav_zip = _make_zip_bytes([("../../etc/evil.csv", b"a,b\n1,2\n")])
    with pytest.raises(AppError) as exc_trav:
        extract_zip_bundle_securely(trav_zip, tmp_path / "trav")
    assert exc_trav.value.code == "UNSAFE_ZIP_PATH"

    # 4. Symlink entry
    sym_buf = io.BytesIO()
    with zipfile.ZipFile(sym_buf, "w") as zf:
        info = zipfile.ZipInfo("link.csv")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, b"/etc/passwd")
    with pytest.raises(AppError) as exc_sym:
        extract_zip_bundle_securely(sym_buf.getvalue(), tmp_path / "sym")
    assert exc_sym.value.code == "UNSAFE_ZIP_PATH"

    # 5. ZIP bomb (high compression ratio / oversized uncompressed)
    bomb_zip = _make_zip_bytes([("huge.csv", b"a,b\n" + (b"1,2\n" * 600_000))])
    with pytest.raises(AppError) as exc_bomb:
        extract_zip_bundle_securely(bomb_zip, tmp_path / "bomb", max_uncompressed_mb=1)
    assert exc_bomb.value.code == "ZIP_BOMB_DETECTED"

    # 6. Too many files
    many_zip = _make_zip_bytes([(f"f_{i}.csv", b"id\n1\n") for i in range(6)])
    with pytest.raises(AppError) as exc_many:
        extract_zip_bundle_securely(many_zip, tmp_path / "many", max_files=5)
    assert exc_many.value.code == "TOO_MANY_FILES"

    # 7. Nested archive inside ZIP must be explicitly rejected
    inner_zip = _make_zip_bytes([("secret.csv", b"id\n1\n")])
    nested_zip = _make_zip_bytes([("valid.csv", b"id\n1\n"), ("nested.zip", inner_zip)])
    with pytest.raises(AppError) as exc_nested:
        extract_zip_bundle_securely(nested_zip, tmp_path / "nested")
    assert exc_nested.value.code == "NESTED_ARCHIVE_NOT_ALLOWED"

    # 8. Transactional cleanup on partial failure during stage_zip_entries
    from sqlalchemy import inspect as sa_inspect

    from app.core.zip_bundle import stage_zip_entries
    from app.db.session import get_engine

    two_csv_zip = _make_zip_bytes(
        [
            ("first_ok.csv", b"id,name\n1,Alice\n2,Bob\n"),
            ("second_over_limit.csv", b"id,name\n3,Carol\n4,Dave\n5,Eve\n"),
        ]
    )
    ext_two = extract_zip_bundle_securely(two_csv_zip, tmp_path / "tx_extract")
    tx_db = tmp_path / "tx_staging.db"
    tx_engine = get_engine(f"sqlite+pysqlite:///{tx_db.as_posix()}")
    try:
        with pytest.raises(AppError) as tx_err:
            stage_zip_entries(
                ext_two.entries,
                rw_engine=tx_engine,
                staging_schema=None,
                max_total_rows=3,
            )
        assert tx_err.value.code == "ROW_LIMIT_EXCEEDED"
        # First table must have been rolled back / dropped on second table failure!
        assert sa_inspect(tx_engine).get_table_names() == []
    finally:
        tx_engine.dispose()
