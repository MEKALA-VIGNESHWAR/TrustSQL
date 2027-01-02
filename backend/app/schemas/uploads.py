"""Pydantic schemas for file uploads, data-quality profiling, and staging import."""

from datetime import datetime
from typing import Any, Literal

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
    detected_encoding: str = ""
    detected_delimiter: str = ""
    warnings: list[str] = Field(default_factory=list)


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
    file_size_bytes: int = 0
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


class HistogramBin(BaseModel):
    """Histogram bin for a numerical column."""

    label: str
    low: float
    high: float
    count: int = Field(ge=0)


class NumericColumnStats(BaseModel):
    """Summary statistics and distribution for a numerical column."""

    column: str
    count: int = Field(ge=0)
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    median: float | None = None
    std: float | None = None
    q1: float | None = None
    q3: float | None = None
    outlier_count: int = Field(default=0, ge=0)
    histogram: list[HistogramBin] = Field(default_factory=list)


class CategoryFrequency(BaseModel):
    """Frequency and share of one categorical value."""

    value: str
    count: int = Field(ge=0)
    pct: float = Field(ge=0.0, le=100.0)


class CategoricalColumnStats(BaseModel):
    """Frequency distribution for a categorical/text column."""

    column: str
    unique_count: int = Field(ge=0)
    top_values: list[CategoryFrequency] = Field(default_factory=list)


class CorrelationMatrix(BaseModel):
    """Pearson correlation matrix across numerical columns."""

    columns: list[str] = Field(default_factory=list)
    matrix: list[list[float]] = Field(default_factory=list)


class DatasetColumnOverview(BaseModel):
    """Per-column overview combining type, nulls, and uniqueness."""

    name: str
    original_name: str
    data_type: str
    null_count: int = Field(ge=0)
    null_pct: float = Field(ge=0.0, le=100.0)
    unique_count: int = Field(ge=0)
    unique_pct: float = Field(ge=0.0, le=100.0)


class DatasetAnalytics(BaseModel):
    """Complete statistical, categorical, correlation, and overview analytics."""

    file_name: str
    file_size_bytes: int = Field(ge=0)
    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    duplicate_rows: int = Field(ge=0)
    total_null_cells: int = Field(ge=0)
    chunked_streaming: bool = False
    columns: list[DatasetColumnOverview] = Field(default_factory=list)
    numeric_stats: list[NumericColumnStats] = Field(default_factory=list)
    categorical_stats: list[CategoricalColumnStats] = Field(default_factory=list)
    correlation: CorrelationMatrix | None = None
    computed_at: datetime


class DatasetPreviewResponse(BaseModel):
    """Paginated, searchable preview rows for an uploaded dataset."""

    dataset_id: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    total_rows: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)


class DatasetTableRenameRequest(BaseModel):
    """Request payload for renaming a staged dataset table."""

    new_name: str = Field(..., min_length=1, max_length=60)


class DatasetDetailResponse(BaseModel):
    """Full dataset record, computed analytics, tables, relationships, and initial preview page."""

    dataset: DatasetResponse
    analytics: DatasetAnalytics | None = None
    preview: DatasetPreviewResponse | None = None
    tables: list[TableProfile] = Field(default_factory=list)
    relationships: list[RelationshipProfile] = Field(default_factory=list)
