"""Evaluation harness API endpoints backed by a bounded thread pool."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.permissions import WorkspaceRole, require_workspace_role
from app.db.models import EvalResultRow, EvalRun, User, Workspace
from app.db.session import get_db, get_session_factory
from app.llm import LLMProvider, build_llm_provider
from app.schemas.eval import EvalRunCreateRequest, EvalRunResponse

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval.harness import (  # type: ignore[import-not-found]
    evaluate_dataset_offline,
    evaluate_dataset_with_pipeline,
    run_configs_a_to_f,
    write_eval_reports,
)
from eval.registry import EvalDatasetError, resolve_dataset  # type: ignore[import-not-found]

router = APIRouter(prefix="/eval", tags=["eval"])
_EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="trustsql-eval")


def get_eval_llm_provider_override() -> LLMProvider | None:
    """Dependency hook allowing tests to inject a deterministic LLMProvider for eval runs."""
    return None


def _has_configured_llm(settings: Settings, llm_override: LLMProvider | None) -> bool:
    """Return True when a live/injected LLM provider can generate predictions."""
    if llm_override is not None:
        return True
    prov = settings.llm_provider.strip().lower()
    if prov in ("ollama", "fake"):
        return True
    if prov == "gemini":
        return bool(settings.gemini_api_key or settings.llm_api_key)
    if prov == "openai":
        return bool(settings.openai_api_key or settings.llm_api_key)
    return bool(settings.llm_api_key)


def _require_workspace(
    db: Session,
    workspace_id: str,
    user: User,
    min_role: WorkspaceRole = "ADMIN",
) -> Workspace:
    """Fetch workspace and enforce caller holds at least `min_role`."""
    ws, _ = require_workspace_role(db, workspace_id, user, min_role)
    return ws


def _to_run_response(run: EvalRun) -> EvalRunResponse:
    """Serialize EvalRun ORM model to EvalRunResponse."""
    return EvalRunResponse(
        id=run.id,
        workspace_id=run.workspace_id,
        name=run.name,
        dataset=run.dataset,
        config_key=run.config_key,
        status=run.status,
        summary=json.loads(run.summary_json or "{}"),
        report_paths=json.loads(run.report_paths_json or "{}"),
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _execute_eval_job(
    *,
    run_id: str,
    app_db_url: str,
    dataset: str,
    config_key: str,
    split: str | None,
    settings: Settings,
    llm_override: LLMProvider | None = None,
) -> None:
    """Execute evaluation job in bounded threadpool using the real TrustSQL pipeline when configured."""
    session_factory = get_session_factory(app_db_url)
    with session_factory() as db:
        run = db.get(EvalRun, run_id)
        if run is None:
            return
        run.status = "running"
        db.add(run)
        db.commit()

        try:
            resolved = resolve_dataset(
                dataset,
                split=split,
                root_dir=ROOT_DIR,
                require_databases=True,
            )
            items = resolved.items

            if _has_configured_llm(settings, llm_override):
                provider = llm_override or build_llm_provider(settings)
                summary, outcomes = evaluate_dataset_with_pipeline(
                    items,
                    llm_provider=provider,
                    settings=settings,
                    config_key=config_key,
                )
                ablation = None
            elif settings.app_env == "test":
                # Deterministic test mode without API key: run offline harness honestly
                # with predictions=None (gold SQL is NEVER used as prediction).
                summary, outcomes = evaluate_dataset_offline(items, config_key=config_key)
                ablation = run_configs_a_to_f(items) if items else None
            else:
                raise RuntimeError(
                    "Evaluation requires a configured LLM provider API key (or LLM_PROVIDER=ollama). "
                    "Gold SQL is never used as a model prediction."
                )

            report_paths = write_eval_reports(
                run_name=f"{run.name}_{run.id[:8]}",
                dataset=dataset,
                summary=summary,
                outcomes=outcomes,
                ablation_summaries=ablation,
                reports_dir=ROOT_DIR / "eval" / "reports",
            )

            for o in outcomes:
                db.add(
                    EvalResultRow(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        question_id=o.question_id,
                        category=o.category,
                        split=o.split,
                        status=o.status,
                        correct=o.correct,
                        confidence=o.confidence,
                        latency_ms=o.latency_ms,
                        cost_usd=o.cost_usd,
                        error_type=o.error_type,
                    )
                )

            run.status = "completed"
            run.summary_json = json.dumps(summary)
            run.report_paths_json = json.dumps(report_paths)
            run.finished_at = datetime.now(UTC)
            db.add(run)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            run.status = "failed"
            run.summary_json = json.dumps(
                {"error": type(exc).__name__, "message": str(exc)[:300]}
            )
            run.finished_at = datetime.now(UTC)
            db.add(run)
            db.commit()


@router.post("/run", response_model=EvalRunResponse)
def start_eval_run(
    payload: EvalRunCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_eval_llm_provider_override)],
) -> EvalRunResponse:
    """Start an evaluation run as a persisted background job."""
    _require_workspace(db, payload.workspace_id, current_user)
    try:
        resolve_dataset(
            payload.dataset,
            split=payload.split,
            root_dir=ROOT_DIR,
            require_databases=True,
        )
    except EvalDatasetError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=400) from exc

    if settings.app_env != "test" and not _has_configured_llm(settings, llm_override):
        raise AppError(
            code="EVAL_LLM_NOT_CONFIGURED",
            message=(
                "Evaluation requires a configured LLM provider API key (or LLM_PROVIDER=ollama). "
                "Gold SQL is never used as a model prediction."
            ),
            status_code=400,
        )
    run = EvalRun(
        workspace_id=payload.workspace_id,
        name=payload.name,
        dataset=payload.dataset,
        config_key=payload.config_key,
        status="queued",
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    _EVAL_EXECUTOR.submit(
        _execute_eval_job,
        run_id=run.id,
        app_db_url=settings.app_db_url,
        dataset=payload.dataset,
        config_key=payload.config_key,
        split=payload.split,
        settings=settings,
        llm_override=llm_override,
    )
    return _to_run_response(run)


@router.get("/runs", response_model=list[EvalRunResponse])
def list_eval_runs(
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[EvalRunResponse]:
    """List evaluation runs for a workspace."""
    _require_workspace(db, workspace_id, current_user)
    rows = db.scalars(
        select(EvalRun)
        .where(EvalRun.workspace_id == workspace_id)
        .order_by(EvalRun.started_at.desc())
    ).all()
    return [_to_run_response(r) for r in rows]


@router.get("/runs/{run_id}", response_model=EvalRunResponse)
def get_eval_run(
    run_id: str,
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> EvalRunResponse:
    """Fetch a single evaluation run and its summary metrics."""
    _require_workspace(db, workspace_id, current_user)
    run = db.scalar(
        select(EvalRun).where(EvalRun.id == run_id, EvalRun.workspace_id == workspace_id)
    )
    if run is None:
        raise AppError(code="EVAL_RUN_NOT_FOUND", message="Evaluation run not found.", status_code=404)
    return _to_run_response(run)
