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

SQLDialect = Literal["postgresql", "sqlite", "duckdb", "mysql"]


def normalize_dialect(raw: str) -> SQLDialect:
    """Normalize an adapter or source dialect string into a supported SQLDialect."""
    low = (raw or "").strip().lower()
    if low == "sqlite":
        return "sqlite"
    if low == "duckdb":
        return "duckdb"
    if low in ("mysql", "mariadb"):
        return "mysql"
    return "postgresql"


def default_schema_for_dialect(dialect: SQLDialect, override: str | None = None) -> str:
    """Return the default schema identifier for a SQLDialect."""
    if override and override.strip():
        return override.strip()
    if dialect in ("sqlite", "duckdb", "mysql"):
        return "main"
    return "public"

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
    exp.Revoke,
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
        "sqlite_sequence",
        "sqlite_stat1",
        "sqlite_stat2",
        "sqlite_stat3",
        "sqlite_stat4",
        "mysql",
        "performance_schema",
        "sys",
        "duckdb_secrets",
        "duckdb_settings",
        "duckdb_extensions",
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
        "read_csv",
        "read_csv_auto",
        "read_parquet",
        "read_json",
        "read_json_auto",
        "glob",
        "duckdb_secrets",
        "duckdb_settings",
        "sleep",
        "benchmark",
        "load_file",
        "get_lock",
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
        "EXISTS",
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


def to_sqlglot_dialect(dialect: str) -> str:
    """Map TrustSQL dialect names to sqlglot dialect identifiers."""
    low = (dialect or "").strip().lower()
    if low == "postgresql":
        return "postgres"
    if low == "duckdb":
        return "duckdb"
    if low in ("mysql", "mariadb"):
        return "mysql"
    return "sqlite"


def _to_sqlglot_dialect(dialect: SQLDialect) -> str:
    """Map TrustSQL SQLDialect literal to sqlglot dialect identifier."""
    return to_sqlglot_dialect(dialect)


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


@dataclass(frozen=True)
class _RelationCols:
    """Resolved column set and optional physical schema for a scope source."""

    cols: frozenset[str]
    physical_schema: str | None = None
    has_unknown_wildcard: bool = False


def _normalize_ast_ident(part: Any, dialect: SQLDialect) -> str:
    """Normalize an AST Identifier or string according to SQL dialect case-folding rules."""
    if part is None:
        return ""
    if isinstance(part, exp.Identifier):
        raw = (part.this or "").strip()
        if not raw:
            return ""
        if dialect == "postgresql" and part.quoted:
            return raw
        return raw.lower()
    raw_str = str(part).strip()
    if not raw_str:
        return ""
    return raw_str.lower()


def _normalize_schema_key_part(raw: str, dialect: SQLDialect) -> str:
    """Normalize a schema/table/column name from the allow-list dictionary."""
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1].replace('""', '"')
    return cleaned if dialect == "postgresql" else cleaned.lower()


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
            if part in _BLOCKED_SYSTEM_NAMES or part.startswith(("pg_", "sqlite_", "duckdb_")):
                errors.append(f"System catalog access is blocked: '{part}'.")
    return errors


def _check_functions(tree: exp.Expr) -> list[str]:
    """Enforce the SQL function allow-list and block dangerous functions."""
    errors: list[str] = []
    for func_node in tree.find_all(exp.Func):
        if isinstance(func_node, exp.Connector):
            continue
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


