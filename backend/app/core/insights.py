"""Deterministic period-over-period and concentration insights with stored evidence SQL."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.executor import execute_validated_query
from app.core.validator import SQLDialect, default_schema_for_dialect, validate_sql
from app.db.adapters.base import DataAdapter
from app.db.models import InsightRecord, SchemaMetadata
from app.schemas.schema import TableProfile


def _quote_ident(name: str) -> str:
    """Safely double-quote a SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _pick_columns(
    tables: list[TableProfile],
) -> tuple[str, str | None, str | None, str | None, dict[str, set[str]]]:
    """Select candidate (table, date_col, numeric_col, category_col, allowed_schema)."""
    allowed_schema: dict[str, set[str]] = {
        t.name: {c.name for c in t.columns} for t in tables
    }
    for tbl in tables:
        date_col: str | None = None
        num_col: str | None = None
        cat_col: str | None = None
        for col in tbl.columns:
            dt = col.data_type.lower()
            cname = col.name.lower()
            if date_col is None and (
                "date" in dt or "time" in dt or cname.endswith("_dt")
            ):
                date_col = col.name
            elif num_col is None and (
                any(k in dt for k in ("int", "num", "dec", "real", "float", "double"))
                and not col.is_primary_key
                and not cname.endswith("_id")
            ):
                num_col = col.name
            elif cat_col is None and ("char" in dt or "text" in dt):
                cat_col = col.name
        if num_col is not None and (date_col is not None or cat_col is not None):
            return tbl.name, date_col, num_col, cat_col, allowed_schema
    return "", None, None, None, allowed_schema


def generate_deterministic_insights(
    db: Session,
    *,
    workspace_id: str,
    source_id: str,
    adapter: DataAdapter,
    schema_meta: SchemaMetadata | None,
) -> list[InsightRecord]:
    """Compute period-over-period change and concentration insights using validated SQL."""
    if schema_meta is None:
        return []
    tables = [TableProfile.model_validate(item) for item in json.loads(schema_meta.tables_json)]
    table_name, date_col, num_col, cat_col, allowed_schema = _pick_columns(tables)
    if not table_name or not num_col:
        return []

    dialect: SQLDialect = adapter.get_dialect()
    default_schema = (
        tables[0].schema_name
        if tables and tables[0].schema_name
        else default_schema_for_dialect(dialect)
    )
    qt = _quote_ident(table_name)
    qn = _quote_ident(num_col)
    created: list[InsightRecord] = []

    if date_col:
        qd = _quote_ident(date_col)
        if dialect in ("postgresql", "duckdb"):
            period_expr = f"DATE_TRUNC('month', {qd})"
        else:
            period_expr = f"SUBSTR(CAST({qd} AS TEXT), 1, 7)"
        pop_sql = (
            f"SELECT {period_expr} AS period, SUM({qn}) AS total_val "  # nosec B608 — quoted schema identifiers + validated via validate_sql
            f"FROM {qt} WHERE {qd} IS NOT NULL GROUP BY period ORDER BY period DESC LIMIT 2"
        )
        vr, vq = validate_sql(
            pop_sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
        )
        if vr.valid and vq is not None:
            out = execute_validated_query(adapter, vq, row_limit=2)
            rows = out.result.rows
            if len(rows) >= 2:
                curr = float(rows[0].get("total_val") or 0.0)
                prev = float(rows[1].get("total_val") or 0.0)
                pct = ((curr - prev) / prev * 100.0) if prev else 0.0
                rec = InsightRecord(
                    workspace_id=workspace_id,
                    source_id=source_id,
                    kind="period_over_period",
                    title=f"{num_col} change ({rows[1].get('period')} vs {rows[0].get('period')})",
                    summary=f"{num_col} changed by {pct:+.1f}% ({prev:.2f} -> {curr:.2f}).",
                    metric_value=round(pct, 2),
                    evidence_sql=vq.sql,
                )
                db.add(rec)
                created.append(rec)

    if cat_col:
        qc = _quote_ident(cat_col)
        conc_sql = (
            f"SELECT {qc} AS category, SUM({qn}) AS total_val "  # nosec B608 — quoted schema identifiers + validated via validate_sql
            f"FROM {qt} WHERE {qc} IS NOT NULL GROUP BY {qc} ORDER BY total_val DESC LIMIT 10"
        )
        vr2, vq2 = validate_sql(
            conc_sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
        )
        if vr2.valid and vq2 is not None:
            out2 = execute_validated_query(adapter, vq2, row_limit=10)
            rows2: list[dict[str, Any]] = out2.result.rows
            total_sum = sum(float(r.get("total_val") or 0.0) for r in rows2)
            if rows2 and total_sum > 0:
                top_val = float(rows2[0].get("total_val") or 0.0)
                share = (top_val / total_sum) * 100.0
                rec2 = InsightRecord(
                    workspace_id=workspace_id,
                    source_id=source_id,
                    kind="concentration",
                    title=f"Top {cat_col} concentration",
                    summary=(
                        f"'{rows2[0].get('category')}' accounts for {share:.1f}% "
                        f"of top-10 {num_col}."
                    ),
                    metric_value=round(share, 2),
                    evidence_sql=vq2.sql,
                )
                db.add(rec2)
                created.append(rec2)

    if created:
        db.commit()
        for item in created:
            db.refresh(item)
    return created
