"""Pydantic v2 request and response contracts for the Ask pipeline."""

from typing import Any, Literal

from pydantic import BaseModel, Field

AskStatus = Literal[
    "running",
    "answered",
    "needs_clarification",
    "abstained",
    "blocked",
    "error",
]
ConfidenceLabel = Literal["high", "medium", "low"]
ConfidenceMode = Literal["calibrated_model", "heuristic_fallback", "unavailable"]
ChartHint = Literal["kpi", "line", "bar", "table"]


class AskRequest(BaseModel):
    """Request payload for POST /api/ask and POST /api/ask/jobs."""

    workspace_id: str = Field(..., min_length=1)
    connection_id: str = Field(..., min_length=1)
    question: str = Field(..., min_length=1, max_length=2000)
    parent_query_id: str | None = Field(default=None, max_length=64)


class AskClarifyRequest(BaseModel):
    """Request payload for POST /api/ask/clarify."""

    workspace_id: str = Field(..., min_length=1)
    query_log_id: str = Field(..., min_length=1)
    selected_option_id: str | None = None
    free_text: str | None = Field(default=None, max_length=1000)
    use_default: bool = False


class AskAnswerData(BaseModel):
    """Tabular query answer returned to the client."""

    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool = False


class AskConfidence(BaseModel):
    """Confidence score, tier label, and provenance mode (calibrated_model vs heuristic_fallback)."""

    score: float = Field(..., ge=0.0, le=1.0)
    label: ConfidenceLabel
    mode: ConfidenceMode = "heuristic_fallback"


class ConfidenceFactor(BaseModel):
    """Individual feature contribution to confidence."""

    name: str
    value: float
    effect: str


class ClarificationOption(BaseModel):
    """Selectable clarification option presented to the user."""

    id: str
    label: str
    meaning: str
    example: str | None = None


class AskClarification(BaseModel):
    """Clarification prompt when ambiguity materially changes the query."""

    question_text: str
    options: list[ClarificationOption] = Field(default_factory=list)
    default_option_id: str | None = None


class AskTiming(BaseModel):
    """Latency, token, cost, and stage-level timing accounting for a query."""

    latency_ms: float
    tokens: int
    cost_usd: float
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)


class AskResponse(BaseModel):
    """Response contract matching Plan §8.3 plus additive UI/reproducibility fields."""

    status: AskStatus
    query_log_id: str
    answer: AskAnswerData | None = None
    sql: str | None = None
    explanation: list[str] = Field(default_factory=list)
    confidence: AskConfidence | None = None
    confidence_factors: list[ConfidenceFactor] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    tables_used: list[str] = Field(default_factory=list)
    clarification: AskClarification | None = None
    warnings: list[str] = Field(default_factory=list)
    timing: AskTiming | None = None
    # Additive fields
    headline: str | None = None
    chart_hint: ChartHint = "table"
    lineage: dict[str, Any] | None = None
    reproducibility: dict[str, str] | None = None
    semantic_verification: dict[str, Any] | None = None
    current_stage: str | None = None
    blocked_reason_class: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class CancelResponse(BaseModel):
    """Response for POST /api/ask/{query_id}/cancel."""

    query_log_id: str
    status: str
    cancelled: bool
