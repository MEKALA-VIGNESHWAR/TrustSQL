"""Add file_size_bytes and analytics_json to uploaded_datasets.

Revision ID: 0010_dataset_analytics
Revises: 0009_datasource_staging_schema
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_dataset_analytics"
down_revision: str | Sequence[str] | None = "0009_datasource_staging_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add file_size_bytes and analytics_json columns to uploaded_datasets."""
    op.add_column(
        "uploaded_datasets",
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "uploaded_datasets",
        sa.Column("analytics_json", sa.Text(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    """Remove file_size_bytes and analytics_json columns from uploaded_datasets."""
    op.drop_column("uploaded_datasets", "analytics_json")
    op.drop_column("uploaded_datasets", "file_size_bytes")
