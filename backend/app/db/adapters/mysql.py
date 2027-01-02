"""MySQL read-only target database adapter with privilege verification and execution timeouts."""

from __future__ import annotations

import contextlib
import re
import time
from typing import Any, Literal

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import AppError
from app.db.adapters.base import (
    ColumnInfo,
    DataAdapter,
    QueryResult,
    ReadOnlyCheckResult,
    RelationshipInfo,
    TableInfo,
)

_MYSQL_FORBIDDEN_GRANTS: tuple[str, ...] = (
    "ALL PRIVILEGES",
    "SUPER",
    "GRANT OPTION",
    "FILE",
    "SHUTDOWN",
    "PROCESS",
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "TRIGGER",
    "INDEX",
    "REFERENCES",
)

_GRANT_PRIVS_RE = re.compile(r"^\s*GRANT\s+(.+?)\s+ON\s+", re.IGNORECASE)


def _normalize_mysql_dsn(dsn: str) -> str:
    """Normalize `mysql://` DSNs to use the installed `pymysql` SQLAlchemy driver."""
    cleaned = dsn.strip()
    if cleaned.startswith("mysql://"):
        return "mysql+pymysql://" + cleaned[len("mysql://") :]
    return cleaned


def evaluate_mysql_privileges(grant_statements: list[str]) -> ReadOnlyCheckResult:
    """Verify MySQL `SHOW GRANTS FOR CURRENT_USER()` contains no write or admin privileges."""
    if not grant_statements:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason="Could not verify MySQL role grants (empty SHOW GRANTS response).",
        )

    detected_forbidden: list[str] = []
    for stmt in grant_statements:
        match = _GRANT_PRIVS_RE.match(stmt)
        priv_section = (match.group(1) if match else stmt).upper()
        # Strip `WITH GRANT OPTION` check separately on full statement
        full_upper = stmt.upper()
        if "WITH GRANT OPTION" in full_upper and "GRANT OPTION" not in detected_forbidden:
            detected_forbidden.append("GRANT OPTION")
        tokens = {tok.strip() for tok in priv_section.split(",")}
        for bad in _MYSQL_FORBIDDEN_GRANTS:
            if bad in tokens and bad not in detected_forbidden:
                detected_forbidden.append(bad)

    if detected_forbidden:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason=(
                "MySQL role holds write or administrative privileges: "
                + ", ".join(detected_forbidden)
                + ". A read-only SELECT/USAGE role is required."
            ),
        )
    return ReadOnlyCheckResult(
        is_readonly=True,
        reason="Verified least-privilege read-only MySQL role (SELECT/USAGE only).",
    )


