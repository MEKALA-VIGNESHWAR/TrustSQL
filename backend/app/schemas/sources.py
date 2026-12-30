"""Pydantic schemas for data sources (never exposing secrets or DSNs)."""

from datetime import datetime

from pydantic import BaseModel, Field


class ServerSourceCatalogItem(BaseModel):
    """Public metadata for a server-configured data source."""

    id: str
    name: str
    dialect: str


class DataSourceRegisterRequest(BaseModel):
    """Payload for POST /api/workspaces/{workspace_id}/sources."""

    catalog_id: str = Field(..., min_length=1, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=120)


class DataSourceUpdateRequest(BaseModel):
    """Payload for PATCH /api/workspaces/{workspace_id}/sources/{source_id}."""

    name: str = Field(..., min_length=1, max_length=120)


class DataSourceResponse(BaseModel):
    """Registered data source metadata (never includes DSN or credentials)."""

    id: str
    workspace_id: str
    catalog_id: str
    name: str
    dialect: str
    status: str
    schema_hash: str
    last_tested_at: datetime | None
    created_at: datetime


class DataSourceTestResponse(BaseModel):
    """Result of testing connectivity and read-only enforcement."""

    id: str
    is_readonly: bool
    reason: str
    schema_hash: str
    schema_changed: bool
