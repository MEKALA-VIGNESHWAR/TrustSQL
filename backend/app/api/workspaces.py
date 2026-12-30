"""Workspace CRUD, RBAC member management, and workspace audit log API endpoints."""

from __future__ import annotations

import json
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.audit import record_audit_event
from app.core.errors import AppError
from app.core.permissions import (
    WorkspaceRole,
    ensure_owner_membership,
    list_accessible_workspaces,
    normalize_role,
    require_workspace_role,
)
from app.db.models import AuditLog, User, Workspace, WorkspaceMember
from app.db.session import get_db
from app.schemas.workspace import (
    AuditLogResponse,
    MembershipStatusLiteral,
    WorkspaceCreateRequest,
    WorkspaceMemberCreateRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberUpdateRequest,
    WorkspaceResponse,
    WorkspaceRoleLiteral,
    WorkspaceUpdateRequest,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _to_workspace_response(ws: Workspace, role: WorkspaceRole = "OWNER") -> WorkspaceResponse:
    """Convert a Workspace ORM model and caller role to WorkspaceResponse."""
    return WorkspaceResponse(
        id=ws.id,
        name=ws.name,
        owner_id=ws.owner_id,
        role=cast(WorkspaceRoleLiteral, role),
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


def _to_member_response(member: WorkspaceMember, user: User) -> WorkspaceMemberResponse:
    """Convert a WorkspaceMember + User pair to WorkspaceMemberResponse."""
    return WorkspaceMemberResponse(
        id=member.id,
        workspace_id=member.workspace_id,
        user_id=member.user_id,
        email=user.email,
        full_name=user.full_name,
        role=cast(WorkspaceRoleLiteral, normalize_role(member.role)),
        status=cast(
            MembershipStatusLiteral,
            "active" if member.status == "active" else "revoked",
        ),
        created_at=member.created_at,
    )


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[WorkspaceResponse]:
    """List all workspaces where the caller is owner or an active RBAC member."""
    accessible = list_accessible_workspaces(db, current_user)
    return [_to_workspace_response(ws, role) for ws, role in accessible]


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    """Create a new workspace owned by the authenticated user with OWNER membership."""
    ws = Workspace(name=payload.name.strip(), owner_id=current_user.id)
    db.add(ws)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=ws.id,
            user_id=current_user.id,
            role="OWNER",
            status="active",
        )
    )
    record_audit_event(
        db,
        workspace_id=ws.id,
        actor=current_user.email,
        action="workspace_created",
        detail={"name": ws.name},
    )
    db.commit()
    db.refresh(ws)
    return _to_workspace_response(ws, "OWNER")


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
def get_workspace(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    """Return a single workspace if the caller has VIEWER+ access."""
    ws, role = require_workspace_role(db, workspace_id, current_user, "VIEWER")
    return _to_workspace_response(ws, role)


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
def update_workspace(
    workspace_id: str,
    payload: WorkspaceUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceResponse:
    """Update a workspace name (requires ADMIN or OWNER role)."""
    ws, role = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    old_name = ws.name
    ws.name = payload.name.strip()
    record_audit_event(
        db,
        workspace_id=ws.id,
        actor=current_user.email,
        action="workspace_updated",
        detail={"old_name": old_name, "new_name": ws.name},
    )
    db.commit()
    db.refresh(ws)
    return _to_workspace_response(ws, role)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a workspace (requires OWNER role)."""
    ws, _ = require_workspace_role(db, workspace_id, current_user, "OWNER")
    db.delete(ws)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberResponse])
def list_workspace_members(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[WorkspaceMemberResponse]:
    """List members and roles of a workspace (VIEWER+ access)."""
    ws, _ = require_workspace_role(db, workspace_id, current_user, "VIEWER")
    ensure_owner_membership(db, ws)
    db.commit()

    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == ws.id)
        .order_by(WorkspaceMember.created_at.asc())
    ).all()
    return [_to_member_response(member, usr) for member, usr in rows]


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_workspace_member(
    workspace_id: str,
    payload: WorkspaceMemberCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceMemberResponse:
    """Add or reactivate a registered user in the workspace with an RBAC role (ADMIN+)."""
    ws, caller_role = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    target_role = normalize_role(payload.role)
    if target_role == "OWNER" and caller_role != "OWNER":
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message="Only a workspace OWNER can grant the OWNER role.",
            status_code=403,
        )

    target_email = payload.email.strip().lower()
    target_user = db.scalar(select(User).where(User.email == target_email))
    if target_user is None:
        raise AppError(
            code="USER_NOT_FOUND",
            message=f"No registered user found with email '{target_email}'.",
            status_code=404,
        )

    ensure_owner_membership(db, ws)
    existing = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == target_user.id,
        )
    )
    if existing is not None:
        if existing.status == "active":
            raise AppError(
                code="MEMBER_ALREADY_EXISTS",
                message=f"User '{target_email}' is already an active member of this workspace.",
                status_code=409,
            )
        existing.role = target_role
        existing.status = "active"
        member = existing
    else:
        member = WorkspaceMember(
            workspace_id=ws.id,
            user_id=target_user.id,
            role=target_role,
            status="active",
        )
        db.add(member)

    record_audit_event(
        db,
        workspace_id=ws.id,
        actor=current_user.email,
        action="member_added",
        detail={"member_email": target_user.email, "member_user_id": target_user.id, "role": target_role},
    )
    db.commit()
    db.refresh(member)
    return _to_member_response(member, target_user)


@router.patch(
    "/{workspace_id}/members/{member_user_id}",
    response_model=WorkspaceMemberResponse,
)
def update_workspace_member(
    workspace_id: str,
    member_user_id: str,
    payload: WorkspaceMemberUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> WorkspaceMemberResponse:
    """Update a workspace member's role or status (ADMIN+)."""
    ws, caller_role = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    if member_user_id == ws.owner_id:
        raise AppError(
            code="CANNOT_MODIFY_PRIMARY_OWNER",
            message="The primary workspace owner cannot be demoted or revoked.",
            status_code=400,
        )

    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == member_user_id,
        )
    )
    target_user = db.get(User, member_user_id)
    if member is None or target_user is None:
        raise AppError(
            code="MEMBER_NOT_FOUND",
            message="Workspace member not found.",
            status_code=404,
        )

    if normalize_role(member.role) == "OWNER" and caller_role != "OWNER":
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message="Only an OWNER can modify another OWNER's membership.",
            status_code=403,
        )

    old_role = member.role
    old_status = member.status
    if payload.role is not None:
        new_role = normalize_role(payload.role)
        if new_role == "OWNER" and caller_role != "OWNER":
            raise AppError(
                code="INSUFFICIENT_ROLE",
                message="Only an OWNER can assign the OWNER role.",
                status_code=403,
            )
        member.role = new_role

    if payload.status is not None:
        member.status = payload.status

    db.add(member)
    record_audit_event(
        db,
        workspace_id=ws.id,
        actor=current_user.email,
        action="member_permission_changed",
        detail={
            "member_user_id": member_user_id,
            "member_email": target_user.email,
            "old_role": old_role,
            "new_role": member.role,
            "old_status": old_status,
            "new_status": member.status,
        },
    )
    db.commit()
    db.refresh(member)
    return _to_member_response(member, target_user)


