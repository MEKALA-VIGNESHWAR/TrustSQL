"""DuckDB read-only analytical database adapter with query interruption and row limits."""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

import duckdb

from app.core.errors import AppError
from app.db.adapters.base import (
    ColumnInfo,
    DataAdapter,
    QueryResult,
    ReadOnlyCheckResult,
    RelationshipInfo,
    TableInfo,
)


def _parse_duckdb_path(dsn: str) -> str:
    """Resolve a `duckdb:///...` DSN or filesystem path into a local database path."""
    cleaned = dsn.strip()
    if cleaned.startswith("duckdb:///"):
        raw_path = cleaned[len("duckdb:///") :]
        # Handle Windows drive paths like /C:/path or C:/path
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return raw_path
    if cleaned.startswith("duckdb://"):
        return cleaned[len("duckdb://") :]
    return cleaned


class DuckDBAdapter(DataAdapter):
    """Read-only DuckDB adapter enforcing `read_only=True`, no external access, and timer interrupt."""

    def __init__(self, dsn: str, timeout_s: int = 10, readonly_mode: bool = True) -> None:
        """Initialize DuckDB adapter with a database file path or `duckdb:///...` URL."""
        self._dsn = dsn
        self._db_path = _parse_duckdb_path(dsn)
        self._timeout_s = timeout_s
        self._readonly_mode = readonly_mode
        self._closed = False

    def connect(self) -> None:
        """Validate target database file availability prior to opening connections."""
        self._closed = False
        if self._readonly_mode:
            if not self._db_path or self._db_path == ":memory:":
                raise AppError(
                    code="DUCKDB_INVALID_TARGET",
                    message="In-memory DuckDB databases cannot be registered as read-only sources.",
                    status_code=400,
                )
            if not Path(self._db_path).is_file():
                raise AppError(
                    code="DUCKDB_FILE_NOT_FOUND",
                    message="DuckDB database file was not found.",
                    status_code=400,
                )

    def _open_conn(self) -> duckdb.DuckDBPyConnection:
        """Open a fresh DuckDB connection locked to read-only mode with external file access off."""
        self.connect()
        conn = duckdb.connect(database=self._db_path, read_only=self._readonly_mode)
        if self._readonly_mode:
            conn.execute("SET enable_external_access = false")
        return conn

    def test(self) -> ReadOnlyCheckResult:
        """Verify DuckDB connectivity and confirm `access_mode` is `read_only`."""
        try:
            if not self._readonly_mode:
                return ReadOnlyCheckResult(
                    is_readonly=False,
                    reason="DuckDB connection is not configured with read_only=True.",
                )
            conn = self._open_conn()
            try:
                conn.execute("SELECT 1").fetchone()
                mode_row = conn.execute(
                    "SELECT LOWER(CAST(current_setting('access_mode') AS VARCHAR))"
                ).fetchone()
                ext_row = conn.execute(
                    "SELECT CAST(current_setting('enable_external_access') AS BOOLEAN)"
                ).fetchone()
            finally:
                conn.close()

            mode_val = str(mode_row[0]) if mode_row else ""
            ext_enabled = bool(ext_row[0]) if ext_row else True
            if mode_val != "read_only":
                return ReadOnlyCheckResult(
                    is_readonly=False,
                    reason=f"DuckDB access_mode is '{mode_val}', expected 'read_only'.",
                )
            if ext_enabled:
                return ReadOnlyCheckResult(
                    is_readonly=False,
                    reason="DuckDB enable_external_access must be false for read-only isolation.",
                )
            return ReadOnlyCheckResult(
                is_readonly=True,
                reason="Verified DuckDB read_only=True connection with external file access disabled.",
            )
        except Exception as exc:  # noqa: BLE001
            return ReadOnlyCheckResult(
                is_readonly=False,
                reason=f"Connection failed: {type(exc).__name__}: {exc}",
            )

    def get_schema(self) -> list[TableInfo]:
        """Inspect DuckDB user tables, columns, and primary keys."""
        conn = self._open_conn()
        try:
            pk_rows = conn.execute(
                "SELECT schema_name, table_name, constraint_column_names "
                "FROM duckdb_constraints() "
                "WHERE constraint_type = 'PRIMARY KEY'"
            ).fetchall()
            pk_map: dict[tuple[str, str], set[str]] = defaultdict(set)
            for sch, tbl, col_names in pk_rows:
                for cname in col_names or []:
                    pk_map[(str(sch), str(tbl))].add(str(cname))

            col_rows = conn.execute(
                "SELECT schema_name, table_name, column_name, data_type, is_nullable "
                "FROM duckdb_columns() "
                "WHERE internal = FALSE "
                "AND schema_name NOT IN ('information_schema', 'pg_catalog') "
                "ORDER BY schema_name, table_name, column_index"
            ).fetchall()
        finally:
            conn.close()

        grouped: dict[tuple[str, str], list[ColumnInfo]] = defaultdict(list)
        for sch, tbl, col_name, dtype, is_null in col_rows:
            key = (str(sch), str(tbl))
            grouped[key].append(
                ColumnInfo(
                    name=str(col_name),
                    data_type=str(dtype),
                    nullable=bool(is_null),
                    is_primary_key=str(col_name) in pk_map[key],
                )
            )

        return [
            TableInfo(name=tbl, schema_name=sch, columns=cols)
            for (sch, tbl), cols in sorted(grouped.items())
        ]

    def get_relationships(self) -> list[RelationshipInfo]:
        """Inspect enforced foreign keys from `duckdb_constraints()`."""
        conn = self._open_conn()
        try:
            fk_rows = conn.execute(
                "SELECT table_name, constraint_column_names, referenced_table, referenced_column_names "
                "FROM duckdb_constraints() "
                "WHERE constraint_type = 'FOREIGN KEY' "
                "ORDER BY table_name"
            ).fetchall()
        finally:
            conn.close()

        rels: list[RelationshipInfo] = []
        for tbl, src_cols, ref_tbl, ref_cols in fk_rows:
            if not ref_tbl:
                continue
            for s_col, d_col in zip(src_cols or [], ref_cols or [], strict=False):
                rels.append(
                    RelationshipInfo(
                        from_table=str(tbl),
                        from_column=str(s_col),
                        to_table=str(ref_tbl),
                        to_column=str(d_col),
                        origin="enforced",
                    )
                )
        return rels

    def get_sample_data(self, table_name: str, limit: int = 5) -> QueryResult:
        """Fetch up to `limit` sample rows from a discovered DuckDB table."""
        known_tables = {t.name for t in self.get_schema()}
        if table_name not in known_tables:
            raise AppError(
                code="TABLE_NOT_FOUND",
                message=f"Table '{table_name}' does not exist in DuckDB schema.",
                status_code=404,
            )
        safe_limit = max(1, min(limit, 20))
        escaped = table_name.replace('"', '""')
        return self.execute_readonly(
            f'SELECT * FROM "{escaped}" LIMIT {safe_limit}',  # nosec B608 — table_name verified in known_tables
            timeout_s=self._timeout_s,
            max_rows=safe_limit,
        )

    def execute_readonly(
        self,
        sql: str,
        timeout_s: float = 10,
        max_rows: int = 1000,
    ) -> QueryResult:
        """Execute validated SQL with DuckDB read-only enforcement, timer interrupt, and row cap."""
        effective_timeout = max(0.001, float(timeout_s))
        safe_max_rows = max(1, int(max_rows))
        conn = self._open_conn()
        started = time.perf_counter()
        deadline = time.monotonic() + effective_timeout
        timed_out = threading.Event()

        def _interrupt_query() -> None:
            timed_out.set()
            try:
                conn.interrupt()
            except Exception:  # noqa: BLE001
                return

        timer = threading.Timer(effective_timeout, _interrupt_query)
        timer.daemon = True
        timer.start()
        try:
            cursor = conn.execute(sql)
            desc = cursor.description or []
            columns = [str(col[0]) for col in desc]
            fetched = cursor.fetchmany(safe_max_rows + 1)
            if timed_out.is_set() or time.monotonic() >= deadline:
                raise AppError(
                    code="QUERY_TIMEOUT",
                    message=f"Query exceeded {effective_timeout}s execution time limit.",
                    status_code=408,
                )
            truncated = len(fetched) > safe_max_rows
            rows: list[dict[str, Any]] = [
                dict(zip(columns, row, strict=False))
                for row in fetched[:safe_max_rows]
            ]
            return QueryResult(
                columns=columns,
                rows=rows,
                truncated=truncated,
                execution_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        except duckdb.InterruptException as exc:
            raise AppError(
                code="QUERY_TIMEOUT",
                message=f"Query exceeded {effective_timeout}s execution time limit.",
                status_code=408,
            ) from exc
        except duckdb.Error as exc:
            if timed_out.is_set() or "interrupt" in str(exc).lower() or time.monotonic() >= deadline:
                raise AppError(
                    code="QUERY_TIMEOUT",
                    message=f"Query exceeded {effective_timeout}s execution time limit.",
                    status_code=408,
                ) from exc
            raise
        finally:
            timer.cancel()
            conn.close()

    def get_dialect(self) -> Literal["postgresql", "sqlite", "duckdb", "mysql"]:
        """Return 'duckdb'."""
        return "duckdb"

    def close(self) -> None:
        """Mark adapter closed (connections are scoped per operation)."""
        self._closed = True