def _build_canonical_allowlist(
    allowed_schema: dict[str, set[str]],
    *,
    dialect: SQLDialect,
    default_schema: str | None,
    allowed_schemas: set[str] | None,
    allowed_catalog: str | None,
) -> tuple[
    dict[tuple[str, str], frozenset[str]],
    set[str],
    set[str],
    str | None,
    str,
]:
    """Canonicalize allow-listed tables into (schema, table) -> columns."""
    fallback_default = default_schema_for_dialect(dialect)
    norm_explicit_default: str | None = (
        _normalize_schema_key_part(default_schema, dialect)
        if default_schema is not None
        else None
    )
    unqualified_target_schema = (
        norm_explicit_default if norm_explicit_default else fallback_default
    )

    schema_table_cols: dict[tuple[str, str], frozenset[str]] = {}
    approved_catalogs: set[str] = set()
    if allowed_catalog is not None and allowed_catalog.strip():
        approved_catalogs.add(_normalize_schema_key_part(allowed_catalog, dialect))

    for raw_key, raw_cols in allowed_schema.items():
        parts = [p for p in raw_key.strip().split(".") if p.strip()]
        if not parts:
            continue
        if len(parts) == 3:
            cat_p = _normalize_schema_key_part(parts[0], dialect)
            sch_p = _normalize_schema_key_part(parts[1], dialect)
            tbl_p = _normalize_schema_key_part(parts[2], dialect)
            if cat_p:
                approved_catalogs.add(cat_p)
        elif len(parts) == 2:
            sch_p = _normalize_schema_key_part(parts[0], dialect)
            tbl_p = _normalize_schema_key_part(parts[1], dialect)
        else:
            sch_p = unqualified_target_schema
            tbl_p = _normalize_schema_key_part(parts[0], dialect)

        norm_cols = frozenset(_normalize_schema_key_part(c, dialect) for c in raw_cols if c.strip())
        schema_table_cols[(sch_p, tbl_p)] = norm_cols

    if allowed_schemas is not None:
        approved_schemas = {
            _normalize_schema_key_part(s, dialect)
            for s in allowed_schemas
            if s.strip()
        }
    else:
        approved_schemas = {sch for (sch, _tbl) in schema_table_cols}
        if norm_explicit_default:
            approved_schemas.add(norm_explicit_default)
        if not approved_schemas:
            approved_schemas.add(unqualified_target_schema)

    return (
        schema_table_cols,
        approved_schemas,
        approved_catalogs,
        norm_explicit_default,
        fallback_default,
    )


