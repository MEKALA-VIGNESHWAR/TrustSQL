"""Pydantic schemas for workspace, RBAC membership, and audit trail management."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

WorkspaceRoleLiteral = Literal["OWNER", "ADMIN", "ANALYST", "VIEWER"]
MembershipStatusLiteral = Literal["active", "revoked"]


class WorkspaceCreateRequest(BaseModel):
    """Payload for POST /api/workspaces."""

    name: str = Field(..., min_length=1, max_length=120)


class WorkspaceUpdateRequest(BaseModel):
    """Payload for PATCH /api/workspaces/{workspace_id}."""

    name: str = Field(..., min_length=1, max_length=120)


class WorkspaceResponse(BaseModel):
    """Workspace representation with caller's effective RBAC role."""

    id: str
    name: str
    owner_id: str
    role: WorkspaceRoleLiteral = "OWNER"
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberCreateRequest(BaseModel):
    """Add an existing user to a workspace with a specific role."""

    email: str = Field(..., min_length=3, max_length=320)
    role: WorkspaceRoleLiteral = "VIEWER"


class WorkspaceMemberUpdateRequest(BaseModel):
    """Update a workspace member's role or status."""

    role: WorkspaceRoleLiteral | None = None
    status: MembershipStatusLiteral | None = None


class WorkspaceMemberResponse(BaseModel):
    """Public representation of a workspace member."""

    id: str
    workspace_id: str
    user_id: str
    email: str
    full_name: str
    role: WorkspaceRoleLiteral
    status: MembershipStatusLiteral
    created_at: datetime


class AuditLogResponse(BaseModel):
    """Secret-redacted workspace audit log record."""

    id: str
    workspace_id: str | None
    actor: str
    action: str
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
