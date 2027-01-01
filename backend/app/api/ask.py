"""Ask pipeline API endpoints: ask, SSE stage events, polling, clarify, and cancel."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from openpyxl import Workbook  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, limiter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.cache import normalize_question
from app.core.errors import AppError
from app.core.jobs import job_manager
from app.core.permissions import WorkspaceRole, require_workspace_role
from app.core.pipeline import run_ask_pipeline
from app.core.uploads import neutralize_formula_cell
from app.core.usage import enforce_usage_quotas
from app.db.models import (
    BackgroundJob,
    Clarification,
    DataSource,
    QueryLog,
    User,
    Workspace,
)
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
        parent_query_id=payload.parent_query_id,
    )
    _audit_ask_outcome(
        db,
        workspace_id=payload.workspace_id,
        actor=current_user.email,
        resp=resp,
    )
    return resp


def _handle_ask_query_job(
    db: Session,
    job: BackgroundJob,
    payload: dict[str, object],
) -> dict[str, object]:
    """Durable worker handler executing an async Ask query with cancellation & retry safety."""
    query_id = str(payload.get("query_log_id", ""))
    workspace_id = str(payload.get("workspace_id", job.workspace_id))
    source_id = str(payload.get("source_id", ""))
    question = str(payload.get("question", ""))
    parent_query_id = (
        str(payload["parent_query_id"]) if payload.get("parent_query_id") else None
    )
    actor_email = str(payload.get("actor", "system"))

    bg_qlog = db.get(QueryLog, query_id)
    if bg_qlog is None:
        return {"query_log_id": query_id, "status": "missing"}
    if bg_qlog.cancelled or job.cancel_requested:
        return {"query_log_id": query_id, "status": "cancelled"}

    settings = job_manager.get_active_settings()
    llm_override = job_manager.get_llm_provider()
    resp = asyncio.run(
        run_ask_pipeline(
            db,
            settings=settings,
            workspace_id=workspace_id,
            source_id=source_id,
            question=question,
            llm_provider=llm_override,
            query_log=bg_qlog,
            parent_query_id=parent_query_id,
        )
    )
    if (
        resp.status == "error"
        and resp.error_code == "PIPELINE_ERROR"
        and not bg_qlog.cancelled
        and job.attempts < job.max_attempts
    ):
        bg_qlog.status = "running"
        bg_qlog.current_stage = "understanding"
        db.add(bg_qlog)
        db.commit()
        raise RuntimeError(resp.error_message or "Transient Ask pipeline failure")

    _audit_ask_outcome(
        db,
        workspace_id=workspace_id,
        actor=actor_email,
        resp=resp,
    )
    return {"query_log_id": resp.query_log_id, "status": resp.status}


def _handle_ask_query_job_failure(
    db: Session,
    job: BackgroundJob,
    payload: dict[str, object],
    error_message: str,
) -> None:
    """Ensure a permanently failed ask_query job never leaves QueryLog stuck in 'running'."""
    del job
    query_id = str(payload.get("query_log_id", ""))
    if not query_id:
        return
    qlog = db.get(QueryLog, query_id)
    if qlog is None or qlog.status != "running":
        return
    qlog.status = "error"
    qlog.current_stage = "done"
    failed_resp = AskResponse(
        status="error",
        query_log_id=qlog.id,
        error_code="JOB_FAILED",
        error_message=error_message or "Background query execution failed.",
        current_stage="done",
    )
    qlog.response_json = failed_resp.model_dump_json()
    db.add(qlog)


job_manager.register_handler("ask_query", _handle_ask_query_job)
job_manager.register_failure_handler("ask_query", _handle_ask_query_job_failure)


@router.post("/jobs", response_model=AskResponse, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("30/minute")
async def create_async_ask_job(
    request: Request,
    payload: AskRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_llm_provider_override)],
) -> AskResponse:
    """Create a durable persisted Ask query job executed via JobManager (ANALYST+)."""
    del request
    _require_workspace_access(db, payload.workspace_id, current_user, min_role="ANALYST")
    enforce_usage_quotas(db, workspace_id=payload.workspace_id, settings=settings)

    src = db.scalar(
        select(DataSource).where(
            DataSource.id == payload.connection_id,
            DataSource.workspace_id == payload.workspace_id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )

    qlog = QueryLog(
        workspace_id=payload.workspace_id,
        source_id=src.id,
        question=payload.question.strip(),
        normalized_question=normalize_question(payload.question),
        status="running",
        current_stage="understanding",
    )
    db.add(qlog)
    db.commit()
    db.refresh(qlog)

    query_id = qlog.id
    job_manager.configure_settings(settings)
    job_manager.configure_llm_provider(llm_override)
    job_manager.enqueue(
        db,
        app_db_url=settings.app_db_url,
        workspace_id=payload.workspace_id,
        job_type="ask_query",
        payload={
            "query_log_id": query_id,
            "workspace_id": payload.workspace_id,
            "source_id": payload.connection_id,
            "question": payload.question.strip(),
            "parent_query_id": payload.parent_query_id,
            "actor": current_user.email,
        },
        idempotency_key=f"ask:{query_id}",
        max_attempts=2,
        run_async=True,
    )
    return AskResponse(
        status="running",
        query_log_id=query_id,
        current_stage="understanding",
    )


@router.post("/stream")
@limiter.limit("30/minute")
async def stream_ask_question(
    request: Request,
    payload: AskRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    llm_override: Annotated[LLMProvider | None, Depends(get_llm_provider_override)],
) -> StreamingResponse:
    """Create a durable Ask job and immediately stream SSE stage & terminal events (ANALYST+)."""
    job_init = await create_async_ask_job(
        request=request,
        payload=payload,
        current_user=current_user,
        settings=settings,
        db=db,
        llm_override=llm_override,
    )
    return await stream_ask_events(
        query_id=job_init.query_log_id,
        request=request,
        current_user=current_user,
        db=db,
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
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StreamingResponse:
    """Stream SSE stage transitions, heartbeats, and terminal result until done (VIEWER+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="VIEWER")

    async def _event_gen() -> AsyncIterator[str]:
        last_stage = ""
        seq = 0
        raw_last_id = (request.headers.get("last-event-id") or "").strip()
        if raw_last_id.isdigit():
            seq = int(raw_last_id)
        last_heartbeat = time.monotonic()
        deadline = time.monotonic() + 180.0

        while time.monotonic() < deadline:
            if await request.is_disconnected():
                break
            db.expire_all()
            current = db.get(QueryLog, qlog.id)
            if current is None:
                break
            if current.current_stage != last_stage:
                last_stage = current.current_stage
                seq += 1
                payload = json.dumps(
                    {
                        "query_log_id": current.id,
                        "stage": current.current_stage,
                        "status": current.status,
                    }
                )
                yield f"id: {seq}\nevent: stage\ndata: {payload}\n\n"
            if current.status != "running":
                seq += 1
                terminal_event = (
                    "cancelled"
                    if (current.cancelled and current.status == "error")
                    else ("error" if current.status in ("error", "blocked") else "complete")
                )
                final_payload = (
                    current.response_json
                    if current.response_json and current.response_json != "{}"
                    else json.dumps(
                        {
                            "query_log_id": current.id,
                            "status": current.status,
                            "current_stage": current.current_stage,
                        }
                    )
                )
                yield f"id: {seq}\nevent: {terminal_event}\ndata: {final_payload}\n\n"
                break
            if time.monotonic() - last_heartbeat >= 5.0:
                last_heartbeat = time.monotonic()
                yield ": heartbeat\n\n"
            await asyncio.sleep(0.15)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{query_id}/export")
