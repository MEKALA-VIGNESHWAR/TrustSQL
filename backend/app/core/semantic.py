"""Semantic layer drafting, approval rules, synonym matching, YAML I/O, and metric testing."""

import re

import sqlglot
import yaml  # type: ignore[import-untyped]
from sqlglot import exp
from sqlglot.errors import ParseError

from app.core.errors import AppError
from app.db.adapters.base import DataAdapter
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import (
    MetricTestResponse,
    SemanticDimensionDef,
    SemanticLayerPayload,
    SemanticMetricDef,
    SemanticRelationshipDef,
)

_FORBIDDEN_EXP_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Command,
)
_FORBIDDEN_KEYWORDS = ("TRUNCATE", "GRANT", "REVOKE", "COPY")
_NUMERIC_HINTS = ("int", "num", "dec", "float", "real", "double", "money")


def is_approved(status: str) -> bool:
    """Return True only when a semantic definition is explicitly confirmed."""
    return status == "confirmed"


def count_approval_status(layer: SemanticLayerPayload) -> tuple[int, int]:
    """Return (approved_count, unverified_count) across all semantic definitions."""
    statuses = (
        [m.status for m in layer.metrics]
        + [d.status for d in layer.dimensions]
        + [r.status for r in layer.relationships]
        + [g.status for g in layer.glossary]
    )
    approved = sum(1 for s in statuses if is_approved(s))
    return approved, len(statuses) - approved


def bootstrap_semantic_draft(
    tables: list[TableProfile],
    relationships: list[RelationshipProfile],
) -> SemanticLayerPayload:
    """Deterministically draft inferred semantic definitions from profiled schema."""
    metrics: list[SemanticMetricDef] = []
    dimensions: list[SemanticDimensionDef] = []

    for tbl in tables:
        metrics.append(
            SemanticMetricDef(
                id=f"{tbl.name}_count",
                name=f"{tbl.name.replace('_', ' ').title()} Count",
                description=f"Estimated row count for {tbl.name}.",
                sql_expression="COUNT(*)",
                table_name=tbl.name,
                synonyms=[f"total {tbl.name}", f"number of {tbl.name}"],
                status="inferred",
            )
        )
        for col in tbl.columns:
            col_lower = col.data_type.lower()
            if not col.is_primary_key and any(h in col_lower for h in _NUMERIC_HINTS):
                metrics.append(
                    SemanticMetricDef(
                        id=f"sum_{tbl.name}_{col.name}",
                        name=f"Total {col.name.replace('_', ' ').title()}",
                        description=f"Estimated sum of {tbl.name}.{col.name}.",
                        sql_expression=f"SUM({col.name})",
                        table_name=tbl.name,
                        synonyms=[col.name.replace("_", " ")],
                        status="inferred",
                    )
                )
            elif not col.is_primary_key:
                dimensions.append(
                    SemanticDimensionDef(
                        id=f"{tbl.name}_{col.name}",
                        name=col.name.replace("_", " ").title(),
                        table_name=tbl.name,
                        column_name=col.name,
                        synonyms=[col.name.replace("_", " ")],
                        status="inferred",
                    )
                )

    sem_rels = [
        SemanticRelationshipDef(
            from_table=r.from_table,
            from_column=r.from_column,
            to_table=r.to_table,
            to_column=r.to_column,
            origin="enforced" if r.origin == "enforced" else "inferred",
            status="inferred",
        )
        for r in relationships
    ]
    return SemanticLayerPayload(
        metrics=metrics,
        dimensions=dimensions,
        relationships=sem_rels,
        glossary=[],
    )