@router.delete(
    "/{workspace_id}/members/{member_user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_workspace_member(
    workspace_id: str,
    member_user_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Remove a member from a workspace (ADMIN+; cannot remove primary owner)."""
    ws, caller_role = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    if member_user_id == ws.owner_id:
        raise AppError(
            code="CANNOT_REMOVE_PRIMARY_OWNER",
            message="The primary workspace owner cannot be removed.",
            status_code=400,
        )

    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == ws.id,
            WorkspaceMember.user_id == member_user_id,
        )
    )
    if member is None:
        raise AppError(
            code="MEMBER_NOT_FOUND",
            message="Workspace member not found.",
            status_code=404,
        )
    if normalize_role(member.role) == "OWNER" and caller_role != "OWNER":
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message="Only an OWNER can remove another OWNER.",
            status_code=403,
        )

    target_user = db.get(User, member_user_id)
    db.delete(member)
    record_audit_event(
        db,
        workspace_id=ws.id,
        actor=current_user.email,
        action="member_removed",
        detail={
            "member_user_id": member_user_id,
            "member_email": target_user.email if target_user else "",
            "previous_role": member.role,
        },
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/audit-logs", response_model=list[AuditLogResponse])
def list_workspace_audit_logs(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditLogResponse]:
    """List secret-redacted workspace audit logs (requires ADMIN+ role)."""
    ws, _ = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.workspace_id == ws.id)
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    out: list[AuditLogResponse] = []
    for row in rows:
        try:
            detail_obj = json.loads(row.detail_json or "{}")
            if not isinstance(detail_obj, dict):
                detail_obj = {}
        except (TypeError, ValueError):
            detail_obj = {}
        out.append(
            AuditLogResponse(
                id=row.id,
                workspace_id=row.workspace_id,
                actor=row.actor,
                action=row.action,
                detail=detail_obj,
                created_at=row.created_at,
            )
        )
    return out
