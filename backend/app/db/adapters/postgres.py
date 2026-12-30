"""PostgreSQL read-only target database adapter."""

import re
import time
from typing import Any, Literal

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine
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

_WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER")

_SAFE_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")


def evaluate_postgres_privileges(
    *,
    is_superuser: bool,
    can_create_public: bool,
    write_priv_count: int,
    has_bypassrls: bool = False,
    has_admin_role_privs: bool = False,
    creatable_schemas: tuple[str, ...] = (),
) -> ReadOnlyCheckResult:
    """Evaluate harmless pg_catalog/has_*_privilege checks for effective read-only safety."""
    if is_superuser:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason="Database role has superuser privileges (direct or inherited); read-only role is required.",
        )
    if has_bypassrls:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason="Database role has BYPASSRLS privilege; least-privilege read-only role is required.",
        )
    if has_admin_role_privs:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason="Database role has CREATEDB or CREATEROLE privileges; least-privilege role is required.",
        )
    if can_create_public or creatable_schemas:
        schema_list = ", ".join(creatable_schemas) if creatable_schemas else "public"
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason=f"Database role has CREATE privilege on schema(s): {schema_list}.",
        )
    if write_priv_count > 0:
        return ReadOnlyCheckResult(
            is_readonly=False,
            reason="Database role holds effective write privileges (INSERT/UPDATE/DELETE/TRUNCATE/TRIGGER).",
        )
    return ReadOnlyCheckResult(
        is_readonly=True,
        reason="Verified least-privilege read-only role with no effective write or schema-create privileges.",
    )


class PostgresAdapter(DataAdapter):
    """Pooled, timeout-enforced PostgreSQL adapter."""

    def __init__(self, dsn: str, timeout_s: int = 10, schema: str = "public") -> None:
        """Initialize adapter with a PostgreSQL DSN and default statement timeout.

        ``schema`` restricts discovery and query execution to one schema
        (uploaded datasets use an isolated ``ds_<id>`` schema; empty means
        the default ``public`` schema).
        """
        self._dsn = dsn
        self._timeout_s = timeout_s
        safe_schema = (schema or "public").strip()
        self._schema = safe_schema if _SAFE_SCHEMA_RE.match(safe_schema) else "public"
        self._engine: Engine | None = None

    def connect(self) -> None:
        """Create SQLAlchemy connection pool for PostgreSQL."""
        if self._engine is None:
            self._engine = create_engine(
                self._dsn,
                pool_size=5,
                max_overflow=5,
                pool_pre_ping=True,
                connect_args={"connect_timeout": min(self._timeout_s, 10)},
            )

    def _require_engine(self) -> Engine:
        """Return initialized engine, connecting if needed."""
        if self._engine is None:
            self.connect()
        assert self._engine is not None
        return self._engine

    def test(self) -> ReadOnlyCheckResult:
        """Verify PostgreSQL connectivity and non-writable role privileges."""
        try:
            engine = self._require_engine()
            with engine.connect() as conn:
                return self._check_readonly_privileges(conn)
        except (SQLAlchemyError, OSError) as exc:
            return ReadOnlyCheckResult(
                is_readonly=False,
                reason=f"Connection failed: {type(exc).__name__}",
            )

    @staticmethod
    def _check_readonly_privileges(conn: Connection) -> ReadOnlyCheckResult:
        """Inspect effective role, inherited, PUBLIC, schema, and table privileges without writing."""
        role_row = conn.execute(
            text(
                "SELECT "
                "COALESCE(bool_or(r.rolsuper), true) AS is_super, "
                "COALESCE(bool_or(r.rolbypassrls), false) AS has_bypassrls, "
                "COALESCE(bool_or(r.rolcreatedb OR r.rolcreaterole), false) AS has_admin_privs "
                "FROM pg_roles r "
                "WHERE pg_has_role(current_user, r.oid, 'USAGE')"
            )
        ).first()
        is_super = bool(role_row[0]) if role_row else True
        has_bypassrls = bool(role_row[1]) if role_row else False
        has_admin_privs = bool(role_row[2]) if role_row else False

        creatable_rows = conn.execute(
            text(
                "SELECT n.nspname FROM pg_namespace n "
                "WHERE n.nspname NOT LIKE 'pg_%' "
                "AND n.nspname <> 'information_schema' "
                "AND has_schema_privilege(current_user, n.oid, 'CREATE') "
                "ORDER BY n.nspname"
            )
        ).scalars().all()
        creatable_schemas = tuple(str(s) for s in creatable_rows)

        write_priv_count = int(
            conn.execute(
                text(
                    "SELECT count(*) "
                    "FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname NOT LIKE 'pg_%' "
                    "AND n.nspname <> 'information_schema' "
                    "AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                    "AND ("
                    "  has_table_privilege(current_user, c.oid, 'INSERT') "
                    "  OR has_table_privilege(current_user, c.oid, 'UPDATE') "
                    "  OR has_table_privilege(current_user, c.oid, 'DELETE') "
                    "  OR has_table_privilege(current_user, c.oid, 'TRUNCATE') "
                    "  OR has_table_privilege(current_user, c.oid, 'TRIGGER')"
                    ")"
                )
            ).scalar()
            or 0
        )
        return evaluate_postgres_privileges(
            is_superuser=is_super,
            can_create_public="public" in creatable_schemas,
            write_priv_count=write_priv_count,
            has_bypassrls=has_bypassrls,
            has_admin_role_privs=has_admin_privs,
            creatable_schemas=creatable_schemas,
        )

    def get_schema(self) -> list[TableInfo]:
        """Inspect configured schema tables, columns, and primary keys."""
        engine = self._require_engine()
        inspector = inspect(engine)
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
            tables.append(TableInfo(name=table_name, schema_name=self._schema, columns=cols))
        return tables

    def get_relationships(self) -> list[RelationshipInfo]:
        """Inspect enforced foreign keys in the configured schema."""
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
        """Execute validated SQL inside a READ ONLY transaction with statement_timeout and isolated search_path."""
        engine = self._require_engine()
        timeout_ms = max(1, int(float(timeout_s) * 1000))
        safe_max_rows = max(1, int(max_rows))
        started = time.perf_counter()
        with engine.connect() as conn:
            conn.execute(text("BEGIN READ ONLY"))
            try:
                conn.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
                # Strict single-schema search_path (no ', public' fallback for ds_* schemas).
                conn.execute(text(f'SET LOCAL search_path = "{self._schema}"'))
                result = conn.execute(text(sql))
                columns = list(result.keys())
                fetched = result.fetchmany(safe_max_rows + 1)
                result.close()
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
                orig = getattr(exc, "orig", None)
                pgcode = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
                msg = str(exc).lower()
                if pgcode == "57014" or "statement timeout" in msg or "canceling statement" in msg:
                    raise AppError(
                        code="QUERY_TIMEOUT",
                        message=f"Query exceeded {timeout_s}s execution time limit.",
                        status_code=408,
                    ) from exc
                raise
            finally:
                conn.rollback()

    def get_dialect(self) -> Literal["postgresql", "sqlite"]:
        """Return 'postgresql'."""
        return "postgresql"

    def close(self) -> None:
        """Dispose connection pool."""
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
