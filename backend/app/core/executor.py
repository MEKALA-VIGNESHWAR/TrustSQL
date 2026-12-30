"""Safe read-only SQL executor with deterministic result hashing and sanity checks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.core.errors import AppError
from app.core.validator import (
    _VALIDATOR_TOKEN,
    ValidatedQuery,
    run_post_execution_sanity_checks,
)
from app.db.adapters.base import DataAdapter, QueryResult


@dataclass(frozen=True)
class ExecutionOutcome:
    """Result of executing a validated SQL query with hash and sanity flags."""

    result: QueryResult
    result_hash: str
    sanity_flags: list[str]


def _normalize_cell(value: Any) -> Any:
    """Normalize a cell value for alias-independent, precision-stable hashing."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 4)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def compute_result_hash(
    result: QueryResult,
    *,
    preserve_row_order: bool = False,
) -> str:
    """Compute a deterministic SHA-256 hash of query results by column position.

    Ignores column aliases, rounds numerics to 4 decimal places, and sorts rows
    unless the query has an outer ORDER BY.
    """
    normalized_rows: list[list[Any]] = []
    for row in result.rows:
        positional = [_normalize_cell(row.get(col)) for col in result.columns]
        normalized_rows.append(positional)

    if not preserve_row_order:
        normalized_rows.sort(key=lambda r: json.dumps(r, sort_keys=True))

    payload = json.dumps(normalized_rows, separators=(",", ":"), sort_keys=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def execute_validated_query(
    adapter: DataAdapter,
    validated: ValidatedQuery,
    *,
    timeout_s: int = 10,
    row_limit: int = 1000,
    question: str = "",
    max_input_table_rows: int | None = None,
    max_response_bytes: int = 5 * 1024 * 1024,
) -> ExecutionOutcome:
    """Execute a query that has passed validate_sql, refusing any unvalidated input."""
    if (
        not isinstance(validated, ValidatedQuery)
        or validated._validator_token != _VALIDATOR_TOKEN
    ):
        raise AppError(
            code="UNVALIDATED_SQL",
            message="Refused to execute SQL that did not pass the validator.",
            status_code=400,
        )

    result = adapter.execute_readonly(
        validated.sql,
        timeout_s=timeout_s,
        max_rows=row_limit,
    )
    if max_response_bytes > 0 and result.rows:
        kept_rows: list[dict[str, Any]] = []
        used_bytes = 2
        byte_truncated = False
        for row in result.rows:
            row_size = len(json.dumps(row, default=str).encode("utf-8")) + 1
            if kept_rows and used_bytes + row_size > max_response_bytes:
                byte_truncated = True
                break
            kept_rows.append(row)
            used_bytes += row_size
        if byte_truncated:
            result = QueryResult(
                columns=result.columns,
                rows=kept_rows,
                truncated=True,
                execution_ms=result.execution_ms,
            )
    result_hash = compute_result_hash(
        result,
        preserve_row_order=validated.has_order_by,
    )
    sanity_flags = run_post_execution_sanity_checks(
        result,
        question=question,
        max_input_table_rows=max_input_table_rows,
    )
    return ExecutionOutcome(
        result=result,
        result_hash=result_hash,
        sanity_flags=sanity_flags,
    )
