"""Health and readiness check API endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.db.session import check_db_reachable, check_vector_store_ready
from app.schemas.health import (
    HealthResponse,
    ReadinessChecks,
    ReadyResponse,
    RuntimeSettingsResponse,
)

router = APIRouter(tags=["health"])


@router.get("/runtime", response_model=RuntimeSettingsResponse)
def get_runtime_settings(
    settings: Annotated[Settings, Depends(get_settings)],
) -> RuntimeSettingsResponse:
    """Return non-secret runtime execution limits and feature flags."""
    return RuntimeSettingsResponse(
        app_env=settings.app_env,
        auth_enabled=settings.auth_enabled,
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_model_fast=settings.llm_model_fast,
        num_candidates=settings.num_candidates,
        query_timeout_s=settings.query_timeout_s,
        row_limit=settings.row_limit,
        confidence_abstain=settings.confidence_abstain,
        send_sample_values=settings.send_sample_values,
        insights_enabled=settings.insights_enabled,
        daily_question_quota=settings.daily_question_quota,
        daily_llm_budget_usd=settings.daily_llm_budget_usd,
    )


@router.get("/health", response_model=HealthResponse)
def get_health(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return service liveness status."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse}},
)
def get_ready(
    settings: Annotated[Settings, Depends(get_settings)],
) -> ReadyResponse | JSONResponse:
    """Verify app DB, target DB (when configured), and vector store reachability."""
    app_db_ok = check_db_reachable(settings.app_db_url)
    target_db_ok = (
        check_db_reachable(settings.target_db_url) if settings.target_db_url else True
    )
    vector_ok = check_vector_store_ready(settings.chroma_persist_dir)

    all_ready = app_db_ok and target_db_ok and vector_ok
    payload = ReadyResponse(
        status="ready" if all_ready else "not_ready",
        checks=ReadinessChecks(
            app_db=app_db_ok,
            target_db=target_db_ok,
            vector_store=vector_ok,
        ),
    )
    if not all_ready:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
    return payload
