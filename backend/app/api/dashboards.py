"""Saved Queries and Business Intelligence Dashboards CRUD & live execution APIs."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from typing import Annotated, cast

import sqlglot
from fastapi import APIRouter, Body, Depends, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlglot import exp

from app.api.deps import get_current_user
from app.api.feedback import _load_source_schema_allowlist
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret
from app.core.errors import AppError
from app.core.executor import execute_validated_query
from app.core.permissions import WorkspaceRole, has_min_role, require_workspace_role
from app.core.validator import (
    SQLDialect,
    normalize_dialect,
    to_sqlglot_dialect,
    validate_sql,
)
from app.db.models import (
    Dashboard,
    DashboardWidget,
    DataSource,
    SavedQuery,
    User,
)
from app.db.session import get_db
from app.schemas.dashboards import (
    DashboardCreateRequest,
    DashboardDetailResponse,
    DashboardExecuteRequest,
    DashboardSummaryResponse,
    DashboardUpdateRequest,
    DashboardWidgetResponse,
    SavedQueryCreateRequest,
    SavedQueryResponse,
    SavedQueryUpdateRequest,
    WidgetCreateRequest,
    WidgetReorderRequest,
    WidgetResultData,
    WidgetTypeLiteral,
    WidgetUpdateRequest,
)

router = APIRouter(tags=["dashboards"])

_SAFE_COL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,119}$")


def _require_source(db: Session, workspace_id: str, source_id: str) -> DataSource:
    """Fetch a workspace-scoped DataSource or raise 404."""
    src = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.workspace_id == workspace_id,
        )
    )
    if src is None:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Data source not found in this workspace.",
            status_code=404,
        )
    return src


def _check_dashboard_visibility(
    dash: Dashboard,
    user: User,
    role: WorkspaceRole,
    *,
    require_edit: bool = False,
) -> None:
    """Enforce sharing and edit permissions on a Dashboard."""
    if not dash.is_shared and dash.created_by != user.id and not has_min_role(role, "ADMIN"):
        raise AppError(
            code="DASHBOARD_FORBIDDEN",
            message="This dashboard is private.",
            status_code=403,
        )
    if require_edit and not has_min_role(role, "ANALYST"):
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message="Editing dashboards requires at least ANALYST role.",
            status_code=403,
        )


def _get_dashboard(
    db: Session,
    workspace_id: str,
    dashboard_id: str,
    user: User,
    min_role: WorkspaceRole = "VIEWER",
    *,
    require_edit: bool = False,
) -> tuple[Dashboard, WorkspaceRole]:
    """Load a workspace-scoped Dashboard and enforce visibility/edit permissions."""
    _ws, role = require_workspace_role(db, workspace_id, user, min_role)
    dash = db.scalar(
        select(Dashboard).where(
            Dashboard.id == dashboard_id,
            Dashboard.workspace_id == workspace_id,
        )
    )
    if dash is None:
        raise AppError(
            code="DASHBOARD_NOT_FOUND",
            message="Dashboard not found in this workspace.",
            status_code=404,
        )
    _check_dashboard_visibility(dash, user, role, require_edit=require_edit)
    return dash, role


def _validate_source_sql(
    db: Session,
    settings: Settings,
    src: DataSource,
    raw_sql: str,
) -> str:
    """Validate SQL against the source's schema allow-list and return canonical SQL."""
    dialect: SQLDialect = normalize_dialect(src.dialect)
    allowed_schema, default_schema = _load_source_schema_allowlist(db, settings, src)
    vr, _ = validate_sql(
        raw_sql,
        dialect=dialect,
        allowed_schema=allowed_schema,
        default_schema=default_schema,
        row_limit=settings.row_limit,
    )
    if not vr.valid:
        raise AppError(
            code="INVALID_DASHBOARD_SQL",
            message="; ".join(vr.errors),
            status_code=400,
        )
    return vr.sql


