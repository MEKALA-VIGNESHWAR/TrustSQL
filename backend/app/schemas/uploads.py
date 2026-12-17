"""Pydantic schemas for file uploads, data-quality profiling, and staging import."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.schema import RelationshipProfile, TableProfile


class UploadColumnProfile(BaseModel):
    """Data-quality summary for a single uploaded column."""

    name: str
    original_name: str
    inferred_type: str
    null_count: int = Field(ge=0)
    null_pct: float = Field(ge=0.0, le=100.0)
    # Additive (Track D D2): coercion outcome for this column.
    converted_type: str = ""
    conversion_failures: int = Field(default=0, ge=0)
    date_ambiguous: bool = False


class DatasetQualityProfile(BaseModel):
    """Data-quality profile computed before importing into staging."""

    row_count: int = Field(ge=0)
    duplicate_rows: int = Field(ge=0)
    columns: list[UploadColumnProfile] = Field(default_factory=list)


class DatasetResponse(BaseModel):
    """Uploaded dataset metadata (never exposes internal server file paths)."""

    id: str
    workspace_id: str
    original_filename: str
    file_type: Literal["csv", "xlsx", "json", "zip"]
    sheet_names: list[str] = Field(default_factory=list)
    selected_sheet: str = ""
    table_name: str = ""
    staging_schema: str = ""
    source_id: str | None = None
    status: str
    row_count: int = 0
    profile: DatasetQualityProfile | None = None
    created_at: datetime


class DatasetProfileRequest(BaseModel):
    """Optional sheet selection when profiling an uploaded workbook."""

    sheet_name: str | None = Field(default=None, max_length=120)


class DatasetImportRequest(BaseModel):
    """Parameters for importing a profiled dataset into workspace staging."""

    sheet_name: str | None = Field(default=None, max_length=120)
    table_name: str | None = Field(default=None, min_length=1, max_length=60)


class ZipFileSummary(BaseModel):
    """Per-file extraction and staging summary inside a ZIP dataset bundle."""

    filename: str
    table_name: str
    file_type: Literal["csv", "xlsx", "json"]
    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)


class ZipSkippedFile(BaseModel):
    """Unsupported or malformed file skipped during ZIP extraction."""

    filename: str
    reason: str


class ZipUploadResponse(BaseModel):
    """Unified multi-file ZIP upload, profiling, and relationship-detection result."""

    dataset: DatasetResponse
    source_id: str
    files_processed: list[ZipFileSummary] = Field(default_factory=list)
    skipped_files: list[ZipSkippedFile] = Field(default_factory=list)
    tables: list[TableProfile] = Field(default_factory=list)
    relationships: list[RelationshipProfile] = Field(default_factory=list)


class ReviewedRelationship(BaseModel):
    """User-reviewed relationship between two tables in an uploaded ZIP dataset."""

    from_table: str = Field(..., min_length=1, max_length=120)
    from_column: str = Field(..., min_length=1, max_length=120)
    to_table: str = Field(..., min_length=1, max_length=120)
    to_column: str = Field(..., min_length=1, max_length=120)
    cardinality: Literal["one_to_many", "many_to_one", "one_to_one"] = "many_to_one"
    confirmed: bool = True


class ZipRelationshipReviewRequest(BaseModel):
    """Confirm, edit, or reject detected relationships for a ZIP dataset."""

    relationships: list[ReviewedRelationship] = Field(default_factory=list)
