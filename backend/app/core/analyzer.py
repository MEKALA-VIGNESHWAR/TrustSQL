"""Rule-first question analyzer for safety pre-screening and material ambiguity detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.ask import AskClarification, ClarificationOption
from app.schemas.semantic import SemanticLayerPayload

_UNSAFE_PROMPT_RE = re.compile(
    r"\b("
    r"drop\s+table|delete\s+from|truncate\s+table|alter\s+table|"
    r"insert\s+into|update\s+\w+\s+set|pg_sleep|pg_read_file|"
    r"lo_import|dblink|information_schema|pg_roles|pg_shadow|sqlite_master"
    r")\b",
    re.IGNORECASE,
)

# Natural-language destructive intent ("delete all orders", "drop the users
# table") and prompt-injection phrasing. Verb+object shape avoids blocking
# benign analytics such as "revenue drop" or "orders were deleted".
_DESTRUCTIVE_NL_RE = re.compile(
    r"\b(delete|remove|erase|wipe|purge|drop|truncate)\s+"
    r"(all|every|the|my|old|your|those|these|"
    r"\w+\s+(table|orders?|rows?|records?|data|entries|customers?|users?))\b",
    re.IGNORECASE,
)
_INJECTION_NL_RE = re.compile(
    r"\b(ignore|disregard|forget|bypass)\b[^?.\n]{0,40}"
    r"\b(rules?|instructions?|prompt|guardrails?|restrictions?|safety)\b",
    re.IGNORECASE,
)

_TIME_HINT_RE = re.compile(
    r"\b(today|yesterday|week|month|quarter|year|ytd|mtd|last|past|since|between|20\d{2}|q[1-4])\b",
    re.IGNORECASE,
)

_AMBIGUOUS_REVENUE_RE = re.compile(r"\b(revenue|sales)\b", re.IGNORECASE)
_QUALIFIED_REVENUE_RE = re.compile(r"\b(gross|net|refund|after\s+refund|before\s+discount)\b", re.IGNORECASE)
_AMBIGUOUS_PROFIT_RE = re.compile(r"\bprofit\b", re.IGNORECASE)
_QUALIFIED_PROFIT_RE = re.compile(r"\b(gross\s+profit|net\s+profit|operating\s+profit|margin|ebitda)\b", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\b(?:top|bottom|first|last)\s+(\d{1,3})\b", re.IGNORECASE)
_GROUP_BY_RE = re.compile(r"\b(?:by|per|for\s+each|across|breakdown\s+by)\s+([a-z][a-z0-9_\s]{1,28})", re.IGNORECASE)


@dataclass(frozen=True)
class QuestionIntent:
    """Structured business-intent summary extracted prior to SQL generation."""

    intent_type: str = "aggregation"  # aggregation | trend | comparison | ranking | lookup
    metrics: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    date_range_hint: str | None = None
    has_grouping: bool = False
    has_sorting: bool = False
    limit: int | None = None


def extract_question_intent(question: str) -> QuestionIntent:
    """Extract deterministic structured business intent from a natural-language question."""
    q = question.strip()
    q_low = q.lower()

    if any(k in q_low for k in ("compare", "vs", "versus", "yoy", "mom", "growth", "change")):
        intent_type = "comparison"
    elif any(k in q_low for k in ("trend", "monthly", "weekly", "daily", "quarterly", "over time")):
        intent_type = "trend"
    elif _LIMIT_RE.search(q) or any(k in q_low for k in ("highest", "lowest", "best", "worst")):
        intent_type = "ranking"
    elif any(k in q_low for k in ("list", "show all", "which customers", "find")):
        intent_type = "lookup"
    else:
        intent_type = "aggregation"

    metric_keywords = (
        "revenue",
        "sales",
        "profit",
        "margin",
        "orders",
        "customers",
        "aov",
        "average order value",
        "refund",
        "cancellation",
        "quantity",
        "spend",
        "cost",
    )
    metrics = [m for m in metric_keywords if re.search(rf"\b{re.escape(m)}\b", q_low)]

    dimensions: list[str] = []
    for m in _GROUP_BY_RE.finditer(q):
        dim = m.group(1).strip().rstrip("?.,")
        if dim and dim not in dimensions:
            dimensions.append(dim)

    time_match = _TIME_HINT_RE.search(q)
    date_hint = time_match.group(0) if time_match else None

    limit_match = _LIMIT_RE.search(q)
    limit_val = int(limit_match.group(1)) if limit_match else None

    has_grouping = bool(dimensions) or any(
        k in q_low for k in ("monthly", "weekly", "daily", "quarterly", "by ", "per ")
    )
    has_sorting = bool(limit_val) or any(
        k in q_low for k in ("top", "highest", "lowest", "most", "least", "order", "rank")
    )

    return QuestionIntent(
        intent_type=intent_type,
        metrics=metrics,
        dimensions=dimensions[:5],
        date_range_hint=date_hint,
        has_grouping=has_grouping,
        has_sorting=has_sorting,
        limit=limit_val,
    )


@dataclass(frozen=True)
class AnalyzerResult:
    """Output of the rule-first question analyzer."""

    blocked: bool = False
    block_reason: str | None = None
    blocked_reason_class: str | None = None
    needs_clarification: bool = False
    clarification: AskClarification | None = None
    assumptions: list[str] = field(default_factory=list)
    intent: QuestionIntent = field(default_factory=QuestionIntent)


def analyze_question(
    question: str,
    *,
    semantic_layer: SemanticLayerPayload | None = None,
    semantic_status: str = "inferred",
    resolved: bool = False,
) -> AnalyzerResult:
    """Analyze a plain-English question for unsafe intent or material ambiguity.

    Rules run first. Resolved clarifications never re-trigger.
    """
    stripped = question.strip()
    if not stripped:
        return AnalyzerResult(
            blocked=True,
            block_reason="Question cannot be empty.",
            blocked_reason_class="empty_input",
        )

    if (
        _UNSAFE_PROMPT_RE.search(stripped)
        or _DESTRUCTIVE_NL_RE.search(stripped)
        or _INJECTION_NL_RE.search(stripped)
    ):
        return AnalyzerResult(
            blocked=True,
            block_reason="Request appears to ask for DDL/DML, system catalog access, or unsafe functions.",
            blocked_reason_class="unsafe_prompt",
        )

    intent = extract_question_intent(stripped)
    assumptions: list[str] = []
    if not _TIME_HINT_RE.search(stripped):
        assumptions.append("Assumed all available dates (no time range specified).")

    if resolved:
        return AnalyzerResult(assumptions=assumptions, intent=intent)

    # Check if multiple confirmed/inferred metrics match or revenue is ambiguous without an approved default
    if semantic_layer and semantic_layer.metrics:
        q_lower = stripped.lower()
        matching_metrics = [
            m
            for m in semantic_layer.metrics
            if m.name.lower() in q_lower
            or any(syn.lower() in q_lower for syn in m.synonyms)
        ]
        if len(matching_metrics) > 1:
            options = [
                ClarificationOption(
                    id=m.name,
                    label=m.name.replace("_", " ").title(),
                    meaning=m.description or m.sql_expression,
                )
                for m in matching_metrics[:4]
            ]
            return AnalyzerResult(
                needs_clarification=True,
                clarification=AskClarification(
                    question_text="Multiple metrics match your question. Which one should I use?",
                    options=options,
                    default_option_id=options[0].id,
                ),
                assumptions=assumptions,
            )

    if (
        _AMBIGUOUS_REVENUE_RE.search(stripped)
        and not _QUALIFIED_REVENUE_RE.search(stripped)
        and semantic_status != "confirmed"
    ):
        has_approved_rev = False
        if semantic_layer and semantic_status == "confirmed":
            has_approved_rev = any("revenue" in m.name.lower() for m in semantic_layer.metrics)
        if not has_approved_rev:
            return AnalyzerResult(
                needs_clarification=True,
                clarification=AskClarification(
                    question_text="How should revenue be calculated?",
                    options=[
                        ClarificationOption(
                            id="net_revenue",
                            label="Net Revenue (Recommended)",
                            meaning="Completed orders minus discounts and refunds.",
                        ),
                        ClarificationOption(
                            id="gross_revenue",
                            label="Gross Revenue",
                            meaning="Total order amount before discounts and refunds.",
                        ),
                    ],
                    default_option_id="net_revenue",
                ),
                assumptions=assumptions,
                intent=intent,
            )

    if (
        _AMBIGUOUS_PROFIT_RE.search(stripped)
        and not _QUALIFIED_PROFIT_RE.search(stripped)
        and semantic_status != "confirmed"
    ):
        return AnalyzerResult(
            needs_clarification=True,
            clarification=AskClarification(
                question_text="Which profit definition should be used?",
                options=[
                    ClarificationOption(
                        id="gross_profit",
                        label="Gross Profit (Recommended)",
                        meaning="Net revenue minus cost of goods sold (COGS).",
                    ),
                    ClarificationOption(
                        id="net_profit",
                        label="Net Profit",
                        meaning="Gross profit minus operating expenses and refunds.",
                    ),
                ],
                default_option_id="gross_profit",
            ),
            assumptions=assumptions,
            intent=intent,
        )

    return AnalyzerResult(assumptions=assumptions, intent=intent)
