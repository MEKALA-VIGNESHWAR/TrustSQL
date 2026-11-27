"""Pydantic schemas for health check and structured error responses."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response payload for GET /api/health."""

    status: str
    service: str
    version: str


class ErrorResponse(BaseModel):
    """Structured error payload returned by exception handlers."""

    code: str
    message: str
