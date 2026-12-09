"""Create data_sources table.

Revision ID: 0002_data_sources
Revises: 0001_users_workspaces
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_data_sources"
down_revision: str | Sequence[str] | None = "0001_users_workspaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create data_sources table."""
    op.create_table(
        "data_sources",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("catalog_id", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("dialect", sa.String(length=32), nullable=False),
        sa.Column("encrypted_dsn", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("schema_hash", sa.String(length=64), nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_data_sources_workspace_id"),
        "data_sources",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop data_sources table."""
    op.drop_index(op.f("ix_data_sources_workspace_id"), table_name="data_sources")
    op.drop_table("data_sources")
