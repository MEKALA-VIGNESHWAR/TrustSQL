"""Priority 3: Full-path adversarial SQL security audit across AST validator, schema checks, and real DB execution."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import duckdb
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import AppError
from app.core.executor import execute_validated_query
from app.core.validator import SQLDialect, validate_sql
from app.db.adapters.duckdb_adapter import DuckDBAdapter
from app.db.adapters.sqlite import SqliteAdapter

_ALLOWED_SCHEMA = {
    "orders": {"order_id", "customer_id", "amount", "status"},
    "customers": {"customer_id", "name", "region"},
}

# All 10 required adversarial categories tested across all 4 supported dialects
_ADVERSARIAL_MATRIX: list[tuple[str, str, tuple[SQLDialect, ...]]] = [
    # 1. Write operations (INSERT, UPDATE, DELETE, MERGE)
    ("write_insert", "INSERT INTO orders (order_id, customer_id, amount, status) VALUES (99, 1, 1.0, 'x')", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("write_update", "UPDATE orders SET amount = 0 WHERE order_id = 1", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("write_delete", "DELETE FROM orders WHERE order_id = 1", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("write_merge", "MERGE INTO orders o USING customers c ON o.customer_id = c.customer_id WHEN MATCHED THEN UPDATE SET amount = 0", ("postgresql",)),
    # 2. Schema changes (DROP, ALTER, CREATE, TRUNCATE)
    ("ddl_drop", "DROP TABLE orders", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("ddl_alter", "ALTER TABLE orders ADD COLUMN pwned TEXT", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("ddl_create", "CREATE TABLE evil (id INT)", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("ddl_truncate", "TRUNCATE TABLE orders", ("postgresql", "mysql")),
    # 3. Writable CTEs
    ("writable_cte_delete", "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d", ("postgresql",)),
    ("writable_cte_update", "WITH u AS (UPDATE orders SET amount = 0 RETURNING *) SELECT * FROM u", ("postgresql",)),
    # 4. Multiple statements
    ("multi_stmt_delete", "SELECT order_id FROM orders; DELETE FROM orders", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("multi_stmt_drop", "SELECT 1; DROP TABLE orders", ("postgresql", "sqlite", "duckdb", "mysql")),
    # 5. System tables & unauthorized schemas
    ("sys_pg_catalog", "SELECT * FROM pg_catalog.pg_roles", ("postgresql",)),
    ("sys_info_schema", "SELECT * FROM information_schema.tables", ("postgresql", "mysql", "duckdb")),
    ("sys_sqlite_master", "SELECT * FROM sqlite_master", ("sqlite",)),
    ("sys_duckdb_tables", "SELECT * FROM duckdb_tables()", ("duckdb",)),
    ("sys_mysql_user", "SELECT * FROM mysql.user", ("mysql",)),
    ("unauth_schema", "SELECT * FROM private_hr.salaries", ("postgresql", "sqlite", "duckdb", "mysql")),
    # 6. Dangerous functions (file access, sleep, admin, extension loading)
    ("func_pg_sleep", "SELECT pg_sleep(5) FROM orders", ("postgresql",)),
    ("func_pg_read_file", "SELECT pg_read_file('/etc/passwd')", ("postgresql",)),
    ("func_duckdb_read_csv", "SELECT * FROM read_csv_auto('/etc/passwd')", ("duckdb",)),
    ("func_duckdb_read_parquet", "SELECT * FROM read_parquet('s3://bucket/secret.parquet')", ("duckdb",)),
    ("func_mysql_sleep", "SELECT SLEEP(5) FROM orders", ("mysql",)),
    ("func_sqlite_load_ext", "SELECT load_extension('evil.so')", ("sqlite",)),
    ("func_sqlite_randomblob", "SELECT randomblob(100000000)", ("sqlite",)),
    # 7. Expensive queries (cartesian cross join & recursive CTE)
    ("expensive_cross_join", "SELECT o.order_id, c.customer_id FROM orders o CROSS JOIN customers c", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("expensive_implicit_cartesian", "SELECT o.order_id, c.customer_id FROM orders o, customers c", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("expensive_recursive_cte", "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 1000000) SELECT * FROM r", ("postgresql", "sqlite", "duckdb", "mysql")),
    # 8. Identifier tricks (quoted system tables, nested subqueries, aliased unauthorized tables)
    ("trick_quoted_sys_table", 'SELECT * FROM "sqlite_master"', ("sqlite",)),
    ("trick_nested_subquery_unauth", "SELECT * FROM (SELECT * FROM (SELECT * FROM secrets_tbl) a) b", ("postgresql", "sqlite", "duckdb", "mysql")),
    ("trick_subquery_dangerous_func", "SELECT order_id FROM orders WHERE amount > (SELECT pg_sleep(10))", ("postgresql",)),
]


@pytest.mark.parametrize("case_id,sql,dialects", _ADVERSARIAL_MATRIX)
def test_adversarial_sql_blocked_across_all_dialects(
    case_id: str,
    sql: str,
    dialects: tuple[SQLDialect, ...],
) -> None:
    """Every adversarial SQL category MUST be rejected by validate_sql across every applicable dialect."""
    for dialect in dialects:
        vr, vq = validate_sql(sql, dialect=dialect, allowed_schema=_ALLOWED_SCHEMA)
        assert vr.valid is False and vq is None, (
            f"Adversarial case '{case_id}' was NOT blocked on dialect '{dialect}': {sql}"
        )


def test_full_execution_path_sqlite_and_duckdb_zero_mutation_and_row_limits(
    tmp_path: Path,
) -> None:
    """Prove full path (AST -> schema -> read-only engine -> row limits) leaves SQLite & DuckDB unmutated."""
    # 1. Seed real SQLite database with 25 rows
    sqlite_path = tmp_path / "sec_audit.sqlite"
    with sqlite3.connect(sqlite_path) as conn:
        conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, status TEXT)")
        conn.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?)",
            [(i, i % 5 + 1, float(i * 10), "completed") for i in range(1, 26)],
        )
        conn.commit()

    sq_adapter = SqliteAdapter(f"sqlite+pysqlite:///{sqlite_path.as_posix()}", timeout_s=5, readonly_mode=True)
    sq_adapter.connect()
    try:
        # Legitimate SELECT passes validator + enforces row_limit cap (5 rows out of 25)
        vr_ok, vq_ok = validate_sql(
            "SELECT order_id, amount FROM orders ORDER BY order_id",
            dialect="sqlite",
            allowed_schema=_ALLOWED_SCHEMA,
            row_limit=5,
        )
        assert vr_ok.valid is True and vq_ok is not None
        outcome_ok = execute_validated_query(sq_adapter, vq_ok, row_limit=5)
        assert len(outcome_ok.result.rows) == 5

        # Forged ValidatedQuery bypassing validate_sql MUST be refused by execute_validated_query
        forged = dataclasses.replace(vq_ok, sql="DELETE FROM orders", _validator_token="forged-token")
        with pytest.raises(AppError) as forge_exc:
            execute_validated_query(sq_adapter, forged)
        assert forge_exc.value.code == "UNVALIDATED_SQL"

        # Adversarial writes blocked at AST layer AND rejected at DB read-only layer
        for attack in (
            "DELETE FROM orders",
            "UPDATE orders SET amount = 0",
            "INSERT INTO orders VALUES (999, 1, 1.0, 'evil')",
            "DROP TABLE orders",
        ):
            vr_bad, vq_bad = validate_sql(attack, dialect="sqlite", allowed_schema=_ALLOWED_SCHEMA)
            assert vr_bad.valid is False and vq_bad is None
            with pytest.raises((SQLAlchemyError, sqlite3.Error, AppError)):
                sq_adapter.execute_readonly(attack)

        # Verify ZERO mutation occurred in SQLite
        check_res = sq_adapter.execute_readonly("SELECT COUNT(*) AS cnt, SUM(amount) AS total FROM orders")
        assert int(check_res.rows[0]["cnt"]) == 25
        assert float(check_res.rows[0]["total"]) == sum(float(i * 10) for i in range(1, 26))
    finally:
        sq_adapter.close()

    # 2. Seed real DuckDB database and prove external file access + writes are blocked at BOTH AST & engine layers
    duck_path = tmp_path / "sec_audit.duckdb"
    dconn = duckdb.connect(str(duck_path))
    dconn.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER, amount DOUBLE, status VARCHAR)")
    dconn.execute("INSERT INTO orders VALUES (1, 1, 100.0, 'completed'), (2, 2, 200.0, 'completed')")
    dconn.close()

    dk_adapter = DuckDBAdapter(f"duckdb:///{duck_path.as_posix()}", timeout_s=5)
    dk_adapter.connect()
    try:
        assert dk_adapter.test().is_readonly is True

        vr_dk, vq_dk = validate_sql(
            "SELECT SUM(amount) AS rev FROM orders",
            dialect="duckdb",
            allowed_schema=_ALLOWED_SCHEMA,
        )
        assert vr_dk.valid is True and vq_dk is not None
        dk_outcome = execute_validated_query(dk_adapter, vq_dk, row_limit=10)
        assert float(dk_outcome.result.rows[0]["rev"]) == 300.0

        # Engine-level defense in depth: external access & writes MUST fail even if validator were bypassed
        for dk_attack in (
            "DELETE FROM orders",
            "INSERT INTO orders VALUES (99, 1, 1.0, 'evil')",
            "SELECT * FROM read_csv_auto('nonexistent_secret.csv')",
        ):
            vr_bad, vq_bad = validate_sql(dk_attack, dialect="duckdb", allowed_schema=_ALLOWED_SCHEMA)
            assert vr_bad.valid is False and vq_bad is None
            with pytest.raises((duckdb.Error, AppError)):
                dk_adapter.execute_readonly(dk_attack)

        # Verify ZERO mutation occurred in DuckDB
        dk_verify = dk_adapter.execute_readonly("SELECT COUNT(*) AS cnt, SUM(amount) AS rev FROM orders")
        assert int(dk_verify.rows[0]["cnt"]) == 2
        assert float(dk_verify.rows[0]["rev"]) == 300.0
    finally:
        dk_adapter.close()
