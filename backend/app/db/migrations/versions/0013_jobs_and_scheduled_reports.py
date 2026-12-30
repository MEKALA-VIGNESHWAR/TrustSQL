"""Add background_jobs, scheduled_reports, and report_executions tables.

Revision ID: 0013_jobs_and_scheduled_reports
Revises: 0012_saved_queries_and_dashboards
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_jobs_and_scheduled_reports"
down_revision: str | Sequence[str] | None = "0012_saved_queries_and_dashboards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create background_jobs, scheduled_reports, and report_executions tables."""
    op.create_table(
        "background_jobs",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("result_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_background_jobs_workspace_id", "background_jobs", ["workspace_id"])
    op.create_index("ix_background_jobs_job_type", "background_jobs", ["job_type"])
    op.create_index("ix_background_jobs_idempotency_key", "background_jobs", ["idempotency_key"])
    op.create_index("ix_background_jobs_status", "background_jobs", ["status"])

    op.create_table(
        "scheduled_reports",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("target_type", sa.String(length=24), nullable=False, server_default="dashboard"),
        sa.Column(
            "dashboard_id",
            sa.String(length=36),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "saved_query_id",
            sa.String(length=36),
            sa.ForeignKey("saved_queries.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("frequency", sa.String(length=24), nullable=False, server_default="daily"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="UTC"),
        sa.Column("hour_local", sa.Integer(), nullable=False, server_default="9"),
        sa.Column("minute_local", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("day_of_week", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("day_of_month", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("recipients_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("channel", sa.String(length=24), nullable=False, server_default="email"),
        sa.Column("alert_condition_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_scheduled_reports_workspace_id", "scheduled_reports", ["workspace_id"])
    op.create_index("ix_scheduled_reports_dashboard_id", "scheduled_reports", ["dashboard_id"])
    op.create_index("ix_scheduled_reports_saved_query_id", "scheduled_reports", ["saved_query_id"])

    op.create_table(
        "report_executions",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            sa.String(length=36),
            sa.ForeignKey("scheduled_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            sa.String(length=36),
            sa.ForeignKey("background_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("trigger", sa.String(length=24), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
        sa.Column("delivery_channel", sa.String(length=24), nullable=False, server_default="email"),
        sa.Column("recipients_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("alert_triggered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("summary_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_report_executions_workspace_id", "report_executions", ["workspace_id"])
    op.create_index("ix_report_executions_report_id", "report_executions", ["report_id"])


def downgrade() -> None:
    """Drop report_executions, scheduled_reports, and background_jobs tables."""
    op.drop_index("ix_report_executions_report_id", table_name="report_executions")
    op.drop_index("ix_report_executions_workspace_id", table_name="report_executions")
    op.drop_table("report_executions")
    op.drop_index("ix_scheduled_reports_saved_query_id", table_name="scheduled_reports")
    op.drop_index("ix_scheduled_reports_dashboard_id", table_name="scheduled_reports")
    op.drop_index("ix_scheduled_reports_workspace_id", table_name="scheduled_reports")
    op.drop_table("scheduled_reports")
    op.drop_index("ix_background_jobs_status", table_name="background_jobs")
    op.drop_index("ix_background_jobs_idempotency_key", table_name="background_jobs")
    op.drop_index("ix_background_jobs_job_type", table_name="background_jobs")
    op.drop_index("ix_background_jobs_workspace_id", table_name="background_jobs")
    op.drop_table("background_jobs")
