"""AST-level SQL validator, allow-lists, EXPLAIN cost guard, and post-execution sanity checks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from app.db.adapters.base import DataAdapter, QueryResult

SQLDialect = Literal["postgresql", "sqlite"]

_VALIDATOR_TOKEN = "trustsql-validated-v1"

_FORBIDDEN_AST_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.TruncateTable,
    exp.Grant,
    exp.Copy,
    exp.Command,
    exp.Set,
    exp.Pragma,
    exp.Use,
    exp.Lock,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
)

_BLOCKED_SYSTEM_NAMES: frozenset[str] = frozenset(
    {
        "pg_catalog",
        "information_schema",
        "pg_toast",
        "pg_temp",
        "pg_roles",
        "pg_user",
        "pg_shadow",
        "pg_authid",
        "pg_stat_activity",
        "sqlite_master",
        "sqlite_temp_master",
        "sqlite_schema",
        "sqlite_temp_schema",
    }
)

_DANGEROUS_FUNCTIONS: frozenset[str] = frozenset(
    {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_send_query",
        "query_to_xml",
        "copy",
        "inet_server_addr",
        "inet_client_addr",
        "load_extension",
        "randomblob",
        "zeroblob",
        "fts3_tokenizer",
        "edit",
    }
)

ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        # Aggregates
        "COUNT",
        "SUM",
        "AVG",
        "MIN",
        "MAX",
        "STDDEV",
        "STDDEV_POP",
        "STDDEV_SAMP",
        "VARIANCE",
        "VAR_POP",
        "VAR_SAMP",
        "MEDIAN",
        "PERCENTILE_CONT",
        "PERCENTILE_DISC",
        "STRING_AGG",
        "GROUP_CONCAT",
        "ARRAY_AGG",
        # String
        "LOWER",
        "UPPER",
        "TRIM",
        "LTRIM",
        "RTRIM",
        "LENGTH",
        "CHAR_LENGTH",
        "CHARACTER_LENGTH",
        "SUBSTR",
        "SUBSTRING",
        "CONCAT",
        "CONCAT_WS",
        "REPLACE",
        "LEFT",
        "RIGHT",
        "SPLIT_PART",
        "INSTR",
        "STRPOS",
        "INITCAP",
        "LPAD",
        "RPAD",
        # Math / numeric
        "ABS",
        "ROUND",
        "CEIL",
        "CEILING",
        "FLOOR",
        "MOD",
        "POWER",
        "POW",
        "SQRT",
        "SIGN",
        "TRUNC",
        "GREATEST",
        "LEAST",
        # Null handling & conditionals
        "COALESCE",
        "NULLIF",
        "IFNULL",
        "IF",
        "IIF",
        "CASE",
        "CAST",
        "TRY_CAST",
        # Date / time
        "DATE",
        "DATETIME",
        "TIME",
        "TIMESTAMP",
        "DATE_TRUNC",
        "TIMESTAMP_TRUNC",
        "TIME_TO_STR",
        "TS_OR_DS_TO_TIMESTAMP",
        "DATE_PART",
        "EXTRACT",
        "STRFTIME",
        "TIME_STR_TO_UNIX",
        "JULIANDAY",
        "CURRENT_DATE",
        "CURRENT_TIME",
        "CURRENT_TIMESTAMP",
        "NOW",
        "AGE",
        "TO_CHAR",
        "TO_DATE",
        "TO_TIMESTAMP",
        "YEAR",
        "MONTH",
        "DAY",
        "DATE_ADD",
        "DATE_SUB",
        "DATE_DIFF",
        "DATEDIFF",
        # Window functions
        "ROW_NUMBER",
        "RANK",
        "DENSE_RANK",
        "LAG",
        "LEAD",
        "FIRST_VALUE",
        "LAST_VALUE",
        "NTH_VALUE",
        "NTILE",
        # JSON (read-only extraction)
        "JSON_EXTRACT",
        "JSON_EXTRACT_SCALAR",
    }
)

_DATA_EXPECTATION_RE = re.compile(
    r"\b(top|highest|lowest|total|count|how many|average|avg|sum|list|show|revenue|orders|customers|products)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationResult:
    """Structured outcome of SQL AST, schema, safety, and cost validation."""

    valid: bool
    sql: str
    dialect: SQLDialect
    errors: list[str]
    warnings: list[str]
    tables_used: list[str]
    has_order_by: bool
    estimated_cost: float | None = None


@dataclass(frozen=True)
class ValidatedQuery:
    """Opaque validated SQL wrapper required by the executor."""

    sql: str
    dialect: SQLDialect
    tables_used: tuple[str, ...]
    has_order_by: bool
    estimated_cost: float | None
    warnings: tuple[str, ...]
    _validator_token: str = _VALIDATOR_TOKEN


def _to_sqlglot_dialect(dialect: SQLDialect) -> str:
    """Map TrustSQL dialect names to sqlglot dialect identifiers."""
    return "postgres" if dialect == "postgresql" else "sqlite"


def _compute_nesting_depth(node: exp.Expr, current: int = 0) -> int:
    """Return the maximum subquery/CTE nesting depth inside an AST."""
    is_nested = isinstance(node, (exp.Subquery, exp.CTE))
    next_depth = current + 1 if is_nested else current
    max_depth = next_depth
    for child in node.iter_expressions():
        child_depth = _compute_nesting_depth(child, next_depth)
        max_depth = max(max_depth, child_depth)
    return max_depth


def _extract_func_name(func_node: exp.Func) -> str:
    """Extract normalized uppercase SQL function name from a sqlglot Func node."""
    if isinstance(func_node, exp.Anonymous):
        return (func_node.name or "").strip().upper()
    sql_name = func_node.sql_name() if hasattr(func_node, "sql_name") else ""
    if not sql_name:
        sql_name = getattr(func_node, "name", "") or type(func_node).__name__
    return str(sql_name).strip().upper()


def _check_system_catalogs(tree: exp.Expr) -> list[str]:
    """Reject any reference to PostgreSQL or SQLite system catalogs."""
    errors: list[str] = []
    for table in tree.find_all(exp.Table):
        parts = [
            (table.catalog or "").strip().lower(),
            (table.db or "").strip().lower(),
            (table.name or "").strip().lower(),
        ]
        for part in parts:
            if not part:
                continue
            if part in _BLOCKED_SYSTEM_NAMES or part.startswith("pg_"):
                errors.append(f"System catalog access is blocked: '{part}'.")
    return errors


def _check_functions(tree: exp.Expr) -> list[str]:
    """Enforce the SQL function allow-list and block dangerous functions."""
    errors: list[str] = []
    for func_node in tree.find_all(exp.Func):
        fname = _extract_func_name(func_node)
        if not fname:
            errors.append("Unknown or unnamed SQL function is not allowed.")
            continue
        if fname.lower() in _DANGEROUS_FUNCTIONS:
            errors.append(f"Dangerous SQL function is blocked: '{fname}'.")
            continue
        if fname not in ALLOWED_FUNCTIONS:
            errors.append(f"SQL function '{fname}' is not in the allow-list.")
    return errors


def _check_joins(tree: exp.Expr, *, allow_cartesian_join: bool) -> list[str]:
    """Block cartesian / cross joins without ON/USING conditions."""
    if allow_cartesian_join:
        return []
    errors: list[str] = []
    for join in tree.find_all(exp.Join):
        kind = (join.kind or "").strip().upper()
        side = (join.side or "").strip().upper()
        has_on = join.args.get("on") is not None
        has_using = bool(join.args.get("using"))
        if kind == "CROSS" or (not has_on and not has_using and side != "NATURAL"):
            errors.append("Cartesian or CROSS JOIN without ON/USING is blocked.")
    return errors


def _collect_cte_names(tree: exp.Expr) -> set[str]:
    """Collect all CTE names defined in WITH clauses."""
    return {
        (cte.alias_or_name or "").strip().lower()
        for cte in tree.find_all(exp.CTE)
        if (cte.alias_or_name or "").strip()
    }


def _check_schema_allowlist(
    tree: exp.Expr,
    allowed_schema: dict[str, set[str]],
) -> tuple[list[str], list[str]]:
    """Verify referenced tables and columns exist in the allow-listed schema."""
    normalized_schema: dict[str, set[str]] = {
        tbl.lower(): {col.lower() for col in cols}
        for tbl, cols in allowed_schema.items()
    }
    cte_names = _collect_cte_names(tree)
    errors: list[str] = []
    tables_used: list[str] = []
    alias_to_table: dict[str, str] = {}
    referenced_real_tables: set[str] = set()

    for table in tree.find_all(exp.Table):
        tbl_name = (table.name or "").strip().lower()
        if not tbl_name:
            continue
        if tbl_name in cte_names:
            alias = (table.alias_or_name or tbl_name).strip().lower()
            alias_to_table[alias] = tbl_name
            continue
        if tbl_name not in normalized_schema:
            errors.append(f"Table '{table.name}' is not in the allow-listed schema.")
            continue
        if tbl_name not in tables_used:
            tables_used.append(tbl_name)
        referenced_real_tables.add(tbl_name)
        alias = (table.alias_or_name or tbl_name).strip().lower()
        alias_to_table[alias] = tbl_name
        alias_to_table[tbl_name] = tbl_name

    # Collect SELECT output aliases so ORDER BY / GROUP BY alias references pass
    select_aliases: set[str] = set()
    for sel in tree.find_all(exp.Select):
        for proj in sel.expressions:
            if isinstance(proj, exp.Alias) and proj.alias:
                select_aliases.add(proj.alias.strip().lower())

    all_known_columns: set[str] = set()
    for tbl in referenced_real_tables:
        all_known_columns.update(normalized_schema[tbl])

    for col in tree.find_all(exp.Column):
        col_name = (col.name or "").strip().lower()
        if not col_name or col_name == "*":
            continue
        qualifier = (col.table or "").strip().lower()
        if qualifier:
            if qualifier in cte_names:
                continue
            target_tbl = alias_to_table.get(qualifier)
            if target_tbl is None:
                errors.append(f"Unknown table or alias '{col.table}' for column '{col.name}'.")
                continue
            if target_tbl in cte_names:
                continue
            if col_name not in normalized_schema.get(target_tbl, set()):
                errors.append(
                    f"Column '{col.name}' does not exist on table '{target_tbl}'."
                )
        else:
            if col_name in select_aliases:
                continue
            # If query only references CTEs and no real tables, allow unqualified CTE columns
            if not referenced_real_tables and cte_names:
                continue
            if col_name not in all_known_columns:
                errors.append(
                    f"Column '{col.name}' does not exist in any referenced schema table."
                )

    return errors, tables_used


def _extract_pg_total_cost(explain_rows: list[dict[str, Any]]) -> float | None:
    """Extract Total Cost from PostgreSQL EXPLAIN (FORMAT JSON) result rows."""
    if not explain_rows:
        return None
    first_val = next(iter(explain_rows[0].values()), None)
    if isinstance(first_val, str):
        parsed = json.loads(first_val)
    else:
        parsed = first_val
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        plan = parsed[0].get("Plan")
        if isinstance(plan, dict) and "Total Cost" in plan:
            return float(plan["Total Cost"])
    return None


def _check_postgres_explain_cost(
    sql: str,
    adapter: DataAdapter,
    cost_threshold: int,
) -> tuple[list[str], float | None]:
    """Run EXPLAIN (FORMAT JSON) on PostgreSQL and reject plans above cost_threshold."""
    try:
        res = adapter.execute_readonly(f"EXPLAIN (FORMAT JSON) {sql}", timeout_s=5, max_rows=5)
        total_cost = _extract_pg_total_cost(res.rows)
        if total_cost is not None and total_cost > float(cost_threshold):
            return [
                f"Estimated query cost {total_cost:.1f} exceeds limit {cost_threshold}."
            ], total_cost
        return [], total_cost
    except Exception as exc:  # noqa: BLE001
        return [f"EXPLAIN cost check failed: {exc}"], None


def validate_sql(
    sql: str,
    *,
    dialect: SQLDialect = "postgresql",
    allowed_schema: dict[str, set[str]] | None = None,
    adapter: DataAdapter | None = None,
    row_limit: int = 1000,
    cost_threshold: int = 100000,
    max_nesting_depth: int = 4,
    allow_recursive_cte: bool = False,
    allow_cartesian_join: bool = False,
) -> tuple[ValidationResult, ValidatedQuery | None]:
    """Validate SQL through AST, allow-lists, LIMIT enforcement, and dialect cost checks."""
    stripped = sql.strip()
    if not stripped:
        return (
            ValidationResult(
                valid=False,
                sql="",
                dialect=dialect,
                errors=["SQL query is empty."],
                warnings=[],
                tables_used=[],
                has_order_by=False,
            ),
            None,
        )

    sg_dialect = _to_sqlglot_dialect(dialect)
    try:
        statements = sqlglot.parse(stripped, read=sg_dialect)
    except (ParseError, TokenError) as exc:
        return (
            ValidationResult(
                valid=False,
                sql=stripped,
                dialect=dialect,
                errors=[f"SQL parse error: {exc}"],
                warnings=[],
                tables_used=[],
                has_order_by=False,
            ),
            None,
        )

    non_empty = [stmt for stmt in statements if stmt is not None]
    if len(non_empty) != 1:
        return (
            ValidationResult(
                valid=False,
                sql=stripped,
                dialect=dialect,
                errors=[f"Expected exactly 1 SQL statement, found {len(non_empty)}."],
                warnings=[],
                tables_used=[],
                has_order_by=False,
            ),
            None,
        )

    tree = non_empty[0]
    errors: list[str] = []
    warnings: list[str] = []

    # Rule 3: Root must be SELECT or UNION (WITH is attached to Select/Union)
    if not isinstance(tree, (exp.Select, exp.Union)):
        errors.append(f"Only SELECT queries are allowed (got {type(tree).__name__}).")

    # Walk full AST for any forbidden DDL/DML/Command nodes (including inside CTEs/subqueries)
    for forbidden_type in _FORBIDDEN_AST_NODES:
        if next(tree.find_all(forbidden_type), None) is not None:
            errors.append(f"Forbidden SQL operation detected: {forbidden_type.__name__}.")

    if isinstance(tree, exp.Select) and tree.args.get("into") is not None:
        errors.append("SELECT ... INTO is blocked.")

    # Recursive CTE guard
    if not allow_recursive_cte:
        for with_node in tree.find_all(exp.With):
            if with_node.args.get("recursive"):
                errors.append("Recursive CTEs (WITH RECURSIVE) are blocked.")

    # Nesting depth guard
    depth = _compute_nesting_depth(tree)
    if depth > max_nesting_depth:
        errors.append(f"Query nesting depth {depth} exceeds limit {max_nesting_depth}.")

    # System catalog, function allow-list, and cartesian join guards
    errors.extend(_check_system_catalogs(tree))
    errors.extend(_check_functions(tree))
    errors.extend(_check_joins(tree, allow_cartesian_join=allow_cartesian_join))

    # Schema allow-list check
    tables_used: list[str] = []
    if allowed_schema is not None:
        schema_errors, tables_used = _check_schema_allowlist(tree, allowed_schema)
        errors.extend(schema_errors)
    else:
        cte_names = _collect_cte_names(tree)
        for tbl in tree.find_all(exp.Table):
            tname = (tbl.name or "").strip().lower()
            if tname and tname not in cte_names and tname not in tables_used:
                tables_used.append(tname)

    has_order_by = tree.args.get("order") is not None

    if errors:
        return (
            ValidationResult(
                valid=False,
                sql=stripped,
                dialect=dialect,
                errors=errors,
                warnings=warnings,
                tables_used=tables_used,
                has_order_by=has_order_by,
            ),
            None,
        )

    # Rule 6: Enforce LIMIT — append if missing, clamp if over the row limit
    # (including non-numeric forms such as LIMIT ALL).
    if isinstance(tree, (exp.Select, exp.Union)):
        limit_node = tree.args.get("limit")
        if limit_node is None:
            tree = tree.limit(row_limit)
            warnings.append(f"Appended LIMIT {row_limit} for safety.")
        else:
            limit_expr = limit_node.expression if isinstance(limit_node, exp.Limit) else None
            limit_value: int | None = None
            if isinstance(limit_expr, exp.Literal) and not limit_expr.is_string:
                try:
                    limit_value = int(limit_expr.name)
                except ValueError:
                    limit_value = None
            if limit_value is None or limit_value > row_limit:
                tree = tree.limit(row_limit)
                warnings.append(f"Clamped LIMIT to {row_limit} for safety.")

    final_sql = tree.sql(dialect=sg_dialect)

    # Rule 7: Dialect-aware EXPLAIN cost check (PostgreSQL only; SQLite skipped)
    estimated_cost: float | None = None
    if dialect == "postgresql" and adapter is not None:
        cost_errors, estimated_cost = _check_postgres_explain_cost(
            final_sql, adapter, cost_threshold
        )
        if cost_errors:
            return (
                ValidationResult(
                    valid=False,
                    sql=final_sql,
                    dialect=dialect,
                    errors=cost_errors,
                    warnings=warnings,
                    tables_used=tables_used,
                    has_order_by=has_order_by,
                    estimated_cost=estimated_cost,
                ),
                None,
            )

    validated = ValidatedQuery(
        sql=final_sql,
        dialect=dialect,
        tables_used=tuple(tables_used),
        has_order_by=has_order_by,
        estimated_cost=estimated_cost,
        warnings=tuple(warnings),
    )
    return (
        ValidationResult(
            valid=True,
            sql=final_sql,
            dialect=dialect,
            errors=[],
            warnings=warnings,
            tables_used=tables_used,
            has_order_by=has_order_by,
            estimated_cost=estimated_cost,
        ),
        validated,
    )


def run_post_execution_sanity_checks(
    result: QueryResult,
    *,
    question: str = "",
    max_input_table_rows: int | None = None,
) -> list[str]:
    """Inspect executed query results for join explosions, all-NULL columns, empty sets, and duplicates."""
    flags: list[str] = []
    row_count = len(result.rows)

    if row_count == 0:
        if not question or _DATA_EXPECTATION_RE.search(question):
            flags.append("empty_result")
        return flags

    if (
        max_input_table_rows is not None
        and max_input_table_rows > 0
        and row_count > max_input_table_rows * 2
    ):
        flags.append("join_explosion")

    for col in result.columns:
        if all(row.get(col) is None for row in result.rows):
            flags.append(f"all_null_column:{col}")

    if row_count >= 5:
        seen = {
            tuple(repr(row.get(col)) for col in result.columns)
            for row in result.rows
        }
        if len(seen) < row_count * 0.5:
            flags.append("suspicious_duplicates")

    return flags
