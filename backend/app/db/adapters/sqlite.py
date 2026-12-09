"""SQLite read-only target database adapter (used for local dev & benchmarks)."""

import time
from typing import Any, Literal

from sqlalchemy import create_engine, event, inspect, text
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


class SqliteAdapter(DataAdapter):
    """Read-only SQLite adapter enforcing PRAGMA query_only = ON."""

    def __init__(self, dsn: str, timeout_s: int = 10, readonly_mode: bool = True) -> None:
        """Initialize adapter with a SQLite SQLAlchemy URL."""
        self._dsn = dsn
        self._timeout_s = timeout_s
        self._readonly_mode = readonly_mode
        self._engine: Engine | None = None

    def connect(self) -> None:
        """Create SQLAlchemy engine with PRAGMA query_only enforced on every connection."""
        if self._engine is None:
            engine = create_engine(
                self._dsn,
                connect_args={
                    "check_same_thread": False,
                    "timeout": float(self._timeout_s),
                },
            )

            @event.listens_for(engine, "connect")
            def _on_connect(dbapi_conn: Any, _record: Any) -> None:
                cursor = dbapi_conn.cursor()
                if self._readonly_mode:
                    cursor.execute("PRAGMA query_only = ON")
                else:
                    cursor.execute("PRAGMA query_only = OFF")
                cursor.close()

            self._engine = engine

    def _require_engine(self) -> Engine:
        """Return initialized engine, connecting if needed."""
        if self._engine is None:
            self.connect()
        assert self._engine is not None
        return self._engine

    def test(self) -> ReadOnlyCheckResult:
        """Verify SQLite connectivity and confirm PRAGMA query_only is ON."""
        try:
            engine = self._require_engine()
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
                query_only = int(conn.execute(text("PRAGMA query_only")).scalar() or 0)
            if query_only != 1:
                return ReadOnlyCheckResult(
                    is_readonly=False,
                    reason="SQLite connection does not have PRAGMA query_only = ON.",
                )
            return ReadOnlyCheckResult(
                is_readonly=True,
                reason="Verified SQLite connection with PRAGMA query_only = ON.",
            )
        except (SQLAlchemyError, OSError) as exc:
            return ReadOnlyCheckResult(
                is_readonly=False,
                reason=f"Connection failed: {type(exc).__name__}",
            )

    def get_schema(self) -> list[TableInfo]:
        """Inspect SQLite tables, columns, and primary keys."""
        engine = self._require_engine()
        inspector = inspect(engine)
        tables: list[TableInfo] = []
        for table_name in sorted(inspector.get_table_names()):
            pk_cols = set(
                inspector.get_pk_constraint(table_name).get("constrained_columns", [])
            )
            cols = [
                ColumnInfo(
                    name=col["name"],
                    data_type=str(col["type"]),
                    nullable=bool(col.get("nullable", True)),
                    is_primary_key=col["name"] in pk_cols,
                )
                for col in inspector.get_columns(table_name)
            ]
            tables.append(TableInfo(name=table_name, schema_name="main", columns=cols))
        return tables

    def get_relationships(self) -> list[RelationshipInfo]:
        """Inspect enforced foreign keys in SQLite."""
        engine = self._require_engine()
        inspector = inspect(engine)
        rels: list[RelationshipInfo] = []
        for table_name in sorted(inspector.get_table_names()):
            for fk in inspector.get_foreign_keys(table_name):
                referred_table = fk.get("referred_table")
                constrained = fk.get("constrained_columns") or []
                referred_cols = fk.get("referred_columns") or []
                if not referred_table:
                    continue
                for src_col, dst_col in zip(constrained, referred_cols, strict=False):
                    rels.append(
                        RelationshipInfo(
                            from_table=table_name,
                            from_column=src_col,
                            to_table=referred_table,
                            to_column=dst_col,
                            origin="enforced",
                        )
                    )
        return rels

    def get_sample_data(self, table_name: str, limit: int = 5) -> QueryResult:
        """Fetch up to `limit` sample rows from an allow-listed table."""
        engine = self._require_engine()
        known_tables = {t.name for t in self.get_schema()}
        if table_name not in known_tables:
            raise AppError(
                code="TABLE_NOT_FOUND",
                message=f"Table '{table_name}' does not exist in schema.",
                status_code=404,
            )
        safe_limit = max(1, min(limit, 20))
        quoted = engine.dialect.identifier_preparer.quote_identifier(table_name)
        return self.execute_readonly(
            f"SELECT * FROM {quoted} LIMIT {safe_limit}",
            timeout_s=self._timeout_s,
            max_rows=safe_limit,
        )

    def execute_readonly(
        self,
        sql: str,
        timeout_s: int = 10,
        max_rows: int = 1000,
    ) -> QueryResult:
        """Execute validated SQL with PRAGMA query_only = ON and row cap."""
        del timeout_s
        engine = self._require_engine()
        started = time.perf_counter()
        with engine.connect() as conn:
            conn.execute(text("PRAGMA query_only = ON"))
            result = conn.execute(text(sql))
            columns = list(result.keys())
            fetched = result.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            rows: list[dict[str, Any]] = [
                dict(zip(columns, row, strict=False))
                for row in fetched[:max_rows]
            ]
            return QueryResult(
                columns=columns,
                rows=rows,
                truncated=truncated,
                execution_ms=round((time.perf_counter() - started) * 1000, 2),
            )

    def get_dialect(self) -> Literal["postgresql", "sqlite"]:
        """Return 'sqlite'."""
        return "sqlite"

    def close(self) -> None:
        """Dispose SQLite engine."""
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
