"""Add partial unique index for active background job idempotency.

Revision ID: 0014_active_job_idempotency
Revises: 0013_jobs_and_scheduled_reports
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_active_job_idempotency"
down_revision: str | Sequence[str] | None = "0013_jobs_and_scheduled_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create partial unique index enforcing active idempotency at the DB level."""
    op.create_index(
        "uq_background_jobs_active_idempotency",
        "background_jobs",
        ["workspace_id", "job_type", "idempotency_key"],
        unique=True,
        sqlite_where=sa.text("idempotency_key != '' AND status IN ('queued', 'running', 'succeeded')"),
        postgresql_where=sa.text("idempotency_key <> '' AND status IN ('queued', 'running', 'succeeded')"),
    )


def downgrade() -> None:
    """Drop partial unique index on background_jobs."""
    op.drop_index("uq_background_jobs_active_idempotency", table_name="background_jobs")