def _check_schema_allowlist(
    tree: exp.Expr,
    allowed_schema: dict[str, set[str]],
    *,
    dialect: SQLDialect = "postgresql",
    default_schema: str | None = None,
    allowed_schemas: set[str] | None = None,
    allowed_catalog: str | None = None,
    allow_recursive_cte: bool = False,
) -> tuple[list[str], list[str]]:
    """Verify catalog, schema, table, CTE, alias, join, and column references per scope."""
    (
        schema_table_cols,
        approved_schemas,
        approved_catalogs,
        norm_explicit_default,
        fallback_default,
    ) = _build_canonical_allowlist(
        allowed_schema,
        dialect=dialect,
        default_schema=default_schema,
        allowed_schemas=allowed_schemas,
        allowed_catalog=allowed_catalog,
    )

    errors: list[str] = []
    tables_used: list[str] = []
    multi_schema_mode = len(approved_schemas) > 1

    def _record_table_used(resolved_schema: str, resolved_table: str) -> None:
        label = (
            f"{resolved_schema}.{resolved_table}"
            if multi_schema_mode
            else resolved_table
        )
        if label not in tables_used:
            tables_used.append(label)

    def _resolve_physical_table(table: exp.Table) -> tuple[str, str, _RelationCols] | None:
        cat_ident = table.args.get("catalog")
        db_ident = table.args.get("db")
        tbl_ident = table.this

        cat_name = _normalize_ast_ident(cat_ident, dialect)
        db_name = _normalize_ast_ident(db_ident, dialect)
        tbl_name = _normalize_ast_ident(tbl_ident, dialect)
        if not tbl_name:
            return None

        if cat_name:
            if not approved_catalogs:
                errors.append(
                    f"Catalog-qualified table reference '{table.catalog}.{table.db or ''}.{table.name}' is not allowed."
                )
                return None
            if cat_name not in approved_catalogs:
                errors.append(
                    f"Catalog '{table.catalog}' is not in the approved catalog allow-list."
                )
                return None

        if db_name:
            if db_name not in approved_schemas:
                errors.append(
                    f"Schema '{table.db}' is not in the approved schema allow-list."
                )
                return None
            cols = schema_table_cols.get((db_name, tbl_name))
            if cols is None:
                errors.append(
                    f"Table '{table.db}.{table.name}' is not in the allow-listed schema."
                )
                return None
            _record_table_used(db_name, tbl_name)
            return db_name, tbl_name, _RelationCols(cols=cols, physical_schema=db_name)

        # Unqualified table reference: resolve strictly within approved default schema context
        matching_schemas = sorted(
            sch for sch in approved_schemas if (sch, tbl_name) in schema_table_cols
        )
        if norm_explicit_default is not None:
            if not norm_explicit_default:
                errors.append(
                    f"Unqualified table '{table.name}' requires an explicit schema qualifier."
                )
                return None
            cols = schema_table_cols.get((norm_explicit_default, tbl_name))
            if cols is None:
                errors.append(
                    f"Table '{table.name}' is not in the allow-listed schema '{norm_explicit_default}'."
                )
                return None
            _record_table_used(norm_explicit_default, tbl_name)
            return (
                norm_explicit_default,
                tbl_name,
                _RelationCols(cols=cols, physical_schema=norm_explicit_default),
            )

        if len(matching_schemas) > 1:
            errors.append(
                f"Ambiguous unqualified table reference '{table.name}' exists in multiple schemas ({', '.join(matching_schemas)})."
            )
            return None

        if len(approved_schemas) == 1:
            active_schema = next(iter(approved_schemas))
        elif fallback_default in approved_schemas:
            active_schema = fallback_default
        else:
            errors.append(
                f"Unqualified table '{table.name}' requires an explicit schema qualifier when multiple non-default schemas are configured."
            )
            return None

        cols = schema_table_cols.get((active_schema, tbl_name))
        if cols is None:
            errors.append(f"Table '{table.name}' is not in the allow-listed schema.")
            return None
        _record_table_used(active_schema, tbl_name)
        return (
            active_schema,
            tbl_name,
            _RelationCols(cols=cols, physical_schema=active_schema),
        )

    def _validate_column(
        col: exp.Column,
        *,
        local_sources: dict[str, _RelationCols],
        outer_scopes: list[dict[str, _RelationCols]],
        collapsed_join_cols: set[str],
        select_aliases: set[str],
        allow_select_aliases: bool,
    ) -> None:
        if isinstance(col.this, exp.Star):
            q_star = _normalize_ast_ident(col.args.get("table"), dialect)
            if q_star and q_star not in local_sources:
                errors.append(
                    f"Unknown table or alias '{col.table}' for wildcard '{col.table}.*'."
                )
            return

        col_name = _normalize_ast_ident(col.this, dialect)
        if not col_name or col_name == "*":
            return

        col_cat = _normalize_ast_ident(col.args.get("catalog"), dialect)
        if col_cat and col_cat not in approved_catalogs:
            errors.append(
                f"Catalog '{col.args.get('catalog')}' on column '{col.name}' is not allowed."
            )
            return

        qual_ident = col.args.get("table")
        qual_db_ident = col.args.get("db")
        qualifier = _normalize_ast_ident(qual_ident, dialect)
        qual_db = _normalize_ast_ident(qual_db_ident, dialect)

        if qualifier:
            target_rel: _RelationCols | None = local_sources.get(qualifier)
            if target_rel is None:
                for parent_scope in reversed(outer_scopes):
                    if qualifier in parent_scope:
                        target_rel = parent_scope[qualifier]
                        break
            if target_rel is None:
                errors.append(
                    f"Unknown table or alias '{col.table}' for column '{col.name}'."
                )
                return
            if qual_db and (
                target_rel.physical_schema is None or target_rel.physical_schema != qual_db
            ):
                errors.append(
                    f"Invalid schema qualifier '{qual_db}' on column '{col.table}.{col.name}'."
                )
                return
            if not target_rel.has_unknown_wildcard and col_name not in target_rel.cols:
                errors.append(
                    f"Column '{col.name}' does not exist on table or alias '{col.table}'."
                )
            return

        # Unqualified column reference
        if allow_select_aliases and col_name in select_aliases:
            return

        matching_local = [
            src_alias
            for src_alias, rel in local_sources.items()
            if col_name in rel.cols
        ]
        wildcard_local = any(rel.has_unknown_wildcard for rel in local_sources.values())

        if len(matching_local) > 1 and col_name not in collapsed_join_cols:
            errors.append(
                f"Ambiguous column reference '{col.name}' matches multiple sources ({', '.join(sorted(matching_local))})."
            )
            return
        if len(matching_local) >= 1 or wildcard_local:
            return

        # Correlated outer scope lookup
        for parent_scope in reversed(outer_scopes):
            matching_outer = [
                src_alias
                for src_alias, rel in parent_scope.items()
                if col_name in rel.cols
            ]
            wildcard_outer = any(rel.has_unknown_wildcard for rel in parent_scope.values())
            if len(matching_outer) > 1:
                errors.append(
                    f"Ambiguous correlated column reference '{col.name}'."
                )
                return
            if len(matching_outer) == 1 or wildcard_outer:
                return

        if local_sources or outer_scopes:
            errors.append(
                f"Column '{col.name}' does not exist in any referenced schema table."
            )
        else:
            errors.append(
                f"Column '{col.name}' cannot be referenced without a FROM clause."
            )

    def _resolve_query_node(
        node: exp.Expr,
        outer_ctes: dict[str, _RelationCols],
        outer_scopes: list[dict[str, _RelationCols]],
    ) -> _RelationCols:
        current_ctes = dict(outer_ctes)
        with_node = node.args.get("with_")
        if isinstance(with_node, exp.With):
            is_recursive = bool(with_node.args.get("recursive"))
            seen_ctes_in_clause: set[str] = set()
            for cte in with_node.expressions:
                if not isinstance(cte, exp.CTE):
                    continue
                cte_alias = cte.args.get("alias")
                cte_ident = (
                    cte_alias.this
                    if isinstance(cte_alias, exp.TableAlias) and cte_alias.this is not None
                    else cte.alias_or_name
                )
                cte_name = _normalize_ast_ident(cte_ident, dialect)
                if not cte_name:
                    continue
                if cte_name in seen_ctes_in_clause:
                    errors.append(f"Duplicate CTE name '{cte.alias_or_name}'.")
                seen_ctes_in_clause.add(cte_name)

                explicit_cte_cols: frozenset[str] | None = None
                if isinstance(cte_alias, exp.TableAlias) and cte_alias.columns:
                    explicit_cte_cols = frozenset(
                        _normalize_ast_ident(c_id, dialect)
                        for c_id in cte_alias.columns
                        if _normalize_ast_ident(c_id, dialect)
                    )

                if is_recursive and allow_recursive_cte and isinstance(cte.this, exp.Union):
                    base_cols = _resolve_query_node(cte.this.left, current_ctes, outer_scopes)
                    seeded = (
                        _RelationCols(cols=explicit_cte_cols)
                        if explicit_cte_cols is not None
                        else base_cols
                    )
                    current_ctes[cte_name] = seeded
                    _resolve_query_node(cte.this.right, current_ctes, outer_scopes)
                    cte_cols = seeded
                else:
                    if is_recursive and allow_recursive_cte:
                        current_ctes[cte_name] = _RelationCols(
                            cols=explicit_cte_cols or frozenset(),
                            has_unknown_wildcard=explicit_cte_cols is None,
                        )
                    resolved_body = _resolve_query_node(cte.this, current_ctes, outer_scopes)
                    cte_cols = (
                        _RelationCols(cols=explicit_cte_cols)
                        if explicit_cte_cols is not None
                        else resolved_body
                    )
                current_ctes[cte_name] = cte_cols

        if isinstance(node, exp.Subquery):
            inner_rel = _resolve_query_node(node.this, current_ctes, outer_scopes)
            return inner_rel

        if isinstance(node, exp.Union):
            left_rel = _resolve_query_node(node.left, current_ctes, outer_scopes)
            _resolve_query_node(node.right, current_ctes, outer_scopes)
            union_order = node.args.get("order")
            if isinstance(union_order, exp.Order):
                union_source = {"__union": left_rel}
                for col in union_order.find_all(exp.Column):
                    _validate_column(
                        col,
                        local_sources=union_source,
                        outer_scopes=outer_scopes,
                        collapsed_join_cols=set(),
                        select_aliases=set(left_rel.cols),
                        allow_select_aliases=True,
                    )
            return left_rel

        if not isinstance(node, exp.Select):
            return _RelationCols(cols=frozenset(), has_unknown_wildcard=True)

        local_sources: dict[str, _RelationCols] = {}
        collapsed_join_cols: set[str] = set()

        def _register_source(src_expr: exp.Expr, join_node: exp.Join | None = None) -> None:
            prior_cols: set[str] = set()
            prior_wildcard = False
            for existing_rel in local_sources.values():
                prior_cols.update(existing_rel.cols)
                if existing_rel.has_unknown_wildcard:
                    prior_wildcard = True

            rel_cols: _RelationCols | None = None
            exposed_name = ""

            if isinstance(src_expr, exp.Table):
                has_cat = bool(_normalize_ast_ident(src_expr.args.get("catalog"), dialect))
                has_db = bool(_normalize_ast_ident(src_expr.args.get("db"), dialect))
                t_name = _normalize_ast_ident(src_expr.this, dialect)
                tbl_alias = src_expr.args.get("alias")
                has_explicit_alias = (
                    isinstance(tbl_alias, exp.TableAlias) and tbl_alias.this is not None
                )
                exposed_name = (
                    _normalize_ast_ident(tbl_alias.this, dialect)
                    if isinstance(tbl_alias, exp.TableAlias) and tbl_alias.this is not None
                    else t_name
                )

                # A table reference resolves to a CTE ONLY when completely unqualified
                if not has_cat and not has_db and t_name in current_ctes:
                    cte_rel = current_ctes[t_name]
                    if isinstance(tbl_alias, exp.TableAlias) and tbl_alias.columns:
                        rel_cols = _RelationCols(
                            cols=frozenset(
                                _normalize_ast_ident(c_id, dialect)
                                for c_id in tbl_alias.columns
                                if _normalize_ast_ident(c_id, dialect)
                            )
                        )
                    else:
                        rel_cols = cte_rel
                else:
                    phys = _resolve_physical_table(src_expr)
                    if phys is not None:
                        phys_schema, _phys_tbl, phys_rel = phys
                        # Once explicitly aliased, schema.table.col is no longer valid under the alias
                        rel_cols = _RelationCols(
                            cols=phys_rel.cols,
                            physical_schema=None if has_explicit_alias else phys_schema,
                        )
            elif isinstance(src_expr, exp.Subquery):
                sub_rel = _resolve_query_node(src_expr.this, current_ctes, outer_scopes)
                sub_alias = src_expr.args.get("alias")
                if isinstance(sub_alias, exp.TableAlias) and sub_alias.this is not None:
                    exposed_name = _normalize_ast_ident(sub_alias.this, dialect)
                    if sub_alias.columns:
                        sub_rel = _RelationCols(
                            cols=frozenset(
                                _normalize_ast_ident(c_id, dialect)
                                for c_id in sub_alias.columns
                                if _normalize_ast_ident(c_id, dialect)
                            )
                        )
                else:
                    exposed_name = f"__subquery_{len(local_sources)}"
                rel_cols = sub_rel
            else:
                for nested_tbl in src_expr.find_all(exp.Table):
                    _register_source(nested_tbl)
                return

            if not exposed_name:
                return
            if exposed_name in local_sources:
                errors.append(
                    f"Duplicate or ambiguous table/alias '{src_expr.alias_or_name}' in FROM/JOIN clause."
                )
                return
            if rel_cols is None:
                return

            if join_node is not None:
                using_list = join_node.args.get("using")
                if using_list:
                    for u_ident in using_list:
                        u_col = _normalize_ast_ident(u_ident, dialect)
                        if not u_col:
                            continue
                        in_left = prior_wildcard or (u_col in prior_cols)
                        in_right = rel_cols.has_unknown_wildcard or (u_col in rel_cols.cols)
                        if not in_left or not in_right:
                            errors.append(
                                f"JOIN USING column '{u_col}' does not exist on both joined relations."
                            )
                        else:
                            collapsed_join_cols.add(u_col)
                elif (join_node.side or "").strip().upper() == "NATURAL":
                    collapsed_join_cols.update(prior_cols & set(rel_cols.cols))

            local_sources[exposed_name] = rel_cols

        from_clause = node.args.get("from_")
        if isinstance(from_clause, exp.From) and from_clause.this is not None:
            _register_source(from_clause.this)
        for join_node in node.args.get("joins") or []:
            if isinstance(join_node, exp.Join) and join_node.this is not None:
                _register_source(join_node.this, join_node=join_node)

        select_aliases: set[str] = set()
        projected_cols: set[str] = set()
        proj_unknown = False

        for proj in node.expressions:
            if isinstance(proj, exp.Star):
                for rel in local_sources.values():
                    projected_cols.update(rel.cols)
                    if rel.has_unknown_wildcard:
                        proj_unknown = True
            elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
                q_star = _normalize_ast_ident(proj.args.get("table"), dialect)
                if q_star in local_sources:
                    projected_cols.update(local_sources[q_star].cols)
                    if local_sources[q_star].has_unknown_wildcard:
                        proj_unknown = True
                else:
                    errors.append(
                        f"Unknown table or alias '{proj.table}' for wildcard '{proj.table}.*'."
                    )
            elif isinstance(proj, exp.Alias):
                al_name = _normalize_ast_ident(proj.args.get("alias"), dialect)
                if al_name:
                    select_aliases.add(al_name)
                    projected_cols.add(al_name)
            elif isinstance(proj, exp.Column):
                c_name = _normalize_ast_ident(proj.this, dialect)
                if c_name:
                    projected_cols.add(c_name)
            else:
                proj_unknown = True

        nested_outer_scopes = [*outer_scopes, local_sources]

        def _walk_expr(expr: exp.Expr | None, *, allow_select_aliases: bool) -> None:
            if expr is None:
                return
            if isinstance(expr, exp.Subquery):
                _resolve_query_node(expr.this, current_ctes, nested_outer_scopes)
                return
            if isinstance(expr, (exp.Select, exp.Union)):
                _resolve_query_node(expr, current_ctes, nested_outer_scopes)
                return
            if isinstance(expr, exp.Column):
                _validate_column(
                    expr,
                    local_sources=local_sources,
                    outer_scopes=outer_scopes,
                    collapsed_join_cols=collapsed_join_cols,
                    select_aliases=select_aliases,
                    allow_select_aliases=allow_select_aliases,
                )
                return
            for child in expr.iter_expressions():
                _walk_expr(child, allow_select_aliases=allow_select_aliases)

        for proj in node.expressions:
            target_expr = proj.this if isinstance(proj, exp.Alias) else proj
            _walk_expr(target_expr, allow_select_aliases=False)

        for join_node in node.args.get("joins") or []:
            if isinstance(join_node, exp.Join):
                on_expr = join_node.args.get("on")
                if isinstance(on_expr, exp.Expr):
                    _walk_expr(on_expr, allow_select_aliases=False)

        where_clause = node.args.get("where")
        if isinstance(where_clause, exp.Expr):
            _walk_expr(where_clause, allow_select_aliases=False)

        for alias_clause_key in ("group", "having", "order", "qualify"):
            clause_expr = node.args.get(alias_clause_key)
            if isinstance(clause_expr, exp.Expr):
                _walk_expr(clause_expr, allow_select_aliases=True)

        for win_expr in node.args.get("windows") or []:
            if isinstance(win_expr, exp.Expr):
                _walk_expr(win_expr, allow_select_aliases=False)

        return _RelationCols(
            cols=frozenset(projected_cols),
            has_unknown_wildcard=proj_unknown,
        )

    _resolve_query_node(tree, {}, [])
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
    default_schema: str | None = None,
    allowed_schemas: set[str] | None = None,
    allowed_catalog: str | None = None,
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

    if (
        (isinstance(tree, exp.Select) and tree.args.get("into") is not None)
        or next(tree.find_all(exp.Into), None) is not None
    ):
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
        schema_errors, tables_used = _check_schema_allowlist(
            tree,
            allowed_schema,
            dialect=dialect,
            default_schema=default_schema,
            allowed_schemas=allowed_schemas,
            allowed_catalog=allowed_catalog,
            allow_recursive_cte=allow_recursive_cte,
        )
        errors.extend(schema_errors)
    else:
        cte_names = _collect_cte_names(tree)
        for tbl in tree.find_all(exp.Table):
            has_qual = bool((tbl.db or "").strip() or (tbl.catalog or "").strip())
            tname = (tbl.name or "").strip().lower()
            if tname and (has_qual or tname not in cte_names):
                label = f"{tbl.db.strip().lower()}.{tname}" if (tbl.db or "").strip() else tname
                if label not in tables_used:
                    tables_used.append(label)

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