def _apply_ast_date_filter(
    base_sql: str,
    *,
    dialect: SQLDialect,
    date_column: str,
    date_from: date | None,
    date_to: date | None,
) -> str:
    """Safely inject ISO date predicates via SQLGlot AST (never string concatenation)."""
    if (date_from is None and date_to is None) or not date_column.strip():
        return base_sql
    col_clean = date_column.strip()
    if not _SAFE_COL_RE.match(col_clean):
        return base_sql

    sg_dialect = to_sqlglot_dialect(dialect)
    try:
        tree = sqlglot.parse_one(base_sql, read=sg_dialect)
        if not isinstance(tree, exp.Select):
            return base_sql
        predicates: list[exp.Expr] = []
        col_expr = exp.column(col_clean)
        if date_from is not None:
            predicates.append(
                exp.GTE(this=col_expr, expression=exp.Literal.string(date_from.isoformat()))
            )
        if date_to is not None:
            # Inclusive upper date bound covering timestamps on that date
            upper_str = f"{date_to.isoformat()} 23:59:59"
            predicates.append(
                exp.LTE(this=col_expr.copy(), expression=exp.Literal.string(upper_str))
            )
        for pred in predicates:
            tree = tree.where(pred)
        return tree.sql(dialect=sg_dialect)
    except Exception:  # noqa: BLE001
        return base_sql


