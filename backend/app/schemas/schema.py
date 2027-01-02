"""Pydantic schemas for schema discovery, column profiling, and entity drafts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ColumnProfile(BaseModel):
    """Discovered column metadata and data-quality profile."""

    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool
    null_pct: float = Field(ge=0.0, le=100.0)
    unique_pct: float = Field(ge=0.0, le=100.0)
    sample_values: list[str] = Field(default_factory=list)
    # Additive (Track D D2/D3): human-readable name + discovered role.
    display_name: str = ""
    column_role: Literal["measure", "dimension", "date", "identifier", "text"] = "text"
    pk_candidate: bool = False


class TableProfile(BaseModel):
    """Discovered table metadata with row count and column profiles."""

    name: str
    schema_name: str = "public"
    row_count: int = Field(ge=0)
    columns: list[ColumnProfile] = Field(default_factory=list)
    # Additive (Track D D3): discovered table role & persisted user description.
    table_role: Literal["fact", "dimension"] = "dimension"
    description: str = ""


class SuggestedQuestionsResponse(BaseModel):
    """Dataset-specific suggested questions (additive Track D response)."""

    source_id: str
    questions: list[str] = Field(default_factory=list)


class RelationshipProfile(BaseModel):
    """Foreign key, user-confirmed, or inferred join relationship between two tables."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    origin: Literal["enforced", "user_confirmed", "inferred"]
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class EntityDraft(BaseModel):
    """System-inferred entity draft labeled inferred until user confirms."""

    table_name: str
    entity_name: str
    role: Literal["fact", "dimension"]
    status: Literal["inferred", "needs_review", "confirmed"] = "inferred"
    summary: str


class SchemaDiscoveryResponse(BaseModel):
    """Full schema discovery and profiling payload for a data source."""

    source_id: str
    workspace_id: str
    schema_hash: str
    send_sample_values: bool
    schema_changed: bool
    affected_definitions: list[str] = Field(default_factory=list)
    tables: list[TableProfile] = Field(default_factory=list)
    relationships: list[RelationshipProfile] = Field(default_factory=list)
    entity_drafts: list[EntityDraft] = Field(default_factory=list)
    profiled_at: datetime


class SchemaProfileRequest(BaseModel):
    """Optional overrides when triggering a profile run."""

    include_samples: bool | None = None


class SchemaPrivacyUpdateRequest(BaseModel):
    """Toggle sample value sharing for a profiled source."""

    send_sample_values: bool


class TableDescriptionUpdateRequest(BaseModel):
    """Persist a user-edited description for a profiled table."""

    description: str = Field(max_length=2000)