DEFAULT_PII_COLUMN_PATTERNS: tuple[str, ...] = (
    "ssn",
    "password",
    "password_hash",
    "secret",
    "token",
    "api_key",
    "credit_card",
    "card_number",
)


def mask_pii_rows(
    columns: list[str],
    rows: list[dict[str, Any]],
    *,
    patterns: tuple[str, ...] | list[str] | None = None,
    mask_value: str = "[REDACTED_PII]",
) -> tuple[list[dict[str, Any]], list[str]]:
    """Mask values in columns matching sensitive PII patterns before LLM/API exposure."""
    active_patterns = [
        p.strip().lower()
        for p in (patterns if patterns is not None else DEFAULT_PII_COLUMN_PATTERNS)
        if p and p.strip()
    ]
    if not active_patterns or not columns:
        return rows, []

    sensitive_cols = [
        col
        for col in columns
        if any(pat in col.lower() for pat in active_patterns)
    ]
    if not sensitive_cols:
        return rows, []

    sensitive_set = set(sensitive_cols)
    masked_rows: list[dict[str, Any]] = []
    for row in rows:
        new_row = dict(row)
        for col in sensitive_set:
            if col in new_row and new_row[col] is not None:
                new_row[col] = mask_value
        masked_rows.append(new_row)
    return masked_rows, sensitive_cols
