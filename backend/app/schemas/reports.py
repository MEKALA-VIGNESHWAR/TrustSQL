"""Pydantic v2 schemas for Scheduled Reports, Alerts, Execution History, and Background Jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ReportTargetLiteral = Literal["dashboard", "saved_query"]
ReportFrequencyLiteral = Literal["daily", "weekly", "monthly"]
ReportChannelLiteral = Literal["email", "slack", "webhook"]
AlertOperatorLiteral = Literal["gt", "lt", "gte", "lte", "eq"]


class AlertConditionPayload(BaseModel):
    """Optional metric threshold condition triggering an alert banner."""

    operator: AlertOperatorLiteral
    threshold: float


class ScheduledReportCreateRequest(BaseModel):
    """Create a scheduled analytics report or threshold alert."""

    name: str = Field(..., min_length=1, max_length=160)
    target_type: ReportTargetLiteral = "dashboard"
    dashboard_id: str | None = None
    saved_query_id: str | None = None
    frequency: ReportFrequencyLiteral = "daily"
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    hour_local: int = Field(default=9, ge=0, le=23)
    minute_local: int = Field(default=0, ge=0, le=59)
    day_of_week: int = Field(default=0, ge=0, le=6)
    day_of_month: int = Field(default=1, ge=1, le=28)
    recipients: list[str] = Field(..., min_length=1)
    channel: ReportChannelLiteral = "email"
    alert_condition: AlertConditionPayload | None = None
    enabled: bool = True


class ScheduledReportUpdateRequest(BaseModel):
    """Update a scheduled report schedule, recipients, alert rule, or enabled state."""

    name: str | None = Field(default=None, min_length=1, max_length=160)
    frequency: ReportFrequencyLiteral | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    hour_local: int | None = Field(default=None, ge=0, le=23)
    minute_local: int | None = Field(default=None, ge=0, le=59)
    day_of_week: int | None = Field(default=None, ge=0, le=6)
    day_of_month: int | None = Field(default=None, ge=1, le=28)
    recipients: list[str] | None = None
    enabled: bool | None = None
    alert_condition: AlertConditionPayload | None = None


class ScheduledReportResponse(BaseModel):
    """ScheduledReport representation."""

    id: str
    workspace_id: str
    name: str
    target_type: ReportTargetLiteral
    dashboard_id: str | None
    saved_query_id: str | None
    frequency: ReportFrequencyLiteral
    timezone: str
    hour_local: int
    minute_local: int
    day_of_week: int
    day_of_month: int
    recipients: list[str]
    channel: ReportChannelLiteral
    alert_condition: dict[str, Any] = Field(default_factory=dict)
    enabled: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class ReportExecutionResponse(BaseModel):
    """Single report execution and delivery record."""

    id: str
    workspace_id: str
    report_id: str
    job_id: str | None
    trigger: str
    status: str
    delivery_channel: str
    recipients: list[str]
    alert_triggered: bool
    summary_text: str
    error_message: str
    attempt: int
    started_at: datetime
    finished_at: datetime | None


class BackgroundJobResponse(BaseModel):
    """Durable background job status representation."""

    id: str
    workspace_id: str
    job_type: str
    idempotency_key: str
    status: str
    attempts: int
    max_attempts: int
    cancel_requested: bool
    error_message: str
    scheduled_for: datetime
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
