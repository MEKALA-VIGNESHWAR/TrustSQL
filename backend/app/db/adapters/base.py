"""Abstract DataAdapter interface and schema/query data structures."""

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class ColumnInfo:
    """Column metadata discovered from a target database."""

    name: str
    data_type: str
    nullable: bool = True
    is_primary_key: bool = False


@dataclass(frozen=True)
class TableInfo:
    """Table metadata discovered from a target database."""

    name: str
    schema_name: str = "public"
    columns: list[ColumnInfo] = field(default_factory=list)


@dataclass(frozen=True)
class RelationshipInfo:
    """Foreign-key or inferred relationship between two tables."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    origin: Literal["enforced", "inferred"] = "enforced"


@dataclass(frozen=True)
class ReadOnlyCheckResult:
    """Result of verifying that a database role cannot perform writes."""

    is_readonly: bool
    reason: str


@dataclass(frozen=True)
class QueryResult:
    """Read-only SQL execution result."""

    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False
    execution_ms: float = 0.0


def compute_schema_hash(
    tables: list[TableInfo],
    relationships: list[RelationshipInfo],
) -> str:
    """Compute a deterministic SHA-256 hash of tables, columns, and relationships."""
    canonical = {
        "tables": [
            {
                "schema": t.schema_name,
                "name": t.name,
                "columns": [
                    {
                        "name": c.name,
                        "type": c.data_type,
                        "nullable": c.nullable,
                        "pk": c.is_primary_key,
                    }
                    for c in sorted(t.columns, key=lambda col: col.name)
                ],
            }
            for t in sorted(tables, key=lambda tbl: (tbl.schema_name, tbl.name))
        ],
        "relationships": [
            {
                "from": f"{r.from_table}.{r.from_column}",
                "to": f"{r.to_table}.{r.to_column}",
                "origin": r.origin,
            }
            for r in sorted(
                relationships,
                key=lambda rel: (rel.from_table, rel.from_column, rel.to_table, rel.to_column),
            )
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class DataAdapter(ABC):
    """Abstract interface implemented by PostgreSQL, SQLite, DuckDB, and MySQL adapters."""

    @abstractmethod
    def connect(self) -> None:
        """Initialize underlying connection pool or engine."""

    @abstractmethod
    def test(self) -> ReadOnlyCheckResult:
        """Verify connectivity AND confirm the connection cannot write data."""

    @abstractmethod
    def get_schema(self) -> list[TableInfo]:
        """Inspect tables, columns, and primary keys."""

    @abstractmethod
    def get_relationships(self) -> list[RelationshipInfo]:
        """Inspect enforced foreign keys."""

    @abstractmethod
    def get_sample_data(self, table_name: str, limit: int = 5) -> QueryResult:
        """Fetch up to `limit` sample rows from a discovered table safely."""

    @abstractmethod
    def execute_readonly(
        self,
        sql: str,
        timeout_s: float = 10,
        max_rows: int = 1000,
    ) -> QueryResult:
        """Execute validated SQL in a read-only transaction with timeout and row cap."""

    @abstractmethod
    def get_dialect(self) -> Literal["postgresql", "sqlite", "duckdb", "mysql"]:
        """Return the SQL dialect name for prompt & validator use."""

    @abstractmethod
    def close(self) -> None:
        """Dispose connection pool / close handles."""
