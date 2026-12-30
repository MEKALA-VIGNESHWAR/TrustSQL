"""Add saved_queries, dashboards, and dashboard_widgets tables.

Revision ID: 0012_saved_queries_and_dashboards
Revises: 0011_workspace_rbac_and_audit
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_saved_queries_and_dashboards"
down_revision: str | Sequence[str] | None = "0011_workspace_rbac_and_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create saved_queries, dashboards, and dashboard_widgets tables."""
    op.create_table(
        "saved_queries",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_id",
            sa.String(length=36),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "query_log_id",
            sa.String(length=36),
            sa.ForeignKey("query_logs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("question", sa.Text(), nullable=False, server_default=""),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("default_chart_type", sa.String(length=24), nullable=False, server_default="table"),
        sa.Column("date_column", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_saved_queries_workspace_id", "saved_queries", ["workspace_id"])
    op.create_index("ix_saved_queries_source_id", "saved_queries", ["source_id"])

    op.create_table(
        "dashboards",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_shared", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("layout_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dashboards_workspace_id", "dashboards", ["workspace_id"])

    op.create_table(
        "dashboard_widgets",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.String(length=36),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dashboard_id",
            sa.String(length=36),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "saved_query_id",
            sa.String(length=36),
            sa.ForeignKey("saved_queries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "source_id",
            sa.String(length=36),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("widget_type", sa.String(length=24), nullable=False, server_default="bar"),
        sa.Column("inline_sql", sa.Text(), nullable=False, server_default=""),
        sa.Column("chart_config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width_cols", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("last_result_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("last_executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dashboard_widgets_workspace_id", "dashboard_widgets", ["workspace_id"])
    op.create_index("ix_dashboard_widgets_dashboard_id", "dashboard_widgets", ["dashboard_id"])
    op.create_index("ix_dashboard_widgets_saved_query_id", "dashboard_widgets", ["saved_query_id"])
    op.create_index("ix_dashboard_widgets_source_id", "dashboard_widgets", ["source_id"])


def downgrade() -> None:
    """Drop dashboard_widgets, dashboards, and saved_queries tables."""
    op.drop_index("ix_dashboard_widgets_source_id", table_name="dashboard_widgets")
    op.drop_index("ix_dashboard_widgets_saved_query_id", table_name="dashboard_widgets")
    op.drop_index("ix_dashboard_widgets_dashboard_id", table_name="dashboard_widgets")
    op.drop_index("ix_dashboard_widgets_workspace_id", table_name="dashboard_widgets")
    op.drop_table("dashboard_widgets")
    op.drop_index("ix_dashboards_workspace_id", table_name="dashboards")
    op.drop_table("dashboards")
    op.drop_index("ix_saved_queries_source_id", table_name="saved_queries")
    op.drop_index("ix_saved_queries_workspace_id", table_name="saved_queries")
    op.drop_table("saved_queries")
