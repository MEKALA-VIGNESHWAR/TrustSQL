"""Semantic layer drafting, approval rules, synonym matching, YAML I/O, and metric testing."""

import yaml  # type: ignore[import-untyped]

from app.core.errors import AppError
from app.core.executor import execute_validated_query
from app.core.validator import (
    SQLDialect,
    default_schema_for_dialect,
    normalize_dialect,
    validate_sql,
)
from app.db.adapters.base import DataAdapter
from app.schemas.schema import RelationshipProfile, TableProfile
from app.schemas.semantic import (
    MetricTestResponse,
    SemanticDimensionDef,
    SemanticLayerPayload,
    SemanticMetricDef,
    SemanticRelationshipDef,
)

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
            # Role-aware drafting (fall back to datatype hints for profiles
            # stored before column classification existed).
            role = col.column_role
            if role == "text" and any(h in col_lower for h in _NUMERIC_HINTS):
                role = "measure"
            pretty_col = (col.display_name or col.name).replace("_", " ").title()
            if role == "measure" and not col.is_primary_key:
                metrics.append(
                    SemanticMetricDef(
                        id=f"sum_{tbl.name}_{col.name}",
                        name=f"Total {pretty_col}",
                        description=f"Estimated sum of {tbl.name}.{col.name}.",
                        sql_expression=f"SUM({col.name})",
                        table_name=tbl.name,
                        synonyms=[col.name.replace("_", " ")],
                        status="inferred",
                    )
                )
                metrics.append(
                    SemanticMetricDef(
                        id=f"avg_{tbl.name}_{col.name}",
                        name=f"Average {pretty_col}",
                        description=f"Estimated average of {tbl.name}.{col.name}.",
                        sql_expression=f"AVG({col.name})",
                        table_name=tbl.name,
                        synonyms=[f"average {col.name.replace('_', ' ')}"],
                        status="inferred",
                    )
                )
            elif role in ("dimension", "date") and not col.is_primary_key:
                synonyms = [col.name.replace("_", " ")]
                if role == "date":
                    synonyms += [
                        f"{col.name.replace('_', ' ')} by day",
                        f"{col.name.replace('_', ' ')} by week",
                        f"{col.name.replace('_', ' ')} by month",
                        f"{col.name.replace('_', ' ')} by year",
                    ]
                dimensions.append(
                    SemanticDimensionDef(
                        id=f"{tbl.name}_{col.name}",
                        name=pretty_col,
                        table_name=tbl.name,
                        column_name=col.name,
                        synonyms=synonyms,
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
    """Validate that a metric SQL query is a single read-only SELECT via the core validator."""
    norm_dialect: SQLDialect = normalize_dialect(dialect)
    result, _ = validate_sql(sql, dialect=norm_dialect, row_limit=1)
    if not result.valid:
        return False, "; ".join(result.errors)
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
        sql = f'SELECT ({expr}) AS metric_value FROM "{safe_table}"{where_clause} LIMIT 1'  # nosec B608 — always validated via validate_sql before execution
    else:
        sql = f"SELECT ({expr}) AS metric_value LIMIT 1"

    dialect = adapter.get_dialect()
    discovered_tables = adapter.get_schema()
    allowed_schema: dict[str, set[str]] = {
        t.name: {c.name for c in t.columns} for t in discovered_tables
    }
    default_schema = (
        discovered_tables[0].schema_name
        if discovered_tables and discovered_tables[0].schema_name
        else default_schema_for_dialect(dialect)
    )
    validation, validated = validate_sql(
        sql,
        dialect=dialect,
        allowed_schema=allowed_schema,
        default_schema=default_schema,
        adapter=adapter,
        row_limit=1,
    )
    if not validation.valid or validated is None:
        return MetricTestResponse(valid=False, sql=sql, reason="; ".join(validation.errors))

    outcome = execute_validated_query(adapter, validated, row_limit=1)
    res = outcome.result
    sample_val: str | None = None
    if res.rows:
        first_val = next(iter(res.rows[0].values()), None)
        sample_val = None if first_val is None else str(first_val)
    return MetricTestResponse(
        valid=True,
        sql=validated.sql,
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


def generate_suggested_questions(
    tables: list[TableProfile],
    layer: SemanticLayerPayload | None = None,
    limit: int = 6,
) -> list[str]:
    """Generate dataset-specific suggested questions from profiled schema.

    Deterministic templates built only from this dataset's tables, columns,
    and drafted metrics — no domain assumptions and no demo dataset names.
    Fact-like tables are preferred when ordering questions.
    """
    questions: list[str] = []

    def _add(text: str) -> None:
        if text not in questions and len(questions) < limit:
            questions.append(text)

    del layer  # ordering/metrics come from the profile itself
    ordered = sorted(tables, key=lambda t: (t.table_role != "fact", t.name))
    for tbl in ordered:
        pretty = (tbl.name.replace("_", " ")).title()
        _add(f"How many records are in {pretty}?")
        measures = [c for c in tbl.columns if c.column_role == "measure"]
        for col in measures[:2]:
            label = (col.display_name or col.name).replace("_", " ")
            _add(f"What is the total {label} in {pretty}?")
            _add(f"What is the average {label} in {pretty}?")
        dates = [c for c in tbl.columns if c.column_role == "date"]
        for col in dates[:1]:
            label = (col.display_name or col.name).replace("_", " ")
            _add(f"Show {pretty} records by month using {label}.")
        dims = [c for c in tbl.columns if c.column_role == "dimension"]
        for col in dims[:1]:
            label = (col.display_name or col.name).replace("_", " ")
            _add(f"Show the count of {pretty} by {label}.")
        if len(questions) >= limit:
            break
    return questions[:limit]
