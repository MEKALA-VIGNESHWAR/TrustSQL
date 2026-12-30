"""Add workspace_members RBAC table and nullable/indexed audit_log columns.

Revision ID: 0011_workspace_rbac_and_audit
Revises: 0010_dataset_analytics
Create Date: 2026-12-26
"""

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision: str = "0011_workspace_rbac_and_audit"
down_revision: str | Sequence[str] | None = "0010_dataset_analytics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create workspace_members, backfill existing workspace owners, and update audit_log."""
    op.create_table(
        "workspace_members",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=24), nullable=False, server_default="VIEWER"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member_user"),
    )
    op.create_index(
        "ix_workspace_members_workspace_id",
        "workspace_members",
        ["workspace_id"],
    )
    op.create_index(
        "ix_workspace_members_user_id",
        "workspace_members",
        ["user_id"],
    )

    conn = op.get_bind()
    ws_rows = conn.execute(
        sa.text("SELECT id, owner_id, created_at FROM workspaces")
    ).fetchall()
    for ws_id, owner_id, created_at in ws_rows:
        conn.execute(
            sa.text(
                "INSERT INTO workspace_members (id, workspace_id, user_id, role, status, created_at) "
                "VALUES (:id, :ws_id, :u_id, 'OWNER', 'active', :created_at)"
            ),
            {
                "id": str(uuid4()),
                "ws_id": ws_id,
                "u_id": owner_id,
                "created_at": created_at,
            },
        )

    with op.batch_alter_table("audit_log") as batch_op:
        batch_op.alter_column(
            "workspace_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
    op.create_index("ix_audit_log_action", "audit_log", ["action"])


def downgrade() -> None:
    """Revert audit_log changes and drop workspace_members."""
    op.drop_index("ix_audit_log_action", table_name="audit_log")
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM audit_log WHERE workspace_id IS NULL"))
    with op.batch_alter_table("audit_log") as batch_op:
        batch_op.alter_column(
            "workspace_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
    op.drop_index("ix_workspace_members_user_id", table_name="workspace_members")
    op.drop_index("ix_workspace_members_workspace_id", table_name="workspace_members")
    op.drop_table("workspace_members")
