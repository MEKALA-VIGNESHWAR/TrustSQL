"""Ask pipeline API endpoints: ask, SSE stage events, polling, clarify, and cancel."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, limiter
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.pipeline import run_ask_pipeline
from app.db.models import Clarification, QueryLog, User, Workspace
from app.db.session import get_db
from app.llm import LLMProvider
from app.schemas.ask import (
    AskClarifyRequest,
    AskRequest,
    AskResponse,
    CancelResponse,
)

router = APIRouter(prefix="/ask", tags=["ask"])


def get_llm_provider_override() -> LLMProvider | None:
    """Dependency hook allowing tests to inject a FakeLLMProvider cleanly."""
    return None


def _get_owned_workspace(db: Session, workspace_id: str, user: User) -> Workspace:
    """Fetch workspace and verify caller ownership."""
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise AppError(
            code="WORKSPACE_NOT_FOUND",
            message="Workspace not found.",
            status_code=404,
        )
    if workspace.owner_id != user.id:
        raise AppError(
            code="WORKSPACE_FORBIDDEN",
            message="You do not have access to this workspace.",
            status_code=403,
        )
    return workspace


def _get_owned_query_log(db: Session, query_id: str, user: User) -> QueryLog:
    """Fetch a QueryLog and verify workspace ownership."""
    qlog = db.get(QueryLog, query_id)
    if qlog is None:
        raise AppError(
            code="QUERY_NOT_FOUND",
            message="Query not found.",
            status_code=404,
        )
    _get_owned_workspace(db, qlog.workspace_id, user)
    return qlog


@router.post("", response_model=AskResponse)
@limiter.limit("30/minute")
async def ask_question(
    request: Request,
    payload: AskRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_llm_provider_override)],
) -> AskResponse:
    """Run the TrustSQL Ask pipeline for a plain-English business question."""
    del request
    _get_owned_workspace(db, payload.workspace_id, current_user)
    return await run_ask_pipeline(
        db,
        settings=settings,
        workspace_id=payload.workspace_id,
        source_id=payload.connection_id,
        question=payload.question,
        llm_provider=llm_override,
    )


@router.post("/clarify", response_model=AskResponse)
async def clarify_question(
    payload: AskClarifyRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_llm_provider_override)],
) -> AskResponse:
    """Submit a clarification answer and resume the query without re-triggering clarification."""
    _get_owned_workspace(db, payload.workspace_id, current_user)
    qlog = _get_owned_query_log(db, payload.query_log_id, current_user)
    if qlog.workspace_id != payload.workspace_id:
        raise AppError(
            code="WORKSPACE_FORBIDDEN",
            message="Query does not belong to this workspace.",
            status_code=403,
        )

    clar = db.scalar(
        select(Clarification)
        .where(
            Clarification.query_log_id == qlog.id,
            Clarification.workspace_id == payload.workspace_id,
        )
        .order_by(Clarification.created_at.desc())
    )
    answer_text = (payload.free_text or "").strip()
    if not answer_text and clar is not None:
        options = json.loads(clar.options_json)
        if payload.selected_option_id:
            for opt in options:
                if opt.get("id") == payload.selected_option_id:
                    answer_text = f"{opt.get('label', '')}: {opt.get('meaning', '')}"
                    break
        elif payload.use_default and options:
            opt = options[0]
            answer_text = f"{opt.get('label', '')}: {opt.get('meaning', '')}"

    if not answer_text:
        answer_text = payload.selected_option_id or "Use recommended default."

    if clar is not None:
        clar.user_answer = answer_text
        clar.resolved = True
        db.add(clar)
        db.commit()

    return await run_ask_pipeline(
        db,
        settings=settings,
        workspace_id=qlog.workspace_id,
        source_id=qlog.source_id,
        question=qlog.question,
        llm_provider=llm_override,
        query_log=qlog,
        clarification_answer=answer_text,
        resolved_clarification=True,
    )


@router.get("/{query_id}", response_model=AskResponse)
def get_ask_state(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AskResponse:
    """Polling fallback returning persisted query state and final AskResponse."""
    qlog = _get_owned_query_log(db, query_id, current_user)
    if qlog.response_json and qlog.response_json != "{}":
        return AskResponse.model_validate_json(qlog.response_json)
    return AskResponse(
        status=qlog.status,  # type: ignore[arg-type]
        query_log_id=qlog.id,
        current_stage=qlog.current_stage,
    )


@router.get("/{query_id}/events")
async def stream_ask_events(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StreamingResponse:
    """Stream SSE stage events for an Ask query until it reaches a terminal state."""
    qlog = _get_owned_query_log(db, query_id, current_user)

    async def _event_gen() -> AsyncIterator[str]:
        last_stage = ""
        for _ in range(30):
            db.expire_all()
            current = db.get(QueryLog, qlog.id)
            if current is None:
                break
            if current.current_stage != last_stage:
                last_stage = current.current_stage
                payload = json.dumps(
                    {
                        "query_log_id": current.id,
                        "stage": current.current_stage,
                        "status": current.status,
                    }
                )
                yield f"event: stage\ndata: {payload}\n\n"
            if current.status != "running":
                break
            await asyncio.sleep(0.1)

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.post("/{query_id}/cancel", response_model=CancelResponse)
def cancel_ask_query(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CancelResponse:
    """Mark an in-flight query as cancelled."""
    qlog = _get_owned_query_log(db, query_id, current_user)
    qlog.cancelled = True
    if qlog.status == "running":
        qlog.status = "error"
        qlog.current_stage = "done"
    db.add(qlog)
    db.commit()
    return CancelResponse(
        query_log_id=qlog.id,
        status=qlog.status,
        cancelled=qlog.cancelled,
    )
