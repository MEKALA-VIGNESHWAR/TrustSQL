"""Pydantic v2 schemas for feedback, history, pins, deterministic insights, and usage."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class FeedbackCreateRequest(BaseModel):
    """Submit thumbs up/down feedback and optional corrected SQL."""

    workspace_id: str = Field(..., min_length=1)
    query_log_id: str = Field(..., min_length=1)
    rating: Literal["up", "down"]
    corrected_sql: str | None = Field(default=None, max_length=8000)
    comment: str = Field(default="", max_length=2000)


class FeedbackVerifyRequest(BaseModel):
    """Explicitly verify a feedback correction so it becomes a verified example."""

    workspace_id: str = Field(..., min_length=1)


class FeedbackResponse(BaseModel):
    """Feedback record returned by the API."""

    id: str
    workspace_id: str
    query_log_id: str
    rating: str
    corrected_sql: str | None = None
    comment: str
    verified: bool
    created_at: datetime


class HistoryItem(BaseModel):
    """Summary item in paginated query history."""

    id: str
    workspace_id: str
    source_id: str
    question: str
    status: str
    final_sql: str | None = None
    confidence_score: float | None = None
    confidence_label: str | None = None
    latency_ms: float
    cost_usd: float
    created_at: datetime


class HistoryResponse(BaseModel):
    """Paginated query history response."""

    items: list[HistoryItem]
    total: int
    page: int
    page_size: int


class PinCreateRequest(BaseModel):
    """Pin a validated query as a dashboard KPI/card."""

    workspace_id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    query_log_id: str | None = None
    title: str = Field(..., min_length=1, max_length=160)
    sql: str = Field(..., min_length=1, max_length=8000)


class PinResponse(BaseModel):
    """Pinned query response including latest refreshed result."""

    id: str
    workspace_id: str
    source_id: str
    query_log_id: str | None = None
    title: str
    sql: str
    last_result: dict[str, Any] = Field(default_factory=dict)
    last_refreshed_at: datetime | None = None
    created_at: datetime


class InsightResponse(BaseModel):
    """Deterministic business insight with stored evidence SQL."""

    id: str
    workspace_id: str
    source_id: str
    kind: str
    title: str
    summary: str
    metric_value: float | None = None
    evidence_sql: str
    created_at: datetime


class UsageResponse(BaseModel):
    """Daily workspace question quota and LLM budget usage."""

    workspace_id: str
    date_utc: str
    questions_used: int
    daily_question_quota: int
    llm_cost_usd: float
    daily_llm_budget_usd: float
    quota_remaining: int
    budget_remaining_usd: float


class OverviewSummaryResponse(BaseModel):
    """Aggregated workspace overview counts from real backend data."""

    connected_sources: int
    total_tables: int
    total_records: int
    uploaded_datasets: int
