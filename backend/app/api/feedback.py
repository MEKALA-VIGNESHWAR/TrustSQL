"""API endpoints for feedback, history, pins, deterministic insights, and usage metering."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from fastapi import status as http_status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret
from app.core.errors import AppError
from app.core.executor import execute_validated_query
from app.core.insights import generate_deterministic_insights
from app.core.permissions import WorkspaceRole, require_workspace_role
from app.core.retrieval import VerifiedExampleDoc, build_retriever
from app.core.usage import get_daily_usage
from app.core.validator import (
    default_schema_for_dialect,
    normalize_dialect,
    validate_sql,
)
from app.db.models import (
    AuditLog,
    DataSource,
    Feedback,
    InsightRecord,
    PinnedQuery,
    QueryLog,
    SchemaMetadata,
    UploadedDataset,
    User,
    VerifiedExample,
    Workspace,
)
from app.db.session import get_db
from app.schemas.engagement import (
    FeedbackCreateRequest,
    FeedbackResponse,
    FeedbackVerifyRequest,
    HistoryItem,
    HistoryResponse,
    InsightResponse,
    OverviewSummaryResponse,
    PinCreateRequest,
    PinResponse,
    UsageResponse,
)

router = APIRouter(tags=["engagement"])

logger = logging.getLogger("trustsql.api.feedback")


def _require_workspace(
    db: Session,
    workspace_id: str,
    user: User,
    min_role: WorkspaceRole = "VIEWER",
) -> Workspace:
    """Fetch workspace and enforce caller holds at least `min_role`."""
    ws, _ = require_workspace_role(db, workspace_id, user, min_role)
    return ws


def _require_source(db: Session, workspace_id: str, source_id: str) -> DataSource:
    """Fetch data source scoped to a workspace."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id, DataSource.workspace_id == workspace_id
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    return src


def _load_source_schema_allowlist(
    db: Session,
    settings: Settings,
    src: DataSource,
    *,
    existing_adapter: object | None = None,
) -> tuple[dict[str, set[str]] | None, str]:
    """Load allowed_schema and default_schema for a workspace DataSource."""
    default_schema = default_schema_for_dialect(
        normalize_dialect(src.dialect), src.staging_schema or None
    )
    meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == src.id,
            SchemaMetadata.workspace_id == src.workspace_id,
        )
    )
    if meta is not None:
        try:
            raw_tables = json.loads(meta.tables_json or "[]")
            if isinstance(raw_tables, list) and raw_tables:
                allowed: dict[str, set[str]] = {}
                for tbl in raw_tables:
                    if isinstance(tbl, dict) and isinstance(tbl.get("name"), str):
                        cols = {
                            str(c["name"])
                            for c in (tbl.get("columns") or [])
                            if isinstance(c, dict) and isinstance(c.get("name"), str)
                        }
                        allowed[tbl["name"]] = cols
                if allowed:
                    return allowed, default_schema
        except (TypeError, ValueError):
            pass

    from app.db.adapters.base import DataAdapter

    if isinstance(existing_adapter, DataAdapter):
        tables = existing_adapter.get_schema()
        return ({t.name: {c.name for c in t.columns} for t in tables}, default_schema)

    if not src.encrypted_dsn or not settings.encryption_key:
        return None, default_schema

    try:
        dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
        adapter = build_adapter(
            src.dialect,
            dsn,
            timeout_s=settings.query_timeout_s,
            schema=src.staging_schema or None,
        )
        try:
            tables = adapter.get_schema()
            return ({t.name: {c.name for c in t.columns} for t in tables}, default_schema)
        finally:
            adapter.close()
    except Exception:  # noqa: BLE001
        return None, default_schema


def _to_pin_response(pin: PinnedQuery) -> PinResponse:
    """Convert PinnedQuery ORM model to PinResponse."""
    return PinResponse(
        id=pin.id,
        workspace_id=pin.workspace_id,
        source_id=pin.source_id,
        query_log_id=pin.query_log_id,
        title=pin.title,
        sql=pin.sql,
        last_result=json.loads(pin.last_result_json or "{}"),
        last_refreshed_at=pin.last_refreshed_at,
        created_at=pin.created_at,
    )


