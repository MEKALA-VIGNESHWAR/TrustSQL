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
