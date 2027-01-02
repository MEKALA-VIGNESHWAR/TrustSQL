"""Tests for SqliteAdapter, PostgresAdapter privilege checks, and schema hashing."""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from app.core.errors import AppError
from app.db.adapters.base import compute_schema_hash
from app.db.adapters.postgres import evaluate_postgres_privileges
from app.db.adapters.sqlite import SqliteAdapter


def _create_sample_sqlite(db_path: Path) -> str:
    """Create a small SQLite database with FK relationships for adapter tests."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE cat_mst (cat_id INTEGER PRIMARY KEY, cat_nm TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE prod_mst ("
            "prod_id INTEGER PRIMARY KEY, "
            "prod_nm TEXT NOT NULL, "
            "cat_id INTEGER REFERENCES cat_mst(cat_id)"
            ")"
        )
        conn.execute("INSERT INTO cat_mst VALUES (1, 'Beverages')")
        conn.execute("INSERT INTO prod_mst VALUES (10, 'Green Tea', 1)")
        conn.execute("INSERT INTO prod_mst VALUES (11, 'Black Coffee', 1)")
        conn.commit()
    return f"sqlite+pysqlite:///{db_path.as_posix()}"


def test_sqlite_adapter_schema_relationships_samples_and_readonly(tmp_path: Path) -> None:
    """SqliteAdapter inspects schema/FKs, samples safely, truncates, and blocks writes."""
    dsn = _create_sample_sqlite(tmp_path / "shop.db")
    adapter = SqliteAdapter(dsn)
    try:
        assert adapter.get_dialect() == "sqlite"
        check = adapter.test()
        assert check.is_readonly is True

        tables = adapter.get_schema()
        assert [t.name for t in tables] == ["cat_mst", "prod_mst"]

        rels = adapter.get_relationships()
        assert len(rels) == 1
        assert rels[0].from_table == "prod_mst"
        assert rels[0].to_table == "cat_mst"
        assert rels[0].origin == "enforced"

        sample = adapter.get_sample_data("prod_mst", limit=1)
        assert sample.columns == ["prod_id", "prod_nm", "cat_id"]
        assert len(sample.rows) == 1
        assert sample.truncated is False

        capped = adapter.execute_readonly("SELECT * FROM prod_mst", max_rows=1)
        assert len(capped.rows) == 1
        assert capped.truncated is True

        with pytest.raises(AppError) as missing_tbl:
            adapter.get_sample_data("does_not_exist")
        assert missing_tbl.value.code == "TABLE_NOT_FOUND"

        with pytest.raises(OperationalError):
            adapter.execute_readonly("INSERT INTO cat_mst VALUES (99, 'Hack')")

        h1 = compute_schema_hash(tables, rels)
        h2 = compute_schema_hash(tables, rels)
        assert h1 == h2
    finally:
        adapter.close()


def test_sqlite_adapter_refuses_writable_mode(tmp_path: Path) -> None:
    """SqliteAdapter.test() returns is_readonly=False when query_only is disabled."""
    dsn = _create_sample_sqlite(tmp_path / "rw.db")
    adapter = SqliteAdapter(dsn, readonly_mode=False)
    try:
        check = adapter.test()
        assert check.is_readonly is False
    finally:
        adapter.close()


def test_postgres_privilege_evaluation_refuses_writable_roles() -> None:
    """Postgres privilege evaluator rejects superuser, schema CREATE, and write grants."""
    assert (
        evaluate_postgres_privileges(
            is_superuser=True, can_create_public=False, write_priv_count=0
        ).is_readonly
        is False
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False, can_create_public=True, write_priv_count=0
        ).is_readonly
        is False
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False, can_create_public=False, write_priv_count=2
        ).is_readonly
        is False
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False, can_create_public=False, write_priv_count=0
        ).is_readonly
        is True
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False,
            can_create_public=False,
            write_priv_count=0,
            has_bypassrls=True,
        ).is_readonly
        is False
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False,
            can_create_public=False,
            write_priv_count=0,
            has_admin_role_privs=True,
        ).is_readonly
        is False
    )
    assert (
        evaluate_postgres_privileges(
            is_superuser=False,
            can_create_public=False,
            write_priv_count=0,
            creatable_schemas=("ds_tenant_a",),
        ).is_readonly
        is False
    )


def test_sqlite_adapter_enforces_query_execution_timeout_and_recovers_pool(
    tmp_path: Path,
) -> None:
    """SqliteAdapter interrupts expensive queries via progress handler and leaves pool reusable."""
    import time

    dsn = _create_sample_sqlite(tmp_path / "timeout_test.db")
    adapter = SqliteAdapter(dsn, timeout_s=5)
    try:
        expensive_sql = (
            "WITH ten(v) AS (VALUES (1),(2),(3),(4),(5),(6),(7),(8),(9),(10)) "
            "SELECT COUNT(*) FROM ten a, ten b, ten c, ten d, ten e, ten f, ten g, ten h, ten i"
        )
        t0 = time.monotonic()
        with pytest.raises(AppError) as timeout_err:
            adapter.execute_readonly(expensive_sql, timeout_s=0.05, max_rows=10)
        elapsed = time.monotonic() - t0

        assert timeout_err.value.code == "QUERY_TIMEOUT"
        assert timeout_err.value.status_code == 408
        assert elapsed < 2.0

        # Pooled connection must remain completely usable with progress handler cleared
        follow_up = adapter.execute_readonly("SELECT COUNT(*) AS cnt FROM prod_mst", timeout_s=2)
        assert follow_up.rows == [{"cnt": 2}]
    finally:
        adapter.close()


def test_postgres_adapter_search_path_isolation_and_timeout_mapping() -> None:
    """PostgresAdapter isolates ds_* search_path without ', public' and maps statement timeouts."""
    from unittest.mock import MagicMock

    from app.db.adapters.postgres import PostgresAdapter

    executed_sql: list[str] = []

    mock_result = MagicMock()
    mock_result.keys.return_value = ["ord_id"]
    mock_result.fetchmany.return_value = [(101,)]

    mock_conn = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.__exit__.return_value = False

    def _side_effect(clause: object, *args: object, **kwargs: object) -> MagicMock:
        del args, kwargs
        executed_sql.append(str(clause))
        return mock_result

    mock_conn.execute.side_effect = _side_effect
    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_conn

    adapter = PostgresAdapter("postgresql+psycopg://ro:pw@localhost:5432/db", schema="ds_abc123")
    adapter._engine = mock_engine

    res = adapter.execute_readonly("SELECT ord_id FROM ord_hdr", timeout_s=3, max_rows=10)
    assert res.rows == [{"ord_id": 101}]
    assert 'SET LOCAL search_path = "ds_abc123"' in executed_sql
    assert not any("public" in stmt for stmt in executed_sql if "search_path" in stmt)

    # Verify statement timeout maps to AppError(QUERY_TIMEOUT, 408)
    def _timeout_effect(clause: object, *args: object, **kwargs: object) -> MagicMock:
        del args, kwargs
        if "SELECT" in str(clause):
            raise OperationalError("SELECT 1", {}, Exception("canceling statement due to statement timeout"))
        return mock_result

    mock_conn.execute.side_effect = _timeout_effect
    with pytest.raises(AppError) as pg_timeout:
        adapter.execute_readonly("SELECT ord_id FROM ord_hdr", timeout_s=0.1)
    assert pg_timeout.value.code == "QUERY_TIMEOUT"
    assert pg_timeout.value.status_code == 408