def _execute_widget_live(
    db: Session,
    settings: Settings,
    widget: DashboardWidget,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> WidgetResultData:
    """Resolve widget SQL from SavedQuery (or inline_sql), re-validate, and execute read-only."""
    saved: SavedQuery | None = (
        db.get(SavedQuery, widget.saved_query_id) if widget.saved_query_id else None
    )
    effective_sql = (saved.sql if saved is not None else widget.inline_sql).strip()
    if not effective_sql:
        return WidgetResultData(error="Widget has no SQL query configured.")

    src = db.get(DataSource, widget.source_id)
    if src is None or src.workspace_id != widget.workspace_id:
        return WidgetResultData(error="Widget data source is no longer available.")

    chart_cfg = json.loads(widget.chart_config_json or "{}")
    date_col = str(
        chart_cfg.get("date_column")
        or (saved.date_column if saved is not None else "")
        or ""
    ).strip()

    dsn = decrypt_secret(src.encrypted_dsn, settings.encryption_key)
    adapter = build_adapter(
        src.dialect,
        dsn,
        timeout_s=settings.query_timeout_s,
        schema=src.staging_schema or None,
    )
    try:
        dialect = adapter.get_dialect()
        allowed_schema, default_schema = _load_source_schema_allowlist(
            db, settings, src, existing_adapter=adapter
        )
        candidate_sql = _apply_ast_date_filter(
            effective_sql,
            dialect=dialect,
            date_column=date_col,
            date_from=date_from,
            date_to=date_to,
        )
        vr, vq = validate_sql(
            candidate_sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            row_limit=settings.row_limit,
            cost_threshold=settings.cost_threshold,
        )
        if (not vr.valid or vq is None) and candidate_sql != effective_sql:
            # Fallback to unfiltered base query if date_column does not exist on this widget's table
            vr, vq = validate_sql(
                effective_sql,
                dialect=dialect,
                allowed_schema=allowed_schema,
                default_schema=default_schema,
                adapter=adapter,
                row_limit=settings.row_limit,
                cost_threshold=settings.cost_threshold,
            )
        if not vr.valid or vq is None:
            return WidgetResultData(error="; ".join(vr.errors))

        outcome = execute_validated_query(
            adapter,
            vq,
            timeout_s=settings.query_timeout_s,
            row_limit=settings.row_limit,
        )
        res_data = WidgetResultData(
            columns=outcome.result.columns,
            rows=outcome.result.rows,
            row_count=len(outcome.result.rows),
            truncated=outcome.result.truncated,
            execution_ms=outcome.result.execution_ms,
        )
        widget.last_result_json = res_data.model_dump_json()
        widget.last_executed_at = datetime.now(UTC)
        db.add(widget)
        return res_data
    except AppError as exc:
        return WidgetResultData(error=exc.message)
    finally:
        adapter.close()


def _to_saved_query_response(sq: SavedQuery) -> SavedQueryResponse:
    """Serialize SavedQuery ORM model."""
    return SavedQueryResponse(
        id=sq.id,
        workspace_id=sq.workspace_id,
        source_id=sq.source_id,
        query_log_id=sq.query_log_id,
        name=sq.name,
        description=sq.description,
        question=sq.question,
        sql=sq.sql,
        default_chart_type=cast(WidgetTypeLiteral, sq.default_chart_type),
        date_column=sq.date_column,
        created_by=sq.created_by,
        created_at=sq.created_at,
        updated_at=sq.updated_at,
    )


def _to_widget_response(db: Session, w: DashboardWidget) -> DashboardWidgetResponse:
    """Serialize DashboardWidget ORM model with resolved SQL and last result."""
    saved = db.get(SavedQuery, w.saved_query_id) if w.saved_query_id else None
    resolved_sql = saved.sql if saved is not None else w.inline_sql
    raw_res = json.loads(w.last_result_json or "{}")
    result_data = WidgetResultData.model_validate(raw_res) if raw_res else None
    return DashboardWidgetResponse(
        id=w.id,
        workspace_id=w.workspace_id,
        dashboard_id=w.dashboard_id,
        saved_query_id=w.saved_query_id,
        source_id=w.source_id,
        title=w.title,
        widget_type=cast(WidgetTypeLiteral, w.widget_type),
        sql=resolved_sql,
        chart_config=json.loads(w.chart_config_json or "{}"),
        position=w.position,
        width_cols=w.width_cols,
        result=result_data,
        last_executed_at=w.last_executed_at,
        created_at=w.created_at,
        updated_at=w.updated_at,
    )


def _to_dashboard_detail(db: Session, dash: Dashboard) -> DashboardDetailResponse:
    """Serialize Dashboard and its ordered widgets."""
    widgets = db.scalars(
        select(DashboardWidget)
        .where(
            DashboardWidget.dashboard_id == dash.id,
            DashboardWidget.workspace_id == dash.workspace_id,
        )
        .order_by(DashboardWidget.position.asc(), DashboardWidget.created_at.asc())
    ).all()
    return DashboardDetailResponse(
        id=dash.id,
        workspace_id=dash.workspace_id,
        name=dash.name,
        description=dash.description,
        is_shared=dash.is_shared,
        layout=json.loads(dash.layout_json or "{}"),
        widgets=[_to_widget_response(db, w) for w in widgets],
        created_by=dash.created_by,
        created_at=dash.created_at,
        updated_at=dash.updated_at,
    )


# ---------------------------------------------------------------------------
# Saved Queries Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/saved-queries",
    response_model=list[SavedQueryResponse],
)
def list_saved_queries(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[SavedQueryResponse]:
    """List reusable saved queries in a workspace (VIEWER+)."""
    require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rows = db.scalars(
        select(SavedQuery)
        .where(SavedQuery.workspace_id == workspace_id)
        .order_by(SavedQuery.updated_at.desc())
    ).all()
    return [_to_saved_query_response(r) for r in rows]


@router.post(
    "/workspaces/{workspace_id}/saved-queries",
    response_model=SavedQueryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_saved_query(
    workspace_id: str,
    payload: SavedQueryCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> SavedQueryResponse:
    """Create a validated reusable SavedQuery (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    src = _require_source(db, workspace_id, payload.source_id)
    validated_sql = _validate_source_sql(db, settings, src, payload.sql)

    sq = SavedQuery(
        workspace_id=workspace_id,
        source_id=src.id,
        query_log_id=payload.query_log_id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        question=payload.question.strip(),
        sql=validated_sql,
        default_chart_type=payload.default_chart_type,
        date_column=payload.date_column.strip(),
        created_by=current_user.id,
    )
    db.add(sq)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="saved_query_created",
        detail={"name": sq.name, "source_id": src.id},
    )
    db.commit()
    db.refresh(sq)
    return _to_saved_query_response(sq)


@router.patch(
    "/workspaces/{workspace_id}/saved-queries/{saved_query_id}",
    response_model=SavedQueryResponse,
)
def update_saved_query(
    workspace_id: str,
    saved_query_id: str,
    payload: SavedQueryUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> SavedQueryResponse:
    """Update a reusable SavedQuery, re-validating SQL when changed (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    sq = db.scalar(
        select(SavedQuery).where(
            SavedQuery.id == saved_query_id,
            SavedQuery.workspace_id == workspace_id,
        )
    )
    if sq is None:
        raise AppError(
            code="SAVED_QUERY_NOT_FOUND",
            message="Saved query not found.",
            status_code=404,
        )

    if payload.sql is not None:
        src = _require_source(db, workspace_id, sq.source_id)
        sq.sql = _validate_source_sql(db, settings, src, payload.sql)
    if payload.name is not None:
        sq.name = payload.name.strip()
    if payload.description is not None:
        sq.description = payload.description.strip()
    if payload.question is not None:
        sq.question = payload.question.strip()
    if payload.default_chart_type is not None:
        sq.default_chart_type = payload.default_chart_type
    if payload.date_column is not None:
        sq.date_column = payload.date_column.strip()

    db.add(sq)
    db.commit()
    db.refresh(sq)
    return _to_saved_query_response(sq)


@router.delete(
    "/workspaces/{workspace_id}/saved-queries/{saved_query_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_saved_query(
    workspace_id: str,
    saved_query_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a SavedQuery (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    sq = db.scalar(
        select(SavedQuery).where(
            SavedQuery.id == saved_query_id,
            SavedQuery.workspace_id == workspace_id,
        )
    )
    if sq is None:
        raise AppError(
            code="SAVED_QUERY_NOT_FOUND",
            message="Saved query not found.",
            status_code=404,
        )
    db.delete(sq)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Dashboards & Widgets Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/dashboards",
    response_model=list[DashboardSummaryResponse],
)
def list_dashboards(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DashboardSummaryResponse]:
    """List dashboards visible to the caller in a workspace (VIEWER+)."""
    _ws, role = require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rows = db.scalars(
        select(Dashboard)
        .where(Dashboard.workspace_id == workspace_id)
        .order_by(Dashboard.updated_at.desc())
    ).all()

    visible: list[DashboardSummaryResponse] = []
    for d in rows:
        if not d.is_shared and d.created_by != current_user.id and not has_min_role(role, "ADMIN"):
            continue
        w_cnt = int(
            db.scalar(
                select(func.count(DashboardWidget.id)).where(
                    DashboardWidget.dashboard_id == d.id
                )
            )
            or 0
        )
        visible.append(
            DashboardSummaryResponse(
                id=d.id,
                workspace_id=d.workspace_id,
                name=d.name,
                description=d.description,
                is_shared=d.is_shared,
                widget_count=w_cnt,
                created_by=d.created_by,
                created_at=d.created_at,
                updated_at=d.updated_at,
            )
        )
    return visible


@router.post(
    "/workspaces/{workspace_id}/dashboards",
    response_model=DashboardDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_dashboard(
    workspace_id: str,
    payload: DashboardCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardDetailResponse:
    """Create a BI dashboard in the workspace (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    dash = Dashboard(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        is_shared=payload.is_shared,
        layout_json=json.dumps(payload.layout or {}),
        created_by=current_user.id,
    )
    db.add(dash)
    db.flush()
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_created",
        detail={"dashboard_id": dash.id, "name": dash.name, "is_shared": dash.is_shared},
    )
    db.commit()
    db.refresh(dash)
    return _to_dashboard_detail(db, dash)


@router.get(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}",
    response_model=DashboardDetailResponse,
)
def get_dashboard(
    workspace_id: str,
    dashboard_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardDetailResponse:
    """Fetch a dashboard and its ordered widgets (VIEWER+ respecting sharing)."""
    dash, _ = _get_dashboard(db, workspace_id, dashboard_id, current_user, "VIEWER")
    return _to_dashboard_detail(db, dash)


@router.patch(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}",
    response_model=DashboardDetailResponse,
)
def update_dashboard(
    workspace_id: str,
    dashboard_id: str,
    payload: DashboardUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardDetailResponse:
    """Rename, share/unshare, or save layout of a dashboard (ANALYST+)."""
    dash, _ = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )
    if payload.name is not None:
        dash.name = payload.name.strip()
    if payload.description is not None:
        dash.description = payload.description.strip()
    if payload.is_shared is not None:
        dash.is_shared = payload.is_shared
    if payload.layout is not None:
        dash.layout_json = json.dumps(payload.layout)

    db.add(dash)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_updated",
        detail={"dashboard_id": dash.id, "name": dash.name, "is_shared": dash.is_shared},
    )
    db.commit()
    db.refresh(dash)
    return _to_dashboard_detail(db, dash)


@router.delete(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_dashboard(
    workspace_id: str,
    dashboard_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a dashboard (creator with ANALYST+ or ADMIN+)."""
    dash, role = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )
    if dash.created_by != current_user.id and not has_min_role(role, "ADMIN"):
        raise AppError(
            code="INSUFFICIENT_ROLE",
            message="Only the dashboard creator or a workspace ADMIN can delete this dashboard.",
            status_code=403,
        )
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_deleted",
        detail={"dashboard_id": dash.id, "name": dash.name},
    )
    db.delete(dash)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets",
    response_model=DashboardWidgetResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_dashboard_widget(
    workspace_id: str,
    dashboard_id: str,
    payload: WidgetCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardWidgetResponse:
    """Add a widget referencing a SavedQuery (or validated SQL) and execute its initial live query."""
    dash, _ = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )

    saved_query: SavedQuery | None = None
    inline_sql = ""
    if payload.saved_query_id:
        saved_query = db.scalar(
            select(SavedQuery).where(
                SavedQuery.id == payload.saved_query_id,
                SavedQuery.workspace_id == workspace_id,
            )
        )
        if saved_query is None:
            raise AppError(
                code="SAVED_QUERY_NOT_FOUND",
                message="Referenced saved query not found in this workspace.",
                status_code=404,
            )
        source_id = saved_query.source_id
    else:
        if not payload.source_id or not (payload.sql or "").strip():
            raise AppError(
                code="MISSING_WIDGET_QUERY",
                message="Provide either saved_query_id or both source_id and sql.",
                status_code=400,
            )
        src = _require_source(db, workspace_id, payload.source_id)
        validated_sql = _validate_source_sql(db, settings, src, payload.sql or "")
        # Persist a reusable SavedQuery automatically so widgets never rely on static copied rows
        saved_query = SavedQuery(
            workspace_id=workspace_id,
            source_id=src.id,
            name=payload.title.strip(),
            sql=validated_sql,
            default_chart_type=payload.widget_type,
            date_column=str(payload.chart_config.get("date_column", "")).strip(),
            created_by=current_user.id,
        )
        db.add(saved_query)
        db.flush()
        source_id = src.id
        inline_sql = validated_sql

    max_pos = db.scalar(
        select(func.max(DashboardWidget.position)).where(
            DashboardWidget.dashboard_id == dash.id
        )
    )
    next_pos = int(max_pos if max_pos is not None else -1) + 1

    widget = DashboardWidget(
        workspace_id=workspace_id,
        dashboard_id=dash.id,
        saved_query_id=saved_query.id if saved_query else None,
        source_id=source_id,
        title=payload.title.strip(),
        widget_type=payload.widget_type,
        inline_sql=inline_sql,
        chart_config_json=json.dumps(payload.chart_config or {}),
        position=next_pos,
        width_cols=payload.width_cols,
    )
    db.add(widget)
    db.flush()

    _execute_widget_live(db, settings, widget)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_widget_added",
        detail={"dashboard_id": dash.id, "widget_id": widget.id, "widget_type": widget.widget_type},
    )
    db.commit()
    db.refresh(widget)
    return _to_widget_response(db, widget)


@router.patch(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets/{widget_id}",
    response_model=DashboardWidgetResponse,
)
def update_dashboard_widget(
    workspace_id: str,
    dashboard_id: str,
    widget_id: str,
    payload: WidgetUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardWidgetResponse:
    """Update a widget's title, chart type, layout width, or query (ANALYST+)."""
    dash, _ = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )
    widget = db.scalar(
        select(DashboardWidget).where(
            DashboardWidget.id == widget_id,
            DashboardWidget.dashboard_id == dash.id,
            DashboardWidget.workspace_id == workspace_id,
        )
    )
    if widget is None:
        raise AppError(
            code="WIDGET_NOT_FOUND",
            message="Widget not found on this dashboard.",
            status_code=404,
        )

    reexecute = False
    if payload.title is not None:
        widget.title = payload.title.strip()
    if payload.widget_type is not None:
        widget.widget_type = payload.widget_type
    if payload.width_cols is not None:
        widget.width_cols = payload.width_cols
    if payload.chart_config is not None:
        widget.chart_config_json = json.dumps(payload.chart_config)
    if payload.saved_query_id is not None:
        sq = db.scalar(
            select(SavedQuery).where(
                SavedQuery.id == payload.saved_query_id,
                SavedQuery.workspace_id == workspace_id,
            )
        )
        if sq is None:
            raise AppError(
                code="SAVED_QUERY_NOT_FOUND",
                message="Saved query not found.",
                status_code=404,
            )
        widget.saved_query_id = sq.id
        widget.source_id = sq.source_id
        reexecute = True
    elif payload.sql is not None:
        src = _require_source(db, workspace_id, widget.source_id)
        validated_sql = _validate_source_sql(db, settings, src, payload.sql)
        if widget.saved_query_id:
            sq = db.get(SavedQuery, widget.saved_query_id)
            if sq is not None and sq.workspace_id == workspace_id:
                sq.sql = validated_sql
                db.add(sq)
        widget.inline_sql = validated_sql
        reexecute = True

    db.add(widget)
    if reexecute:
        _execute_widget_live(db, settings, widget)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_widget_updated",
        detail={"dashboard_id": dash.id, "widget_id": widget.id},
    )
    db.commit()
    db.refresh(widget)
    return _to_widget_response(db, widget)


@router.post(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets/reorder",
    response_model=DashboardDetailResponse,
)
def reorder_dashboard_widgets(
    workspace_id: str,
    dashboard_id: str,
    payload: WidgetReorderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> DashboardDetailResponse:
    """Reorder widgets on a dashboard atomically (ANALYST+)."""
    dash, _ = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )
    widgets = db.scalars(
        select(DashboardWidget).where(
            DashboardWidget.dashboard_id == dash.id,
            DashboardWidget.workspace_id == workspace_id,
        )
    ).all()
    by_id: dict[str, DashboardWidget] = {w.id: w for w in widgets}

    pos = 0
    seen: set[str] = set()
    for wid in payload.widget_ids:
        if wid in by_id and wid not in seen:
            by_id[wid].position = pos
            db.add(by_id[wid])
            seen.add(wid)
            pos += 1
    for w in sorted(widgets, key=lambda item: item.position):
        if w.id not in seen:
            w.position = pos
            db.add(w)
            pos += 1

    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_widgets_reordered",
        detail={"dashboard_id": dash.id, "order": list(seen)},
    )
    db.commit()
    db.refresh(dash)
    return _to_dashboard_detail(db, dash)


@router.delete(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets/{widget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_dashboard_widget(
    workspace_id: str,
    dashboard_id: str,
    widget_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Remove a widget from a dashboard (ANALYST+)."""
    dash, _ = _get_dashboard(
        db, workspace_id, dashboard_id, current_user, "ANALYST", require_edit=True
    )
    widget = db.scalar(
        select(DashboardWidget).where(
            DashboardWidget.id == widget_id,
            DashboardWidget.dashboard_id == dash.id,
            DashboardWidget.workspace_id == workspace_id,
        )
    )
    if widget is None:
        raise AppError(
            code="WIDGET_NOT_FOUND",
            message="Widget not found on this dashboard.",
            status_code=404,
        )
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="dashboard_widget_removed",
        detail={"dashboard_id": dash.id, "widget_id": widget.id},
    )
    db.delete(widget)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/{workspace_id}/dashboards/{dashboard_id}/execute",
    response_model=DashboardDetailResponse,
)
def execute_dashboard(
    workspace_id: str,
    dashboard_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    payload: Annotated[DashboardExecuteRequest | None, Body()] = None,
) -> DashboardDetailResponse:
    """Re-validate and execute all widgets on a dashboard live with optional date filters (VIEWER+)."""
    dash, _ = _get_dashboard(db, workspace_id, dashboard_id, current_user, "VIEWER")
    widgets = db.scalars(
        select(DashboardWidget)
        .where(
            DashboardWidget.dashboard_id == dash.id,
            DashboardWidget.workspace_id == workspace_id,
        )
        .order_by(DashboardWidget.position.asc(), DashboardWidget.created_at.asc())
    ).all()

    d_from = payload.date_from if payload else None
    d_to = payload.date_to if payload else None
    live_results: dict[str, WidgetResultData] = {}
    for w in widgets:
        live_results[w.id] = _execute_widget_live(
            db, settings, w, date_from=d_from, date_to=d_to
        )
    db.commit()

    detail = _to_dashboard_detail(db, dash)
    updated_widgets: list[DashboardWidgetResponse] = [
        w_resp.model_copy(update={"result": live_results.get(w_resp.id, w_resp.result)})
        for w_resp in detail.widgets
    ]
    return detail.model_copy(update={"widgets": updated_widgets})