class MySQLAdapter(DataAdapter):
    """Pooled, read-only MySQL adapter enforcing READ ONLY transactions and timeouts."""

    def __init__(self, dsn: str, timeout_s: int = 10, schema: str | None = None) -> None:
        """Initialize MySQL adapter with a `mysql+pymysql://` DSN."""
        self._dsn = _normalize_mysql_dsn(dsn)
        self._timeout_s = max(1, int(timeout_s))
        self._schema = (schema or "").strip() or None
        self._engine: Engine | None = None

    def connect(self) -> None:
        """Create pooled SQLAlchemy engine for MySQL."""
        if self._engine is None:
            self._engine = create_engine(
                self._dsn,
                pool_size=5,
                max_overflow=5,
                pool_pre_ping=True,
                connect_args={
                    "connect_timeout": min(self._timeout_s, 10),
                    "read_timeout": max(self._timeout_s, 5),
                    "write_timeout": max(self._timeout_s, 5),
                },
            )

    def _require_engine(self) -> Engine:
        """Return initialized SQLAlchemy engine."""
        if self._engine is None:
            self.connect()
        assert self._engine is not None
        return self._engine

    def test(self) -> ReadOnlyCheckResult:
        """Verify MySQL connectivity and confirm role grants are strictly read-only."""
        try:
            engine = self._require_engine()
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
                grant_rows = conn.execute(text("SHOW GRANTS FOR CURRENT_USER()")).fetchall()
            grants = [str(row[0]) for row in grant_rows if row]
            return evaluate_mysql_privileges(grants)
        except (SQLAlchemyError, OSError) as exc:
            return ReadOnlyCheckResult(
                is_readonly=False,
                reason=f"Connection failed: {type(exc).__name__}",
            )

    def get_schema(self) -> list[TableInfo]:
        """Inspect MySQL tables, columns, and primary keys."""
        engine = self._require_engine()
        inspector = inspect(engine)
        target_schema = self._schema or inspector.default_schema_name or "main"
        tables: list[TableInfo] = []
        for table_name in sorted(inspector.get_table_names(schema=self._schema)):
            pk_cols = set(
                inspector.get_pk_constraint(table_name, schema=self._schema).get(
                    "constrained_columns", []
                )
            )
            cols = [
                ColumnInfo(
                    name=col["name"],
                    data_type=str(col["type"]),
                    nullable=bool(col.get("nullable", True)),
                    is_primary_key=col["name"] in pk_cols,
                )
                for col in inspector.get_columns(table_name, schema=self._schema)
            ]
            tables.append(
                TableInfo(name=table_name, schema_name=str(target_schema), columns=cols)
            )
        return tables

    def get_relationships(self) -> list[RelationshipInfo]:
        """Inspect enforced foreign keys in MySQL."""
        engine = self._require_engine()
        inspector = inspect(engine)
        rels: list[RelationshipInfo] = []
        for table_name in sorted(inspector.get_table_names(schema=self._schema)):
            for fk in inspector.get_foreign_keys(table_name, schema=self._schema):
                referred_table = fk.get("referred_table")
                constrained = fk.get("constrained_columns") or []
                referred_cols = fk.get("referred_columns") or []
                if not referred_table:
                    continue
                for s_col, d_col in zip(constrained, referred_cols, strict=False):
                    rels.append(
                        RelationshipInfo(
                            from_table=table_name,
                            from_column=s_col,
                            to_table=referred_table,
                            to_column=d_col,
                            origin="enforced",
                        )
                    )
        return rels

    def get_sample_data(self, table_name: str, limit: int = 5) -> QueryResult:
        """Fetch up to `limit` sample rows from an allow-listed MySQL table."""
        engine = self._require_engine()
        known_tables = {t.name for t in self.get_schema()}
        if table_name not in known_tables:
            raise AppError(
                code="TABLE_NOT_FOUND",
                message=f"Table '{table_name}' does not exist in MySQL schema.",
                status_code=404,
            )
        safe_limit = max(1, min(limit, 20))
        quoted = engine.dialect.identifier_preparer.quote_identifier(table_name)
        return self.execute_readonly(
            f"SELECT * FROM {quoted} LIMIT {safe_limit}",  # nosec B608 — table_name verified in known_tables
            timeout_s=self._timeout_s,
            max_rows=safe_limit,
        )

    def execute_readonly(
        self,
        sql: str,
        timeout_s: float = 10,
        max_rows: int = 1000,
    ) -> QueryResult:
        """Execute validated SQL inside a MySQL READ ONLY transaction with timeout and row cap."""
        effective_timeout = max(0.001, float(timeout_s))
        timeout_ms = max(1, int(effective_timeout * 1000))
        safe_max_rows = max(1, int(max_rows))
        engine = self._require_engine()
        started = time.perf_counter()
        deadline = time.monotonic() + effective_timeout

        with engine.connect() as conn:
            try:
                conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
                with contextlib.suppress(SQLAlchemyError):
                    conn.execute(text(f"SET SESSION MAX_EXECUTION_TIME = {timeout_ms}"))
                result = conn.execute(text(sql))
                columns = list(result.keys())
                fetched = result.fetchmany(safe_max_rows + 1)
                result.close()
                if time.monotonic() >= deadline:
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
            except SQLAlchemyError as exc:
                msg = str(exc).lower()
                if (
                    "max_execution_time" in msg
                    or "3024" in msg
                    or "1317" in msg
                    or "timed out" in msg
                    or time.monotonic() >= deadline
                ):
                    raise AppError(
                        code="QUERY_TIMEOUT",
                        message=f"Query exceeded {effective_timeout}s execution time limit.",
                        status_code=408,
                    ) from exc
                raise
            finally:
                conn.rollback()

    def get_dialect(self) -> Literal["postgresql", "sqlite", "duckdb", "mysql"]:
        """Return 'mysql'."""
        return "mysql"

    def close(self) -> None:
        """Dispose MySQL connection pool."""
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
