"""SQLAlchemy 2.0 ORM models for TrustSQL application tables."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _uuid() -> str:
    """Return a new UUID4 string."""
    return str(uuid4())


class User(Base):
    """Registered TrustSQL user account."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    workspaces: Mapped[list["Workspace"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class Workspace(Base):
    """Tenant workspace owned by a user; all workspace resources scope by workspace_id."""

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    owner: Mapped[User] = relationship(back_populates="workspaces")
    data_sources: Mapped[list["DataSource"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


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
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    workspace: Mapped[Workspace] = relationship(back_populates="data_sources")
    schema_metadata: Mapped["SchemaMetadata | None"] = relationship(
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
    """Uploaded CSV/XLSX dataset staged in an isolated per-workspace schema/db."""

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
    profile_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class SemanticLayerVersion(Base):
    """Versioned semantic layer JSON stored in the app DB (single source of truth)."""

    __tablename__ = "semantic_layer_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_sources.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="inferred", nullable=False)
    definition_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_by: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
