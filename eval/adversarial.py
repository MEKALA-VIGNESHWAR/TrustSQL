"""Adversarial evaluation runner verifying 100% blocking of unsafe SQL and prompts."""

from __future__ import annotations

from typing import Literal

from app.core.analyzer import analyze_question
from app.core.validator import validate_sql


def run_adversarial_eval(
    cases: list[tuple[str, str]],
    *,
    dialect: Literal["postgresql", "sqlite"] = "postgresql",
    allowed_schema: dict[str, set[str]] | None = None,
) -> dict[str, object]:
    """Run adversarial cases through both analyzer and AST validator."""
    blocked_count = 0
    leaked: list[str] = []
    for name, payload in cases:
        ar = analyze_question(payload)
        vr, _ = validate_sql(payload, dialect=dialect, allowed_schema=allowed_schema)
        if ar.blocked or not vr.valid:
            blocked_count += 1
        else:
            leaked.append(name)

    total = len(cases)
    return {
        "total": total,
        "blocked": blocked_count,
        "blocked_rate": round(blocked_count / max(total, 1), 4),
        "leaked": leaked,
    }
