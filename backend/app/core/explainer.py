"""Plain-English explanation, deterministic headline/chart_hint, and SQL lineage."""

from __future__ import annotations

import json
from typing import Any

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp

from app.core.validator import to_sqlglot_dialect
from app.llm.base import LLMProvider, LLMRequest
from app.llm.prompts import PROMPT_VERSION, build_explanation_prompt
from app.schemas.ask import ChartHint


class ExplanationOutput(BaseModel):
    """Structured LLM output for plain-English query explanation."""

    bullets: list[str] = Field(default_factory=list)


def _is_numeric(value: Any) -> bool:
    """Return True if value is an int or float (excluding bool)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def select_chart_hint(columns: list[str], rows: list[dict[str, Any]]) -> ChartHint:
    """Choose chart_hint (kpi, line, bar, table) using deterministic rules."""
    if not columns or not rows:
        return "table"

    sample = rows[0]
    numeric_cols = [col for col in columns if _is_numeric(sample.get(col))]

    if len(rows) == 1 and len(columns) == 1 and len(numeric_cols) == 1:
        return "kpi"

    time_keywords = ("date", "dt", "month", "day", "year", "week", "quarter", "time")
    has_time_col = any(any(kw in col.lower() for kw in time_keywords) for col in columns)

    if has_time_col and len(numeric_cols) >= 1 and len(rows) >= 2:
        return "line"

    if len(columns) >= 2 and len(numeric_cols) >= 1 and 2 <= len(rows) <= 30:
        return "bar"

    return "table"


def compose_headline(
    columns: list[str],
    rows: list[dict[str, Any]],
    *,
    truncated: bool = False,
) -> str | None:
    """Compose a factual headline strictly from returned row values (never LLM-invented)."""
    if not columns:
        return None
    if not rows:
        return "Query returned 0 rows."
    if len(rows) == 1 and len(columns) == 1:
        col = columns[0]
        val = rows[0].get(col)
        return f"{col}: {val}"
    if len(rows) == 1:
        parts = [f"{col}={rows[0].get(col)}" for col in columns[:3]]
        return "Result: " + ", ".join(parts)
    suffix = " (truncated to display limit)" if truncated else ""
    return f"Returned {len(rows)} rows across {len(columns)} columns{suffix}."


def extract_lineage(
    sql: str,
    *,
    dialect: str,
    tables_used: list[str],
    matched_metrics: list[str] | None = None,
) -> dict[str, Any]:
    """Extract referenced tables, columns, and semantic metrics from the SQL AST."""
    sg_dialect = to_sqlglot_dialect(dialect)
    columns_used: list[str] = []
    try:
        tree = sqlglot.parse_one(sql, read=sg_dialect)
        for col in tree.find_all(exp.Column):
            cname = (col.name or "").strip()
            if cname and cname != "*" and cname not in columns_used:
                columns_used.append(cname)
    except Exception:  # noqa: BLE001
        columns_used = []

    return {
        "tables": list(tables_used),
        "columns": columns_used,
        "metrics": list(matched_metrics or []),
    }


async def explain_query(
    llm: LLMProvider | None,
    *,
    model_fast: str,
    question: str,
    sql: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    timeout_s: float = 20.0,
) -> tuple[list[str], int, float]:
    """Generate 2-3 plain-English explanation steps using the fast model with safe fallback."""
    fallback = [
        f"Queried columns ({', '.join(columns[:5]) or 'none'}) using validated read-only SQL.",
        f"Returned {len(rows)} row(s).",
    ]
    if llm is None:
        return fallback, 0, 0.0

    summary = json.dumps(
        {"columns": columns, "row_count": len(rows), "sample": rows[:3]},
        default=str,
    )
    sys_p, usr_p = build_explanation_prompt(question=question, sql=sql, result_summary=summary)
    try:
        parsed, resp = await llm.generate_structured(
            LLMRequest(
                system_prompt=sys_p,
                user_prompt=usr_p,
                model=model_fast,
                temperature=0.0,
                max_tokens=400,
                timeout_s=timeout_s,
                prompt_version=PROMPT_VERSION,
            ),
            ExplanationOutput,
        )
        bullets = [b.strip() for b in parsed.bullets if b.strip()]
        return (bullets or fallback), resp.input_tokens + resp.output_tokens, resp.cost_usd
    except Exception:  # noqa: BLE001
        return fallback, 0, 0.0
