"""Create schema_metadata table.

Revision ID: 0003_schema_metadata
Revises: 0002_data_sources
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_schema_metadata"
down_revision: str | Sequence[str] | None = "0002_data_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create schema_metadata table."""
    op.create_table(
        "schema_metadata",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("schema_hash", sa.String(length=64), nullable=False),
        sa.Column("send_sample_values", sa.Boolean(), nullable=False),
        sa.Column("tables_json", sa.Text(), nullable=False),
        sa.Column("relationships_json", sa.Text(), nullable=False),
        sa.Column("entity_drafts_json", sa.Text(), nullable=False),
        sa.Column("schema_changed", sa.Boolean(), nullable=False),
        sa.Column("affected_definitions_json", sa.Text(), nullable=False),
        sa.Column("profiled_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_schema_metadata_source_id"),
        "schema_metadata",
        ["source_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_schema_metadata_workspace_id"),
        "schema_metadata",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop schema_metadata table."""
    op.drop_index(op.f("ix_schema_metadata_workspace_id"), table_name="schema_metadata")
    op.drop_index(op.f("ix_schema_metadata_source_id"), table_name="schema_metadata")
    op.drop_table("schema_metadata")
