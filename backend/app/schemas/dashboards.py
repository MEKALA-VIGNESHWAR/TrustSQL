"""Pydantic v2 request and response schemas for Saved Queries and BI Dashboards."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

WidgetTypeLiteral = Literal["kpi", "line", "bar", "pie", "area", "table"]


class SavedQueryCreateRequest(BaseModel):
    """Create a reusable validated SavedQuery."""

    source_id: str = Field(..., min_length=1)
    query_log_id: str | None = None
    name: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    question: str = Field(default="", max_length=2000)
    sql: str = Field(..., min_length=1, max_length=10000)
    default_chart_type: WidgetTypeLiteral = "table"
    date_column: str = Field(default="", max_length=120)


class SavedQueryUpdateRequest(BaseModel):
    """Update a reusable SavedQuery."""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    question: str | None = Field(default=None, max_length=2000)
    sql: str | None = Field(default=None, min_length=1, max_length=10000)
    default_chart_type: WidgetTypeLiteral | None = None
    date_column: str | None = Field(default=None, max_length=120)


class SavedQueryResponse(BaseModel):
    """SavedQuery representation."""

    id: str
    workspace_id: str
    source_id: str
    query_log_id: str | None
    name: str
    description: str
    question: str
    sql: str
    default_chart_type: WidgetTypeLiteral
    date_column: str
    created_by: str
    created_at: datetime
    updated_at: datetime


class DashboardCreateRequest(BaseModel):
    """Create a BI dashboard."""

    name: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    is_shared: bool = True
    layout: dict[str, Any] = Field(default_factory=dict)


class DashboardUpdateRequest(BaseModel):
    """Rename, share, or update layout of a BI dashboard."""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    is_shared: bool | None = None
    layout: dict[str, Any] | None = None


class WidgetCreateRequest(BaseModel):
    """Add a widget referencing a SavedQuery or validated SQL definition."""

    title: str = Field(..., min_length=1, max_length=160)
    widget_type: WidgetTypeLiteral = "bar"
    saved_query_id: str | None = None
    source_id: str | None = None
    sql: str | None = Field(default=None, max_length=10000)
    chart_config: dict[str, Any] = Field(default_factory=dict)
    width_cols: int = Field(default=6, ge=1, le=12)


class WidgetUpdateRequest(BaseModel):
    """Edit widget visualization, configuration, size, or referenced query."""

    title: str | None = Field(default=None, min_length=1, max_length=160)
    widget_type: WidgetTypeLiteral | None = None
    saved_query_id: str | None = None
    sql: str | None = Field(default=None, max_length=10000)
    chart_config: dict[str, Any] | None = None
    width_cols: int | None = Field(default=None, ge=1, le=12)


class WidgetReorderRequest(BaseModel):
    """Ordered list of widget IDs for atomic widget reordering."""

    widget_ids: list[str] = Field(..., min_length=1)


class WidgetResultData(BaseModel):
    """Live or last-executed tabular payload for a dashboard widget."""

    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    execution_ms: float = 0.0
    error: str | None = None


class DashboardWidgetResponse(BaseModel):
    """Dashboard widget representation."""

    id: str
    workspace_id: str
    dashboard_id: str
    saved_query_id: str | None
    source_id: str
    title: str
    widget_type: WidgetTypeLiteral
    sql: str
    chart_config: dict[str, Any] = Field(default_factory=dict)
    position: int
    width_cols: int
    result: WidgetResultData | None = None
    last_executed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DashboardSummaryResponse(BaseModel):
    """Dashboard list item."""

    id: str
    workspace_id: str
    name: str
    description: str
    is_shared: bool
    widget_count: int = 0
    created_by: str
    created_at: datetime
    updated_at: datetime


class DashboardDetailResponse(BaseModel):
    """Full dashboard representation including ordered widgets."""

    id: str
    workspace_id: str
    name: str
    description: str
    is_shared: bool
    layout: dict[str, Any] = Field(default_factory=dict)
    widgets: list[DashboardWidgetResponse] = Field(default_factory=list)
    created_by: str
    created_at: datetime
    updated_at: datetime


class DashboardExecuteRequest(BaseModel):
    """Optional ISO date filter parameters when refreshing a live dashboard."""

    date_from: date | None = None
    date_to: date | None = None
