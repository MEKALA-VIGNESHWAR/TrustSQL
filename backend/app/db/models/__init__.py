"""Modular SQLAlchemy 2.0 ORM models package (100% backward-compatible re-exports)."""

from app.db.base import Base
from app.db.models.ask import (
    Clarification,
    Feedback,
    InsightRecord,
    PinnedQuery,
    QueryCache,
    QueryCandidate,
    QueryLog,
    VerifiedExample,
)
from app.db.models.auth import AuditLog, User, Workspace, WorkspaceMember
from app.db.models.bi import (
    BackgroundJob,
    Dashboard,
    DashboardWidget,
    ReportExecution,
    SavedQuery,
    ScheduledReport,
)
from app.db.models.eval import EvalResultRow, EvalRun
from app.db.models.semantic import SemanticLayerVersion
from app.db.models.sources import DataSource, SchemaMetadata, UploadedDataset

__all__ = [
    "AuditLog",
    "BackgroundJob",
    "Base",
    "Clarification",
    "Dashboard",
    "DashboardWidget",
    "DataSource",
    "EvalResultRow",
    "EvalRun",
    "Feedback",
    "InsightRecord",
    "PinnedQuery",
    "QueryCache",
    "QueryCandidate",
    "QueryLog",
    "ReportExecution",
    "SavedQuery",
    "ScheduledReport",
    "SchemaMetadata",
    "SemanticLayerVersion",
    "UploadedDataset",
    "User",
    "VerifiedExample",
    "Workspace",
    "WorkspaceMember",
]
