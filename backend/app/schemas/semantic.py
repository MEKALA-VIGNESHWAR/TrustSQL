"""Pydantic schemas for the versioned semantic layer."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DefinitionStatus = Literal["inferred", "needs_review", "confirmed"]


class SemanticMetricDef(BaseModel):
    """Canonical business metric definition."""

    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    sql_expression: str = Field(..., min_length=1)
    table_name: str = ""
    filters: str = ""
    synonyms: list[str] = Field(default_factory=list)
    status: DefinitionStatus = "inferred"


class SemanticDimensionDef(BaseModel):
    """Canonical business dimension definition."""

    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=120)
    table_name: str
    column_name: str
    synonyms: list[str] = Field(default_factory=list)
    status: DefinitionStatus = "inferred"


class SemanticRelationshipDef(BaseModel):
    """Semantic join relationship (only confirmed joins are approved for SQL)."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    origin: Literal["enforced", "user_confirmed", "inferred", "manual"] = "inferred"
    status: DefinitionStatus = "inferred"


class SemanticGlossaryDef(BaseModel):
    """Business glossary term mapped to a metric, dimension, or filter."""

    term: str = Field(..., min_length=1, max_length=120)
    definition: str
    maps_to: str = ""
    synonyms: list[str] = Field(default_factory=list)
    status: DefinitionStatus = "inferred"


class SemanticLayerPayload(BaseModel):
    """Full semantic layer definition stored as versioned JSON in the database."""

    metrics: list[SemanticMetricDef] = Field(default_factory=list)
    dimensions: list[SemanticDimensionDef] = Field(default_factory=list)
    relationships: list[SemanticRelationshipDef] = Field(default_factory=list)
    glossary: list[SemanticGlossaryDef] = Field(default_factory=list)


class SemanticLayerVersionResponse(BaseModel):
    """Versioned semantic layer returned by API."""

    id: str
    workspace_id: str
    source_id: str
    version: int
    status: DefinitionStatus
    approved_count: int
    unverified_count: int
    layer: SemanticLayerPayload
    created_by: str
    created_at: datetime


class MetricTestRequest(BaseModel):
    """Payload for POST .../semantic/test-metric."""

    sql_expression: str = Field(..., min_length=1)
    table_name: str = ""
    filters: str = ""


class MetricTestResponse(BaseModel):
    """Result of validating and executing a metric expression."""

    valid: bool
    sql: str
    sample_value: str | None = None
    execution_ms: float = 0.0
    reason: str = ""


class SemanticYamlPayload(BaseModel):
    """YAML import/export payload (for portability; DB remains single source of truth)."""

    yaml_text: str = Field(..., min_length=1)
