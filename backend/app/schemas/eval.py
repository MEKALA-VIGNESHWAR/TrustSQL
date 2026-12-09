"""Pydantic v2 schemas for evaluation runs and results."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class EvalRunCreateRequest(BaseModel):
    """Request payload to start an evaluation run."""

    workspace_id: str = Field(..., min_length=1)
    name: str = Field(default="eval_run", min_length=1, max_length=120)
    dataset: Literal["demo_shop", "bird_dev", "spider_dev"] = "demo_shop"
    config_key: Literal["A", "B", "C", "D", "E", "F"] = "F"
    split: Literal["dev", "calibration", "test"] | None = None


class EvalRunResponse(BaseModel):
    """Persisted evaluation run status and summary metrics."""

    id: str
    workspace_id: str
    name: str
    dataset: str
    config_key: str
    status: str
    summary: dict[str, Any] = Field(default_factory=dict)
    report_paths: dict[str, str] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime | None = None
