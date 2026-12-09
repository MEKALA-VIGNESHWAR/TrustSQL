"""Unit and integration tests for safe read-only SQL execution and result hashing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.core.executor import compute_result_hash, execute_validated_query
from app.core.validator import ValidatedQuery, validate_sql
from app.db.adapters.base import QueryResult
from app.db.adapters.sqlite import SqliteAdapter


@pytest.fixture()
def sqlite_shop(tmp_path: Path) -> SqliteAdapter:
    """Create a temporary SQLite database with sample orders and customers."""
    db_file = tmp_path / "exec_test.db"
    rw = SqliteAdapter(f"sqlite+pysqlite:///{db_file}", readonly_mode=False)
    rw.connect()
    engine = rw._require_engine()
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE cust (cust_id INTEGER PRIMARY KEY, nm TEXT)"))
        conn.execute(
            text("CREATE TABLE orders (ord_id INTEGER PRIMARY KEY, cust_id INTEGER, tot_amt REAL)")
        )
        conn.execute(text("INSERT INTO cust VALUES (1, 'Alice'), (2, 'Bob')"))
        for i in range(1, 16):
            conn.execute(text(f"INSERT INTO orders VALUES ({i}, {(i % 2) + 1}, {i * 10.12345})"))
    rw.close()

    ro = SqliteAdapter(f"sqlite+pysqlite:///{db_file}", readonly_mode=True)
    ro.connect()
    return ro


def test_executor_refuses_unvalidated_or_forged_sql(sqlite_shop: SqliteAdapter) -> None:
    """Executor must reject raw strings or forged ValidatedQuery tokens."""
    with pytest.raises(AppError) as exc_raw:
        execute_validated_query(sqlite_shop, "SELECT 1")  # type: ignore[arg-type]
    assert exc_raw.value.code == "UNVALIDATED_SQL"

    forged = ValidatedQuery(
        sql="SELECT 1",
        dialect="sqlite",
        tables_used=(),
        has_order_by=False,
        estimated_cost=None,
        warnings=(),
        _validator_token="forged-token",
    )
    with pytest.raises(AppError) as exc_forged:
        execute_validated_query(sqlite_shop, forged)
    assert exc_forged.value.code == "UNVALIDATED_SQL"
    sqlite_shop.close()


def test_executor_runs_validated_sql_with_row_cap_and_truncation(
    sqlite_shop: SqliteAdapter,
) -> None:
    """Executor runs validated SQL, enforces row_limit, and sets truncated flag."""
    schema = {
        "orders": {"ord_id", "cust_id", "tot_amt"},
        "cust": {"cust_id", "nm"},
    }
    vr, validated = validate_sql(
        "SELECT ord_id, tot_amt FROM orders ORDER BY ord_id",
        dialect="sqlite",
        allowed_schema=schema,
        row_limit=1000,
    )
    assert vr.valid and validated is not None

    outcome = execute_validated_query(
        sqlite_shop,
        validated,
        row_limit=5,
        question="Show orders",
        max_input_table_rows=15,
    )
    assert len(outcome.result.rows) == 5
    assert outcome.result.truncated is True
    assert outcome.result_hash
    assert outcome.sanity_flags == []
    sqlite_shop.close()


def test_compute_result_hash_ignores_aliases_rounds_decimals_and_respects_order_by() -> None:
    """Result hash ignores column aliases, rounds to 4 decimals, and sorts unless ORDER BY."""
    r1 = QueryResult(
        columns=["total_revenue", "dt", "flag", "note"],
        rows=[
            {"total_revenue": Decimal("100.12344"), "dt": date(2026, 1, 1), "flag": True, "note": None},
            {"total_revenue": Decimal("50.5"), "dt": date(2026, 1, 2), "flag": False, "note": "ok"},
        ],
    )
    r2 = QueryResult(
        columns=["alias_b", "d", "f", "n"],
        rows=[
            {"alias_b": 50.50001, "d": date(2026, 1, 2), "f": False, "n": "ok"},
            {"alias_b": 100.12341, "d": date(2026, 1, 1), "f": True, "n": None},
        ],
    )

    # Without ORDER BY: different row order & aliases & rounding within 4 decimals -> identical hash
    assert compute_result_hash(r1, preserve_row_order=False) == compute_result_hash(
        r2, preserve_row_order=False
    )

    # With ORDER BY: swapped row order -> different hash
    assert compute_result_hash(r1, preserve_row_order=True) != compute_result_hash(
        r2, preserve_row_order=True
    )