def export_ask_result(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    export_format: Annotated[Literal["csv", "xlsx", "sql"], Query(alias="format")] = "csv",
) -> Response:
    """Export an authorized query result as formula-safe CSV, Excel (.xlsx), or SQL (VIEWER+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="VIEWER")
    if not qlog.response_json or qlog.response_json == "{}":
        raise AppError(
            code="EXPORT_NOT_READY",
            message="Query has not completed yet.",
            status_code=400,
        )

    resp = AskResponse.model_validate_json(qlog.response_json)
    safe_id = qlog.id[:12]

    if export_format == "sql":
        if not resp.sql:
            raise AppError(
                code="NO_SQL_AVAILABLE",
                message="This query has no validated SQL to export.",
                status_code=400,
            )
        sql_doc = (
            f"-- TrustSQL Export (query_id={qlog.id})\n"
            f"-- Question: {qlog.question.replace(chr(10), ' ')}\n\n"
            f"{resp.sql.rstrip(';')};\n"
        )
        return Response(
            content=sql_doc.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="trustsql_{safe_id}.sql"'},
        )

    if resp.answer is None or not resp.answer.columns:
        raise AppError(
            code="NO_DATA_TO_EXPORT",
            message="This query returned no tabular data to export.",
            status_code=400,
        )

    columns = resp.answer.columns
    rows = resp.answer.rows

    if export_format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([neutralize_formula_cell(c) for c in columns])
        for row in rows:
            writer.writerow([neutralize_formula_cell(row.get(c)) for c in columns])
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="trustsql_{safe_id}.csv"'},
        )

    # Excel (.xlsx) export
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "TrustSQL Result"
    ws.append([neutralize_formula_cell(c) for c in columns])
    for row in rows:
        ws.append([neutralize_formula_cell(row.get(c)) for c in columns])
    out = io.BytesIO()
    wb.save(out)
    return Response(
        content=out.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="trustsql_{safe_id}.xlsx"'},
    )


@router.post("/{query_id}/cancel", response_model=CancelResponse)
def cancel_ask_query(
    query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CancelResponse:
    """Cancel an in-flight query without overwriting already-completed results (ANALYST+)."""
    qlog = _get_accessible_query_log(db, query_id, current_user, min_role="ANALYST")
    if qlog.status in ("answered", "abstained", "blocked"):
        # Preserve terminal status and persisted response_json; never overwrite completed results
        return CancelResponse(
            query_log_id=qlog.id,
            status=qlog.status,
            cancelled=True,
        )
    qlog.cancelled = True
    if qlog.status == "running":
        qlog.status = "error"
        qlog.current_stage = "done"
        cancelled_payload = AskResponse(
            status="error",
            query_log_id=qlog.id,
            error_code="CANCELLED",
            error_message="Query was cancelled by user.",
            current_stage="done",
        )
        qlog.response_json = cancelled_payload.model_dump_json()
    db.add(qlog)
    db.commit()
    job_manager.cancel_by_idempotency_key(
        db,
        workspace_id=qlog.workspace_id,
        job_type="ask_query",
        idempotency_key=f"ask:{qlog.id}",
    )
    return CancelResponse(
        query_log_id=qlog.id,
        status=qlog.status,
        cancelled=qlog.cancelled,
    )
