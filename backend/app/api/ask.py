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
from app.core.audit import record_audit_event
from app.core.errors import AppError
from app.core.permissions import WorkspaceRole, require_workspace_role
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


def _require_workspace_access(
    db: Session,
    workspace_id: str,
    user: User,
    min_role: WorkspaceRole = "ANALYST",
) -> Workspace:
    """Fetch workspace and verify caller holds at least `min_role`."""
    workspace, _ = require_workspace_role(db, workspace_id, user, min_role)
    return workspace


def _get_accessible_query_log(
    db: Session,
    query_id: str,
    user: User,
    min_role: WorkspaceRole = "VIEWER",
) -> QueryLog:
    """Fetch a QueryLog and verify caller holds at least `min_role` on its workspace."""
    qlog = db.get(QueryLog, query_id)
    if qlog is None:
        raise AppError(
            code="QUERY_NOT_FOUND",
            message="Query not found.",
            status_code=404,
        )
    _require_workspace_access(db, qlog.workspace_id, user, min_role=min_role)
    return qlog


def _audit_ask_outcome(
    db: Session,
    *,
    workspace_id: str,
    actor: str,
    resp: AskResponse,
) -> None:
    """Record query_executed or query_rejected audit trail without logging raw result rows."""
    action = (
        "query_rejected"
        if resp.status in ("blocked", "abstained", "error")
        else "query_executed"
    )
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=actor,
        action=action,
        detail={
            "query_log_id": resp.query_log_id,
            "status": resp.status,
            "tables_used": resp.tables_used,
            "row_count": resp.answer.row_count if resp.answer else 0,
            "blocked_reason_class": resp.blocked_reason_class,
        },
        commit=True,
    )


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
    """Run the TrustSQL Ask pipeline for a plain-English business question (ANALYST+)."""
    del request
    _require_workspace_access(db, payload.workspace_id, current_user, min_role="ANALYST")
    resp = await run_ask_pipeline(
        db,
        settings=settings,
        workspace_id=payload.workspace_id,
        source_id=payload.connection_id,
        question=payload.question,
        llm_provider=llm_override,
    )
    _audit_ask_outcome(
        db,
        workspace_id=payload.workspace_id,
        actor=current_user.email,
        resp=resp,
    )
    return resp


@router.post("/clarify", response_model=AskResponse)
async def clarify_question(
    payload: AskClarifyRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_llm_provider_override)],
) -> AskResponse:
    """Submit a clarification answer and resume the query without re-triggering clarification."""
    _require_workspace_access(db, payload.workspace_id, current_user, min_role="ANALYST")
    qlog = _get_accessible_query_log(
        db, payload.query_log_id, current_user, min_role="ANALYST"
    )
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

    resp = await run_ask_pipeline(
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
    _audit_ask_outcome(
        db,
        workspace_id=qlog.workspace_id,
        actor=current_user.email,
        resp=resp,
    )
    return resp


@router.get("/{query_id}", response_model=AskResponse)
def get_ask_state(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AskResponse:
    """Polling fallback returning persisted query state and final AskResponse (VIEWER+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="VIEWER")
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
    """Stream SSE stage events for an Ask query until it reaches a terminal state (VIEWER+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="VIEWER")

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
    """Mark an in-flight query as cancelled (ANALYST+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="ANALYST")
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
