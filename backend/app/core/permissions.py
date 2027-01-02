"""Central workspace membership and role-based access control (RBAC) service.

Roles (ascending privilege):
- VIEWER: View authorized workspaces, dashboards, reports, sources, datasets, history, definitions.
- ANALYST: Query approved datasets (/api/ask), create pins/feedback/insights, create/edit dashboards & reports.
- ADMIN: Manage members (up to ADMIN), data sources, dataset uploads/deletions, semantic definitions, eval runs.
- OWNER: Full workspace control including workspace deletion and OWNER role assignment.
"""

from __future__ import annotations

from typing import Literal, cast

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.models import User, Workspace, WorkspaceMember

WorkspaceRole = Literal["OWNER", "ADMIN", "ANALYST", "VIEWER"]
MembershipStatus = Literal["active", "revoked"]

ROLE_RANK: dict[WorkspaceRole, int] = {
    "VIEWER": 1,
    "ANALYST": 2,
    "ADMIN": 3,
    "OWNER": 4,
}


def normalize_role(raw_role: str) -> WorkspaceRole:
    """Validate and normalize a role string into a canonical WorkspaceRole."""
    upper = raw_role.strip().upper()
    if upper not in ROLE_RANK:
        raise AppError(
            code="INVALID_ROLE",
            message=f"Invalid workspace role '{raw_role}'. Must be OWNER, ADMIN, ANALYST, or VIEWER.",
            status_code=400,
        )
    return cast(WorkspaceRole, upper)


def has_min_role(actual_role: WorkspaceRole, min_role: WorkspaceRole) -> bool:
    """Return True if `actual_role` meets or exceeds `min_role`."""
    return ROLE_RANK[actual_role] >= ROLE_RANK[min_role]


def ensure_owner_membership(db: Session, workspace: Workspace) -> WorkspaceMember:
    """Ensure the workspace's primary owner has an active OWNER row in workspace_members."""
    existing = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.user_id == workspace.owner_id,
        )
    )
    if existing is None:
        existing = WorkspaceMember(
            workspace_id=workspace.id,
            user_id=workspace.owner_id,
            role="OWNER",
            status="active",
        )
        db.add(existing)
        db.flush()
    elif existing.role != "OWNER" or existing.status != "active":
        existing.role = "OWNER"
        existing.status = "active"
        db.add(existing)
        db.flush()
    return existing


def resolve_workspace_membership(
    db: Session,
    workspace_id: str,
    user: User,
) -> tuple[Workspace, WorkspaceRole]:
    """Verify workspace existence and caller's active membership, returning (workspace, role)."""
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise AppError(
            code="WORKSPACE_NOT_FOUND",
            message="Workspace not found.",
            status_code=404,
        )

    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if member is not None:
        if member.status != "active":
            raise AppError(
                code="WORKSPACE_FORBIDDEN",
                message="Your membership in this workspace has been revoked.",
                status_code=403,
            )
        return workspace, normalize_role(member.role)

    if workspace.owner_id == user.id:
        ensure_owner_membership(db, workspace)
        return workspace, "OWNER"

    raise AppError(
        code="WORKSPACE_FORBIDDEN",
        message="You do not have access to this workspace.",
        status_code=403,
    )


def require_workspace_role(
    db: Session,
    workspace_id: str,
    user: User,
    min_role: WorkspaceRole = "VIEWER",
) -> tuple[Workspace, WorkspaceRole]:
    """Verify caller has an active membership in `workspace_id` with at least `min_role`."""
    workspace, actual_role = resolve_workspace_membership(db, workspace_id, user)
    if not has_min_role(actual_role, min_role):
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message=f"This action requires at least {min_role} role in the workspace (your role: {actual_role}).",
            status_code=403,
        )
    return workspace, actual_role


def list_accessible_workspaces(
    db: Session,
    user: User,
) -> list[tuple[Workspace, WorkspaceRole]]:
    """List all workspaces where `user` is owner or active member, with effective role."""
    active_memberships = {
        m.workspace_id: normalize_role(m.role)
        for m in db.scalars(
            select(WorkspaceMember).where(
                WorkspaceMember.user_id == user.id,
                WorkspaceMember.status == "active",
            )
        ).all()
    }
    revoked_ws_ids = set(
        db.scalars(
            select(WorkspaceMember.workspace_id).where(
                WorkspaceMember.user_id == user.id,
                WorkspaceMember.status != "active",
            )
        ).all()
    )

    conditions = [Workspace.owner_id == user.id]
    if active_memberships:
        conditions.append(Workspace.id.in_(list(active_memberships.keys())))

    rows = db.scalars(
        select(Workspace).where(or_(*conditions)).order_by(Workspace.created_at.asc())
    ).all()

    result: list[tuple[Workspace, WorkspaceRole]] = []
    for ws in rows:
        if ws.owner_id == user.id:
            result.append((ws, "OWNER"))
        elif ws.id in active_memberships and ws.id not in revoked_ws_ids:
            result.append((ws, active_memberships[ws.id]))
    return result
