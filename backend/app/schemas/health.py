"""Pydantic schemas for health, readiness, and structured error responses."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response payload for GET /api/health."""

    status: str
    service: str
    version: str


class ReadinessChecks(BaseModel):
    """Individual dependency checks for GET /api/ready."""

    app_db: bool
    target_db: bool
    vector_store: bool


class ReadyResponse(BaseModel):
    """Response payload for GET /api/ready."""

    status: str
    checks: ReadinessChecks


class ErrorResponse(BaseModel):
    """Structured error payload returned by exception handlers."""

    code: str
    message: str
    request_id: str


class RuntimeSettingsResponse(BaseModel):
    """Non-secret runtime guardrails and configuration for the UI."""

    app_env: str
    auth_enabled: bool
    llm_provider: str
    llm_model: str
    llm_model_fast: str
    num_candidates: int
    query_timeout_s: int
    row_limit: int
    confidence_abstain: float
    send_sample_values: bool
    insights_enabled: bool
    daily_question_quota: int
    daily_llm_budget_usd: float