def match_semantic_terms(
    question: str,
    layer: SemanticLayerPayload,
) -> dict[str, list[str]]:
    """Match question text against metric, dimension, and glossary names & synonyms."""
    q_lower = question.lower()
    matched_metrics: list[str] = []
    matched_dimensions: list[str] = []
    matched_glossary: list[str] = []

    for m in layer.metrics:
        candidates = [m.name, m.id, *m.synonyms]
        if any(c.strip().lower() in q_lower for c in candidates if c.strip()):
            matched_metrics.append(m.id)

    for d in layer.dimensions:
        candidates = [d.name, d.id, d.column_name, *d.synonyms]
        if any(c.strip().lower() in q_lower for c in candidates if c.strip()):
            matched_dimensions.append(d.id)

    for g in layer.glossary:
        candidates = [g.term, *g.synonyms]
        if any(c.strip().lower() in q_lower for c in candidates if c.strip()):
            matched_glossary.append(g.term)

    return {
        "metrics": matched_metrics,
        "dimensions": matched_dimensions,
        "glossary": matched_glossary,
    }


def validate_metric_sql(sql: str, dialect: str = "postgresql") -> tuple[bool, str]:
    """Validate that a metric SQL query is a single read-only SELECT without DDL/DML."""
    stripped = sql.strip()
    if not stripped:
        return False, "SQL expression is empty."

    upper_tokens = set(re.findall(r"\b[A-Z]+\b", stripped.upper()))
    blocked_kw = upper_tokens & set(_FORBIDDEN_KEYWORDS)
    if blocked_kw:
        return False, f"Forbidden SQL keyword detected: {', '.join(sorted(blocked_kw))}."

    sqlglot_dialect = "postgres" if dialect == "postgresql" else dialect
    try:
        statements = sqlglot.parse(stripped, read=sqlglot_dialect)
    except ParseError as exc:
        return False, f"SQL parse error: {exc}"

    if len(statements) != 1 or statements[0] is None:
        return False, "Only a single SQL statement is permitted."

    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Subquery)):
        return False, f"Only SELECT queries are allowed (got {type(tree).__name__})."

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_EXP_TYPES):
            return False, f"Forbidden SQL AST node detected: {type(node).__name__}."

    return True, "Valid read-only metric SQL."


def test_metric_expression(
    adapter: DataAdapter,
    sql_expression: str,
    table_name: str = "",
    filters: str = "",
) -> MetricTestResponse:
    """Build, validate, and safely execute a metric test query on a read-only adapter."""
    expr = sql_expression.strip().rstrip(";")
    if expr.lower().startswith("select ") or expr.lower().startswith("with "):
        sql = expr
    elif table_name.strip():
        safe_table = table_name.strip().replace('"', '""')
        where_clause = f" WHERE {filters.strip()}" if filters.strip() else ""
        sql = f'SELECT ({expr}) AS metric_value FROM "{safe_table}"{where_clause} LIMIT 1'
    else:
        sql = f"SELECT ({expr}) AS metric_value LIMIT 1"

    dialect = adapter.get_dialect()
    valid, reason = validate_metric_sql(sql, dialect=dialect)
    if not valid:
        return MetricTestResponse(valid=False, sql=sql, reason=reason)

    res = adapter.execute_readonly(sql, max_rows=1)
    sample_val: str | None = None
    if res.rows:
        first_val = next(iter(res.rows[0].values()), None)
        sample_val = None if first_val is None else str(first_val)
    return MetricTestResponse(
        valid=True,
        sql=sql,
        sample_value=sample_val,
        execution_ms=res.execution_ms,
        reason="Executed validated read-only metric query.",
    )


def export_semantic_yaml(layer: SemanticLayerPayload) -> str:
    """Export semantic layer payload to YAML for portability."""
    return str(yaml.safe_dump(layer.model_dump(), sort_keys=False))


def import_semantic_yaml(yaml_text: str) -> SemanticLayerPayload:
    """Parse and validate a semantic layer YAML document."""
    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise AppError(
            code="INVALID_YAML",
            message="Failed to parse semantic layer YAML.",
            status_code=400,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(
            code="INVALID_YAML",
            message="Semantic layer YAML must be a mapping.",
            status_code=400,
        )
    return SemanticLayerPayload.model_validate(parsed)
