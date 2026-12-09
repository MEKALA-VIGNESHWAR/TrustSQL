"""Create uploaded_datasets table.

Revision ID: 0004_uploaded_datasets
Revises: 0003_schema_metadata
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_uploaded_datasets"
down_revision: str | Sequence[str] | None = "0003_schema_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create uploaded_datasets table."""
    op.create_table(
        "uploaded_datasets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=16), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("sheet_names_json", sa.Text(), nullable=False),
        sa.Column("selected_sheet", sa.String(length=120), nullable=False),
        sa.Column("table_name", sa.String(length=120), nullable=False),
        sa.Column("staging_schema", sa.String(length=120), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("profile_json", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_uploaded_datasets_workspace_id"),
        "uploaded_datasets",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop uploaded_datasets table."""
    op.drop_index(op.f("ix_uploaded_datasets_workspace_id"), table_name="uploaded_datasets")
    op.drop_table("uploaded_datasets")