@router.post("/feedback", response_model=FeedbackResponse)
def submit_feedback(
    payload: FeedbackCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FeedbackResponse:
    """Submit thumbs up/down feedback and optional corrected SQL (not yet verified)."""
    _require_workspace(db, payload.workspace_id, current_user, min_role="ANALYST")
    qlog = db.scalar(
        select(QueryLog).where(
            QueryLog.id == payload.query_log_id,
            QueryLog.workspace_id == payload.workspace_id,
        )
    )
    if qlog is None:
        raise AppError(code="QUERY_NOT_FOUND", message="Query log not found.", status_code=404)

    fb = Feedback(
        workspace_id=payload.workspace_id,
        query_log_id=qlog.id,
        rating=payload.rating,
        corrected_sql=payload.corrected_sql.strip() if payload.corrected_sql else None,
        comment=payload.comment,
        verified=False,
    )
    db.add(fb)
    db.add(
        AuditLog(
            workspace_id=payload.workspace_id,
            actor=current_user.email,
            action="feedback_submitted",
            detail_json=json.dumps({"query_log_id": qlog.id, "rating": payload.rating}),
        )
    )
    db.commit()
    db.refresh(fb)
    return FeedbackResponse(
        id=fb.id,
        workspace_id=fb.workspace_id,
        query_log_id=fb.query_log_id,
        rating=fb.rating,
        corrected_sql=fb.corrected_sql,
        comment=fb.comment,
        verified=fb.verified,
        created_at=fb.created_at,
    )


@router.post("/feedback/{feedback_id}/verify", response_model=FeedbackResponse)
def verify_feedback(
    feedback_id: str,
    payload: FeedbackVerifyRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> FeedbackResponse:
    """Explicitly verify feedback SQL and promote it to workspace-scoped verified_examples."""
    _require_workspace(db, payload.workspace_id, current_user, min_role="ADMIN")
    fb = db.scalar(
        select(Feedback).where(
            Feedback.id == feedback_id,
            Feedback.workspace_id == payload.workspace_id,
        )
    )
    if fb is None:
        raise AppError(code="FEEDBACK_NOT_FOUND", message="Feedback not found.", status_code=404)
    qlog = db.get(QueryLog, fb.query_log_id)
    if qlog is None:
        raise AppError(code="QUERY_NOT_FOUND", message="Query log not found.", status_code=404)

    sql_to_verify = (fb.corrected_sql or qlog.final_sql or "").strip()
    if not sql_to_verify:
        raise AppError(
            code="NO_SQL_TO_VERIFY",
            message="Feedback has no SQL to verify.",
            status_code=400,
        )

    src = _require_source(db, payload.workspace_id, qlog.source_id)
    dialect = normalize_dialect(src.dialect)
    allowed_schema, default_schema = _load_source_schema_allowlist(db, settings, src)
    vr, _ = validate_sql(
        sql_to_verify,
        dialect=dialect,
        allowed_schema=allowed_schema,
        default_schema=default_schema,
    )
    if not vr.valid:
        raise AppError(
            code="INVALID_VERIFIED_SQL",
            message="; ".join(vr.errors),
            status_code=400,
        )

    fb.verified = True
    db.add(fb)
    example = VerifiedExample(
        workspace_id=payload.workspace_id,
        source_id=qlog.source_id,
        question=qlog.question,
        sql=vr.sql,
        origin="feedback",
    )
    db.add(example)
    db.commit()
    db.refresh(fb)
    db.refresh(example)
    # Best-effort: make the verified example retrievable by future questions.
    try:
        retriever = build_retriever(
            settings.chroma_persist_dir,
            settings.embedding_model,
            preload_embeddings=settings.retrieval_preload_embeddings,
        )
        retriever.index_verified_examples(
            payload.workspace_id,
            qlog.source_id,
            [
                VerifiedExampleDoc(
                    example_id=str(example.id),
                    question=qlog.question,
                    sql=vr.sql,
                    is_benchmark=False,
                )
            ],
        )
    except Exception:
        logger.warning("Verified-example indexing failed", exc_info=True)
    return FeedbackResponse(
        id=fb.id,
        workspace_id=fb.workspace_id,
        query_log_id=fb.query_log_id,
        rating=fb.rating,
        corrected_sql=fb.corrected_sql,
        comment=fb.comment,
        verified=fb.verified,
        created_at=fb.created_at,
    )


@router.get(
    "/workspaces/{workspace_id}/overview",
    response_model=OverviewSummaryResponse,
)
def get_workspace_overview(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OverviewSummaryResponse:
    """Aggregate workspace overview counts from real backend data."""
    _require_workspace(db, workspace_id, current_user)

    connected_sources = int(
        db.scalar(select(func.count(DataSource.id)).where(DataSource.workspace_id == workspace_id))
        or 0
    )
    uploaded_datasets = int(
        db.scalar(
            select(func.count(UploadedDataset.id)).where(UploadedDataset.workspace_id == workspace_id)
        )
        or 0
    )

    total_tables = 0
    total_records = 0
    meta_rows = db.scalars(
        select(SchemaMetadata).where(SchemaMetadata.workspace_id == workspace_id)
    ).all()
    for meta in meta_rows:
        try:
            tables = json.loads(meta.tables_json or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(tables, list):
            continue
        for table in tables:
            if not isinstance(table, dict):
                continue
            total_tables += 1
            row_count = table.get("row_count", 0)
            if isinstance(row_count, (int, float)):
                total_records += int(row_count)

    return OverviewSummaryResponse(
        connected_sources=connected_sources,
        total_tables=total_tables,
        total_records=total_records,
        uploaded_datasets=uploaded_datasets,
    )


@router.get("/history", response_model=HistoryResponse)
def get_history(
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    status: str | None = None,
    source_id: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> HistoryResponse:
    """Return paginated query history scoped to a workspace with optional filters."""
    _require_workspace(db, workspace_id, current_user)
    filters = [QueryLog.workspace_id == workspace_id]
    if status:
        filters.append(QueryLog.status == status)
    if source_id:
        filters.append(QueryLog.source_id == source_id)

    total = int(db.scalar(select(func.count(QueryLog.id)).where(*filters)) or 0)
    rows = db.scalars(
        select(QueryLog)
        .where(*filters)
        .order_by(QueryLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return HistoryResponse(
        items=[
            HistoryItem(
                id=r.id,
                workspace_id=r.workspace_id,
                source_id=r.source_id,
                question=r.question,
                status=r.status,
                final_sql=r.final_sql,
                confidence_score=r.confidence_score,
                confidence_label=r.confidence_label,
                latency_ms=r.latency_ms,
                cost_usd=r.cost_usd,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.delete(
    "/history/{query_id}",
    status_code=http_status.HTTP_204_NO_CONTENT,
)
def delete_history_entry(
    query_id: str,
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a workspace-scoped query history record (ADMIN+)."""
    _require_workspace(db, workspace_id, current_user, min_role="ADMIN")
    qlog = db.scalar(
        select(QueryLog).where(
            QueryLog.id == query_id,
            QueryLog.workspace_id == workspace_id,
        )
    )
    if qlog is None:
        raise AppError(
            code="QUERY_NOT_FOUND",
            message="Query history record not found in this workspace.",
            status_code=404,
        )
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="query_history_deleted",
        detail={"query_log_id": qlog.id},
    )
    db.delete(qlog)
    db.commit()
    return Response(status_code=http_status.HTTP_204_NO_CONTENT)


@router.post("/pins", response_model=PinResponse)
def create_pin(
    payload: PinCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> PinResponse:
    """Create a pinned query after validating its SQL."""
    _require_workspace(db, payload.workspace_id, current_user, min_role="ANALYST")
    src = _require_source(db, payload.workspace_id, payload.source_id)
    dialect = normalize_dialect(src.dialect)
    allowed_schema, default_schema = _load_source_schema_allowlist(db, settings, src)
    vr, _ = validate_sql(
        payload.sql,
        dialect=dialect,
        allowed_schema=allowed_schema,
        default_schema=default_schema,
    )
    if not vr.valid:
        raise AppError(code="INVALID_PIN_SQL", message="; ".join(vr.errors), status_code=400)

    pin = PinnedQuery(
        workspace_id=payload.workspace_id,
        source_id=payload.source_id,
        query_log_id=payload.query_log_id,
        title=payload.title,
        sql=vr.sql,
    )
    db.add(pin)
    db.commit()
    db.refresh(pin)
    return _to_pin_response(pin)


@router.get("/pins", response_model=list[PinResponse])
def list_pins(
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[PinResponse]:
    """List pinned queries for a workspace."""
    _require_workspace(db, workspace_id, current_user)
    rows = db.scalars(
        select(PinnedQuery)
        .where(PinnedQuery.workspace_id == workspace_id)
        .order_by(PinnedQuery.created_at.desc())
    ).all()
    return [_to_pin_response(r) for r in rows]


@router.post("/pins/{pin_id}/refresh", response_model=PinResponse)
def refresh_pin(
    pin_id: str,
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> PinResponse:
    """Re-validate and safely re-execute a pinned query on every refresh."""
    _require_workspace(db, workspace_id, current_user, min_role="ANALYST")
    pin = db.scalar(
        select(PinnedQuery).where(
            PinnedQuery.id == pin_id, PinnedQuery.workspace_id == workspace_id
        )
    )
    if pin is None:
        raise AppError(code="PIN_NOT_FOUND", message="Pinned query not found.", status_code=404)

    src = _require_source(db, workspace_id, pin.source_id)
    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(src.dialect, dsn, timeout_s=settings.query_timeout_s, schema=src.staging_schema or None)
    try:
        dialect = adapter.get_dialect()
        allowed_schema, default_schema = _load_source_schema_allowlist(
            db, settings, src, existing_adapter=adapter
        )
        vr, vq = validate_sql(
            pin.sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            row_limit=settings.row_limit,
            cost_threshold=settings.cost_threshold,
        )
        if not vr.valid or vq is None:
            raise AppError(
                code="PIN_VALIDATION_FAILED",
                message="; ".join(vr.errors),
                status_code=400,
            )
        outcome = execute_validated_query(
            adapter, vq, timeout_s=settings.query_timeout_s, row_limit=settings.row_limit
        )
        pin.last_result_json = json.dumps(
            {
                "columns": outcome.result.columns,
                "rows": outcome.result.rows,
                "row_count": len(outcome.result.rows),
                "truncated": outcome.result.truncated,
            },
            default=str,
        )
        pin.last_refreshed_at = datetime.now(UTC)
        db.add(pin)
        db.commit()
        db.refresh(pin)
        return _to_pin_response(pin)
    finally:
        adapter.close()


@router.post("/insights/generate", response_model=list[InsightResponse])
def generate_insights(
    workspace_id: Annotated[str, Query(min_length=1)],
    source_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> list[InsightResponse]:
    """Generate deterministic insights (behind insights_enabled feature flag)."""
    if not settings.insights_enabled:
        raise AppError(
            code="FEATURE_DISABLED",
            message="Deterministic insights are disabled by server configuration.",
            status_code=403,
        )
    _require_workspace(db, workspace_id, current_user, min_role="ANALYST")
    src = _require_source(db, workspace_id, source_id)
    schema_meta = db.scalar(
        select(SchemaMetadata).where(
            SchemaMetadata.source_id == src.id,
            SchemaMetadata.workspace_id == workspace_id,
        )
    )
    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(src.dialect, dsn, timeout_s=settings.query_timeout_s, schema=src.staging_schema or None)
    try:
        items = generate_deterministic_insights(
            db,
            workspace_id=workspace_id,
            source_id=src.id,
            adapter=adapter,
            schema_meta=schema_meta,
        )
        return [
            InsightResponse(
                id=i.id,
                workspace_id=i.workspace_id,
                source_id=i.source_id,
                kind=i.kind,
                title=i.title,
                summary=i.summary,
                metric_value=i.metric_value,
                evidence_sql=i.evidence_sql,
                created_at=i.created_at,
            )
            for i in items
        ]
    finally:
        adapter.close()


@router.get("/insights", response_model=list[InsightResponse])
def list_insights(
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> list[InsightResponse]:
    """List persisted insights for a workspace."""
    if not settings.insights_enabled:
        return []
    _require_workspace(db, workspace_id, current_user)
    rows = db.scalars(
        select(InsightRecord)
        .where(InsightRecord.workspace_id == workspace_id)
        .order_by(InsightRecord.created_at.desc())
    ).all()
    return [
        InsightResponse(
            id=i.id,
            workspace_id=i.workspace_id,
            source_id=i.source_id,
            kind=i.kind,
            title=i.title,
            summary=i.summary,
            metric_value=i.metric_value,
            evidence_sql=i.evidence_sql,
            created_at=i.created_at,
        )
        for i in rows
    ]


@router.get("/usage", response_model=UsageResponse)
def get_usage(
    workspace_id: Annotated[str, Query(min_length=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> UsageResponse:
    """Return daily question quota and LLM budget usage for a workspace."""
    _require_workspace(db, workspace_id, current_user)
    return get_daily_usage(db, workspace_id=workspace_id, settings=settings)
