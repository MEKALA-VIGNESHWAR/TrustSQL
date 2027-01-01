"""Data source, schema metadata, and uploaded dataset ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models._common import _utcnow, _uuid

if TYPE_CHECKING:
    from app.db.models.auth import Workspace


class DataSource(Base):
    """Registered target database source scoped to a workspace."""

    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    catalog_id: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    dialect: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_dsn: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="verified", nullable=False)
    schema_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    staging_schema: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    workspace: Mapped[Workspace] = relationship(back_populates="data_sources")
    schema_metadata: Mapped[SchemaMetadata | None] = relationship(
        back_populates="source", uselist=False, cascade="all, delete-orphan"
    )


class SchemaMetadata(Base):
    """Persisted schema discovery, column profiles, and inferred entity drafts."""

    __tablename__ = "schema_metadata"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    schema_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    send_sample_values: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tables_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    relationships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    entity_drafts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    schema_changed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    affected_definitions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    profiled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    source: Mapped[DataSource] = relationship(back_populates="schema_metadata")


class UploadedDataset(Base):
    """Uploaded CSV/XLSX/JSON/ZIP dataset staged in an isolated per-workspace schema/db."""

    __tablename__ = "uploaded_datasets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    sheet_names_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    selected_sheet: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    table_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    staging_schema: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="uploaded", nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    profile_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    analytics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
