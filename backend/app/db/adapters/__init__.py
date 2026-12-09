"""Data source adapter package."""

from app.db.adapters.base import (
    ColumnInfo,
    DataAdapter,
    QueryResult,
    ReadOnlyCheckResult,
    RelationshipInfo,
    TableInfo,
    compute_schema_hash,
)

__all__ = [
    "ColumnInfo",
    "DataAdapter",
    "QueryResult",
    "ReadOnlyCheckResult",
    "RelationshipInfo",
    "TableInfo",
    "compute_schema_hash",
]
