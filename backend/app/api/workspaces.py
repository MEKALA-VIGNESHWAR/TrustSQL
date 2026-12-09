"""Workspace CRUD API endpoints scoped to the authenticated owner."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_workspace_for_user
from app.db.models import User, Workspace
from app.db.session import get_db
from app.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _to_workspace_response(ws: Workspace) -> WorkspaceResponse:
    """Convert a Workspace ORM model to WorkspaceResponse."""
    return WorkspaceResponse(
        id=ws.id,
        name=ws.name,
        owner_id=ws.owner_id,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[WorkspaceResponse]:
    """List workspaces owned by the authenticated user."""
    rows = db.scalars(
        select(Workspace)
        .where(Workspace.owner_id == current_user.id)
        .order_by(Workspace.created_at.asc())
    ).all()
    return [_to_workspace_response(ws) for ws in rows]


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    """Create a new workspace owned by the authenticated user."""
    ws = Workspace(name=payload.name.strip(), owner_id=current_user.id)
    db.add(ws)
    db.commit()
    db.refresh(ws)
    return _to_workspace_response(ws)


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
def get_workspace(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
) -> WorkspaceResponse:
    """Return a single workspace if owned by the caller."""
    return _to_workspace_response(workspace)


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
def update_workspace(
    payload: WorkspaceUpdateRequest,
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    """Update a workspace name if owned by the caller."""
    workspace.name = payload.name.strip()
    db.commit()
    db.refresh(workspace)
    return _to_workspace_response(workspace)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(
    workspace: Annotated[Workspace, Depends(get_workspace_for_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a workspace if owned by the caller."""
    db.delete(workspace)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
