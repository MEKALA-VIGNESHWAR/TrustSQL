"""Pydantic schemas for workspace management."""

from datetime import datetime

from pydantic import BaseModel, Field


class WorkspaceCreateRequest(BaseModel):
    """Payload for POST /api/workspaces."""

    name: str = Field(..., min_length=1, max_length=120)


class WorkspaceUpdateRequest(BaseModel):
    """Payload for PATCH /api/workspaces/{workspace_id}."""

    name: str = Field(..., min_length=1, max_length=120)


class WorkspaceResponse(BaseModel):
    """Workspace representation."""

    id: str
    name: str
    owner_id: str
    created_at: datetime
    updated_at: datetime
