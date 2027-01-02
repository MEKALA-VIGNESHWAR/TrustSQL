"""Add data_sources.staging_schema for per-dataset isolation.

Revision ID: 0009_datasource_staging_schema
Revises: 0008_eval_runs
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_datasource_staging_schema"
down_revision: str | Sequence[str] | None = "0008_eval_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add staging_schema column (empty string for non-uploaded sources)."""
    op.add_column(
        "data_sources",
        sa.Column("staging_schema", sa.String(length=80), nullable=False, server_default=""),
    )


def downgrade() -> None:
    """Drop staging_schema column."""
    op.drop_column("data_sources", "staging_schema")
