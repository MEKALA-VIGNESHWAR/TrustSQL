"""Pydantic schemas for file uploads, data-quality profiling, and staging import."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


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
    file_type: Literal["csv", "xlsx"]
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
