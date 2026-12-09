"""Create semantic_layer_versions table.

Revision ID: 0005_semantic_layer
Revises: 0004_uploaded_datasets
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_semantic_layer"
down_revision: str | Sequence[str] | None = "0004_uploaded_datasets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create semantic_layer_versions table."""
    op.create_table(
        "semantic_layer_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_semantic_layer_versions_source_id"),
        "semantic_layer_versions",
        ["source_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_semantic_layer_versions_workspace_id"),
        "semantic_layer_versions",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop semantic_layer_versions table."""
    op.drop_index(
        op.f("ix_semantic_layer_versions_workspace_id"),
        table_name="semantic_layer_versions",
    )
    op.drop_index(
        op.f("ix_semantic_layer_versions_source_id"),
        table_name="semantic_layer_versions",
    )
    op.drop_table("semantic_layer_versions")
