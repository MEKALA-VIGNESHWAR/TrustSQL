"""Scheduled Reports, Threshold Alerts, Execution History, and Background Job APIs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dashboards import _execute_widget_live
from app.api.deps import get_current_user
from app.api.feedback import _load_source_schema_allowlist
from app.api.sources import build_adapter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.crypto import decrypt_secret
from app.core.delivery import (
    EmailDeliveryProvider,
    compute_next_run_at,
    evaluate_alert_condition,
    resolve_timezone,
    validate_recipients,
)
from app.core.errors import AppError
from app.core.executor import execute_validated_query
from app.core.jobs import job_manager
from app.core.permissions import has_min_role, require_workspace_role
from app.core.validator import validate_sql
from app.db.models import (
    BackgroundJob,
    Dashboard,
    DashboardWidget,
    DataSource,
    ReportExecution,
    SavedQuery,
    ScheduledReport,
    User,
)
from app.db.session import get_db
from app.schemas.reports import (
    BackgroundJobResponse,
    ReportChannelLiteral,
    ReportExecutionResponse,
    ReportFrequencyLiteral,
    ReportTargetLiteral,
    ScheduledReportCreateRequest,
    ScheduledReportResponse,
    ScheduledReportUpdateRequest,
)

router = APIRouter(tags=["reports"])


def _extract_numeric_values(
    columns: list[str], rows: list[dict[str, Any]]
) -> list[float]:
    """Extract numeric metric values from the first row for alert threshold checks."""
    if not rows or not columns:
        return []
    first = rows[0]
    nums: list[float] = []
    for col in columns:
        val = first.get(col)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            nums.append(float(val))
    return nums


def _format_table_snippet(
    title: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    *,
    max_rows: int = 10,
) -> str:
    """Render a compact plain-text result summary without exposing database credentials."""
    lines = [f"=== {title} ==="]
    if not columns or not rows:
        lines.append("(0 rows returned)")
        return "\n".join(lines)
    header = " | ".join(columns)
    lines.append(header)
    lines.append("-" * min(len(header), 72))
    for row in rows[:max_rows]:
        lines.append(" | ".join(str(row.get(c, "")) for c in columns))
    if len(rows) > max_rows:
        lines.append(f"... ({len(rows) - max_rows} additional rows omitted)")
    return "\n".join(lines)


def _execute_saved_query_for_report(
    db: Session,
    settings: Settings,
    sq: SavedQuery,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate and execute a SavedQuery in strict read-only mode for report generation."""
    src = db.get(DataSource, sq.source_id)
    if src is None or src.workspace_id != sq.workspace_id:
        raise AppError(
            code="SOURCE_NOT_FOUND",
            message="Saved query data source is unavailable.",
            status_code=404,
        )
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
        vr, vq = validate_sql(
            sq.sql,
            dialect=dialect,
            allowed_schema=allowed_schema,
            default_schema=default_schema,
            adapter=adapter,
            row_limit=settings.row_limit,
            cost_threshold=settings.cost_threshold,
        )
        if not vr.valid or vq is None:
            raise AppError(
                code="REPORT_SQL_INVALID",
                message="; ".join(vr.errors),
                status_code=400,
            )
        outcome = execute_validated_query(
            adapter,
            vq,
            timeout_s=settings.query_timeout_s,
            row_limit=settings.row_limit,
        )
        return outcome.result.columns, outcome.result.rows
    finally:
        adapter.close()


def _handle_scheduled_report_job(
    db: Session,
    job: BackgroundJob,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Worker handler executing a scheduled report, evaluating alerts, and delivering output."""
    settings = job_manager.get_active_settings()
    report_id = str(payload.get("report_id", ""))
    execution_id = str(payload.get("execution_id", ""))
    actor = str(payload.get("actor", "scheduler"))

    report = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == job.workspace_id,
        )
    )
    if report is None:
        raise RuntimeError(f"ScheduledReport '{report_id}' no longer exists.")

    execution = db.get(ReportExecution, execution_id) if execution_id else None
    if execution is None:
        execution = ReportExecution(
            workspace_id=report.workspace_id,
            report_id=report.id,
            job_id=job.id,
            trigger=str(payload.get("trigger", "scheduled")),
            status="running",
            delivery_channel=report.channel,
            recipients_json=report.recipients_json,
            attempt=max(1, job.attempts),
        )
        db.add(execution)
        db.flush()
    else:
        execution.job_id = job.id
        execution.status = "running"
        execution.attempt = max(1, job.attempts)
        db.add(execution)
        db.commit()

    try:
        sections: list[str] = []
        primary_numbers: list[float] = []

        if report.target_type == "saved_query":
            if not report.saved_query_id:
                raise RuntimeError("Report has no saved_query_id configured.")
            sq = db.scalar(
                select(SavedQuery).where(
                    SavedQuery.id == report.saved_query_id,
                    SavedQuery.workspace_id == report.workspace_id,
                )
            )
            if sq is None:
                raise RuntimeError("Target SavedQuery no longer exists.")
            cols, rows = _execute_saved_query_for_report(db, settings, sq)
            primary_numbers.extend(_extract_numeric_values(cols, rows))
            sections.append(_format_table_snippet(sq.name, cols, rows))
        else:
            if not report.dashboard_id:
                raise RuntimeError("Report has no dashboard_id configured.")
            dash = db.scalar(
                select(Dashboard).where(
                    Dashboard.id == report.dashboard_id,
                    Dashboard.workspace_id == report.workspace_id,
                )
            )
            if dash is None:
                raise RuntimeError("Target Dashboard no longer exists.")
            widgets = db.scalars(
                select(DashboardWidget)
                .where(
                    DashboardWidget.dashboard_id == dash.id,
                    DashboardWidget.workspace_id == report.workspace_id,
                )
                .order_by(DashboardWidget.position.asc())
            ).all()
            if not widgets:
                sections.append(f"Dashboard '{dash.name}' currently has 0 widgets.")
            for w in widgets:
                res = _execute_widget_live(db, settings, w)
                if res.error:
                    raise RuntimeError(f"Widget '{w.title}' failed: {res.error}")
                primary_numbers.extend(_extract_numeric_values(res.columns, res.rows))
                sections.append(_format_table_snippet(w.title, res.columns, res.rows))

        alert_cond = json.loads(report.alert_condition_json or "{}")
        alert_triggered, alert_banner = evaluate_alert_condition(
            alert_cond, primary_numbers
        )

        recipients = json.loads(report.recipients_json or "[]")
        subject_prefix = "[TrustSQL ALERT] " if alert_triggered else "[TrustSQL Report] "
        subject = f"{subject_prefix}{report.name}"

        body_parts = [
            f"TrustSQL Scheduled Report: {report.name}",
            f"Schedule: {report.frequency} ({report.timezone})",
            f"Generated at (UTC): {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        ]
        if alert_triggered and alert_banner:
            body_parts.append("")
            body_parts.append(alert_banner)
        body_parts.append("")
        body_parts.extend(sections)
        plain_body = "\n".join(body_parts)

        provider = EmailDeliveryProvider(settings)
        delivery = provider.deliver(
            subject=subject,
            plain_body=plain_body,
            recipients=recipients,
            metadata={
                "workspace_id": report.workspace_id,
                "report_id": report.id,
                "execution_id": execution.id,
                "channel": report.channel,
                "alert_triggered": alert_triggered,
            },
        )

        now_utc = datetime.now(UTC)
        summary_line = (
            alert_banner
            if alert_triggered
            else f"Delivered {len(sections)} section(s) via {delivery.mode}."
        )
        execution.status = "succeeded"
        execution.alert_triggered = alert_triggered
        execution.summary_text = summary_line
        execution.error_message = ""
        execution.finished_at = now_utc

        report.last_run_at = now_utc
        trigger_kind = str(payload.get("trigger", "scheduled"))
        if report.enabled and (trigger_kind == "scheduled" or report.next_run_at is None):
            report.next_run_at = compute_next_run_at(
                frequency=report.frequency,
                tz_name=report.timezone,
                hour_local=report.hour_local,
                minute_local=report.minute_local,
                day_of_week=report.day_of_week,
                day_of_month=report.day_of_month,
                now_utc=now_utc,
            )

        db.add(execution)
        db.add(report)
        record_audit_event(
            db,
            workspace_id=report.workspace_id,
            actor=actor,
            action="report_executed",
            detail={
                "report_id": report.id,
                "execution_id": execution.id,
                "status": "succeeded",
                "alert_triggered": alert_triggered,
                "delivery_mode": delivery.mode,
            },
        )
        db.commit()
        return {
            "execution_id": execution.id,
            "delivered": delivery.delivered,
            "mode": delivery.mode,
            "artifact_path": delivery.artifact_path,
            "alert_triggered": alert_triggered,
        }
    except Exception as exc:
        db.rollback()
        exec_row = db.get(ReportExecution, execution.id)
        if exec_row is not None:
            exec_row.status = "failed"
            exec_row.attempt = max(1, job.attempts)
            exec_row.error_message = str(exc)[:500]
            exec_row.finished_at = datetime.now(UTC)
            db.add(exec_row)
            db.commit()
        raise


job_manager.register_handler("scheduled_report", _handle_scheduled_report_job)


def run_due_scheduled_reports(
    db: Session,
    settings: Settings,
    *,
    now_utc: datetime | None = None,
    run_async: bool = True,
) -> list[str]:
    """Enqueue any enabled ScheduledReports whose `next_run_at` is due, idempotently."""
    ref_now = now_utc or datetime.now(UTC)
    due_reports = db.scalars(
        select(ScheduledReport).where(
            ScheduledReport.enabled.is_(True),
            ScheduledReport.next_run_at.is_not(None),
            ScheduledReport.next_run_at <= ref_now,
        )
    ).all()

    enqueued_job_ids: list[str] = []
    for rep in due_reports:
        if rep.next_run_at is not None:
            aware_due = (
                rep.next_run_at.astimezone(UTC)
                if rep.next_run_at.tzinfo is not None
                else rep.next_run_at.replace(tzinfo=UTC)
            )
            due_stamp = aware_due.strftime("%Y%m%dT%H%M")
        else:
            due_stamp = ref_now.strftime("%Y%m%dT%H%M")
        idem_key = f"sched:{rep.id}:{due_stamp}"
        rep.next_run_at = compute_next_run_at(
            frequency=rep.frequency,
            tz_name=rep.timezone,
            hour_local=rep.hour_local,
            minute_local=rep.minute_local,
            day_of_week=rep.day_of_week,
            day_of_month=rep.day_of_month,
            now_utc=ref_now,
        )
        db.add(rep)
        db.commit()

        job = job_manager.enqueue(
            db,
            app_db_url=settings.app_db_url,
            workspace_id=rep.workspace_id,
            job_type="scheduled_report",
            payload={
                "report_id": rep.id,
                "trigger": "scheduled",
                "actor": "scheduler",
            },
            idempotency_key=idem_key,
            max_attempts=3,
            run_async=run_async,
        )
        enqueued_job_ids.append(job.id)
    return enqueued_job_ids


def _to_report_response(rep: ScheduledReport) -> ScheduledReportResponse:
    """Serialize ScheduledReport ORM model."""
    return ScheduledReportResponse(
        id=rep.id,
        workspace_id=rep.workspace_id,
        name=rep.name,
        target_type=cast(ReportTargetLiteral, rep.target_type),
        dashboard_id=rep.dashboard_id,
        saved_query_id=rep.saved_query_id,
        frequency=cast(ReportFrequencyLiteral, rep.frequency),
        timezone=rep.timezone,
        hour_local=rep.hour_local,
        minute_local=rep.minute_local,
        day_of_week=rep.day_of_week,
        day_of_month=rep.day_of_month,
        recipients=json.loads(rep.recipients_json or "[]"),
        channel=cast(ReportChannelLiteral, rep.channel),
        alert_condition=json.loads(rep.alert_condition_json or "{}"),
        enabled=rep.enabled,
        next_run_at=rep.next_run_at,
        last_run_at=rep.last_run_at,
        created_by=rep.created_by,
        created_at=rep.created_at,
        updated_at=rep.updated_at,
    )


def _to_execution_response(ex: ReportExecution) -> ReportExecutionResponse:
    """Serialize ReportExecution ORM model."""
    return ReportExecutionResponse(
        id=ex.id,
        workspace_id=ex.workspace_id,
        report_id=ex.report_id,
        job_id=ex.job_id,
        trigger=ex.trigger,
        status=ex.status,
        delivery_channel=ex.delivery_channel,
        recipients=json.loads(ex.recipients_json or "[]"),
        alert_triggered=ex.alert_triggered,
        summary_text=ex.summary_text,
        error_message=ex.error_message,
        attempt=ex.attempt,
        started_at=ex.started_at,
        finished_at=ex.finished_at,
    )


def _to_job_response(job: BackgroundJob) -> BackgroundJobResponse:
    """Serialize BackgroundJob ORM model."""
    return BackgroundJobResponse(
        id=job.id,
        workspace_id=job.workspace_id,
        job_type=job.job_type,
        idempotency_key=job.idempotency_key,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        cancel_requested=job.cancel_requested,
        error_message=job.error_message,
        scheduled_for=job.scheduled_for,
        started_at=job.started_at,
        finished_at=job.finished_at,
        created_at=job.created_at,
    )


def _validate_report_target(
    db: Session,
    workspace_id: str,
    user: User,
    role: str,
    *,
    target_type: str,
    dashboard_id: str | None,
    saved_query_id: str | None,
) -> tuple[str | None, str | None]:
    """Validate that the selected dashboard or saved query exists in the workspace."""
    if target_type == "dashboard":
        if not dashboard_id:
            raise AppError(
                code="MISSING_DASHBOARD_TARGET",
                message="dashboard_id is required when target_type is 'dashboard'.",
                status_code=400,
            )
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
        if (
            not dash.is_shared
            and dash.created_by != user.id
            and not has_min_role(role, "ADMIN")  # type: ignore[arg-type]
        ):
            raise AppError(
                code="DASHBOARD_FORBIDDEN",
                message="Cannot schedule reports on another user's private dashboard.",
                status_code=403,
            )
        return dash.id, None

    if not saved_query_id:
        raise AppError(
            code="MISSING_SAVED_QUERY_TARGET",
            message="saved_query_id is required when target_type is 'saved_query'.",
            status_code=400,
        )
    sq = db.scalar(
        select(SavedQuery).where(
            SavedQuery.id == saved_query_id,
            SavedQuery.workspace_id == workspace_id,
        )
    )
    if sq is None:
        raise AppError(
            code="SAVED_QUERY_NOT_FOUND",
            message="Saved query not found in this workspace.",
            status_code=404,
        )
    return None, sq.id


# ---------------------------------------------------------------------------
# Scheduled Reports Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/reports",
    response_model=list[ScheduledReportResponse],
)
def list_scheduled_reports(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[ScheduledReportResponse]:
    """List scheduled reports in a workspace (VIEWER+)."""
    require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rows = db.scalars(
        select(ScheduledReport)
        .where(ScheduledReport.workspace_id == workspace_id)
        .order_by(ScheduledReport.updated_at.desc())
    ).all()
    return [_to_report_response(r) for r in rows]


@router.post(
    "/workspaces/{workspace_id}/reports",
    response_model=ScheduledReportResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_scheduled_report(
    workspace_id: str,
    payload: ScheduledReportCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ScheduledReportResponse:
    """Create a scheduled report and compute its next UTC execution time (ANALYST+)."""
    _ws, role = require_workspace_role(db, workspace_id, current_user, "ANALYST")
    resolve_timezone(payload.timezone)
    clean_recipients = validate_recipients(payload.recipients)
    dash_id, sq_id = _validate_report_target(
        db,
        workspace_id,
        current_user,
        role,
        target_type=payload.target_type,
        dashboard_id=payload.dashboard_id,
        saved_query_id=payload.saved_query_id,
    )

    next_run = (
        compute_next_run_at(
            frequency=payload.frequency,
            tz_name=payload.timezone.strip(),
            hour_local=payload.hour_local,
            minute_local=payload.minute_local,
            day_of_week=payload.day_of_week,
            day_of_month=payload.day_of_month,
        )
        if payload.enabled
        else None
    )

    rep = ScheduledReport(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        target_type=payload.target_type,
        dashboard_id=dash_id,
        saved_query_id=sq_id,
        frequency=payload.frequency,
        timezone=payload.timezone.strip(),
        hour_local=payload.hour_local,
        minute_local=payload.minute_local,
        day_of_week=payload.day_of_week,
        day_of_month=payload.day_of_month,
        recipients_json=json.dumps(clean_recipients),
        channel=payload.channel,
        alert_condition_json=(
            payload.alert_condition.model_dump_json()
            if payload.alert_condition is not None
            else "{}"
        ),
        enabled=payload.enabled,
        next_run_at=next_run,
        created_by=current_user.id,
    )
    db.add(rep)
    db.flush()
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="scheduled_report_created",
        detail={
            "report_id": rep.id,
            "name": rep.name,
            "frequency": rep.frequency,
            "timezone": rep.timezone,
        },
    )
    db.commit()
    db.refresh(rep)
    return _to_report_response(rep)


@router.get(
    "/workspaces/{workspace_id}/reports/{report_id}",
    response_model=ScheduledReportResponse,
)
def get_scheduled_report(
    workspace_id: str,
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ScheduledReportResponse:
    """Get a single scheduled report definition (VIEWER+)."""
    require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found in this workspace.",
            status_code=404,
        )
    return _to_report_response(rep)


@router.patch(
    "/workspaces/{workspace_id}/reports/{report_id}",
    response_model=ScheduledReportResponse,
)
def update_scheduled_report(
    workspace_id: str,
    report_id: str,
    payload: ScheduledReportUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ScheduledReportResponse:
    """Update schedule, timezone, recipients, alert rule, or enabled flag (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found in this workspace.",
            status_code=404,
        )

    if payload.name is not None:
        rep.name = payload.name.strip()
    if payload.frequency is not None:
        rep.frequency = payload.frequency
    if payload.timezone is not None:
        resolve_timezone(payload.timezone)
        rep.timezone = payload.timezone.strip()
    if payload.hour_local is not None:
        rep.hour_local = payload.hour_local
    if payload.minute_local is not None:
        rep.minute_local = payload.minute_local
    if payload.day_of_week is not None:
        rep.day_of_week = payload.day_of_week
    if payload.day_of_month is not None:
        rep.day_of_month = payload.day_of_month
    if payload.recipients is not None:
        rep.recipients_json = json.dumps(validate_recipients(payload.recipients))
    if payload.enabled is not None:
        rep.enabled = payload.enabled
    if "alert_condition" in payload.model_fields_set:
        rep.alert_condition_json = (
            payload.alert_condition.model_dump_json()
            if payload.alert_condition is not None
            else "{}"
        )

    rep.next_run_at = (
        compute_next_run_at(
            frequency=rep.frequency,
            tz_name=rep.timezone,
            hour_local=rep.hour_local,
            minute_local=rep.minute_local,
            day_of_week=rep.day_of_week,
            day_of_month=rep.day_of_month,
        )
        if rep.enabled
        else None
    )

    db.add(rep)
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="scheduled_report_updated",
        detail={"report_id": rep.id, "enabled": rep.enabled, "frequency": rep.frequency},
    )
    db.commit()
    db.refresh(rep)
    return _to_report_response(rep)


@router.delete(
    "/workspaces/{workspace_id}/reports/{report_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_scheduled_report(
    workspace_id: str,
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete a scheduled report (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found in this workspace.",
            status_code=404,
        )
    record_audit_event(
        db,
        workspace_id=workspace_id,
        actor=current_user.email,
        action="scheduled_report_deleted",
        detail={"report_id": rep.id, "name": rep.name},
    )
    db.delete(rep)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/{workspace_id}/reports/{report_id}/run",
    response_model=ReportExecutionResponse,
)
def run_scheduled_report_now(
    workspace_id: str,
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    run_async: Annotated[bool, Query()] = False,
    max_attempts: Annotated[int, Query(ge=1, le=5)] = 2,
) -> ReportExecutionResponse:
    """Execute a scheduled report immediately through the durable background job worker (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found in this workspace.",
            status_code=404,
        )

    execution = ReportExecution(
        workspace_id=workspace_id,
        report_id=rep.id,
        trigger="manual",
        status="queued",
        delivery_channel=rep.channel,
        recipients_json=rep.recipients_json,
        attempt=1,
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)

    job_manager.configure_settings(settings)
    job = job_manager.enqueue(
        db,
        app_db_url=settings.app_db_url,
        workspace_id=workspace_id,
        job_type="scheduled_report",
        payload={
            "report_id": rep.id,
            "execution_id": execution.id,
            "trigger": "manual",
            "actor": current_user.email,
        },
        max_attempts=max_attempts,
        run_async=run_async,
    )
    db.expire_all()
    refreshed = db.get(ReportExecution, execution.id)
    if refreshed is None:
        raise AppError(
            code="EXECUTION_NOT_FOUND",
            message="Report execution record was not found.",
            status_code=500,
        )
    if refreshed.job_id is None:
        refreshed.job_id = job.id
        db.add(refreshed)
        db.commit()
        db.refresh(refreshed)
    return _to_execution_response(refreshed)


@router.get(
    "/workspaces/{workspace_id}/reports/{report_id}/executions",
    response_model=list[ReportExecutionResponse],
)
def list_report_executions(
    workspace_id: str,
    report_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[ReportExecutionResponse]:
    """List execution history for a scheduled report (VIEWER+)."""
    require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found in this workspace.",
            status_code=404,
        )
    rows = db.scalars(
        select(ReportExecution)
        .where(
            ReportExecution.report_id == rep.id,
            ReportExecution.workspace_id == workspace_id,
        )
        .order_by(ReportExecution.started_at.desc())
        .limit(50)
    ).all()
    return [_to_execution_response(r) for r in rows]


@router.post(
    "/workspaces/{workspace_id}/reports/{report_id}/executions/{execution_id}/retry",
    response_model=ReportExecutionResponse,
)
def retry_failed_report_execution(
    workspace_id: str,
    report_id: str,
    execution_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    run_async: Annotated[bool, Query()] = False,
) -> ReportExecutionResponse:
    """Retry a failed report execution via a new tracked worker job (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    prev = db.scalar(
        select(ReportExecution).where(
            ReportExecution.id == execution_id,
            ReportExecution.report_id == report_id,
            ReportExecution.workspace_id == workspace_id,
        )
    )
    if prev is None:
        raise AppError(
            code="EXECUTION_NOT_FOUND",
            message="Report execution not found.",
            status_code=404,
        )
    if prev.status != "failed":
        raise AppError(
            code="EXECUTION_NOT_FAILED",
            message="Only failed report executions can be retried.",
            status_code=400,
        )
    rep = db.scalar(
        select(ScheduledReport).where(
            ScheduledReport.id == report_id,
            ScheduledReport.workspace_id == workspace_id,
        )
    )
    if rep is None:
        raise AppError(
            code="REPORT_NOT_FOUND",
            message="Scheduled report not found.",
            status_code=404,
        )

    retry_exec = ReportExecution(
        workspace_id=workspace_id,
        report_id=rep.id,
        trigger="retry",
        status="queued",
        delivery_channel=rep.channel,
        recipients_json=rep.recipients_json,
        attempt=1,
    )
    db.add(retry_exec)
    db.commit()
    db.refresh(retry_exec)

    job_manager.configure_settings(settings)
    job = job_manager.enqueue(
        db,
        app_db_url=settings.app_db_url,
        workspace_id=workspace_id,
        job_type="scheduled_report",
        payload={
            "report_id": rep.id,
            "execution_id": retry_exec.id,
            "trigger": "retry",
            "actor": current_user.email,
        },
        max_attempts=2,
        run_async=run_async,
    )
    db.expire_all()
    refreshed = db.get(ReportExecution, retry_exec.id)
    if refreshed is None:
        raise AppError(
            code="EXECUTION_NOT_FOUND",
            message="Retried execution record was not found.",
            status_code=500,
        )
    if refreshed.job_id is None:
        refreshed.job_id = job.id
        db.add(refreshed)
        db.commit()
        db.refresh(refreshed)
    return _to_execution_response(refreshed)


# ---------------------------------------------------------------------------
# Background Jobs Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/jobs",
    response_model=list[BackgroundJobResponse],
)
def list_workspace_jobs(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[BackgroundJobResponse]:
    """List durable background jobs in the workspace (VIEWER+)."""
    require_workspace_role(db, workspace_id, current_user, "VIEWER")
    rows = db.scalars(
        select(BackgroundJob)
        .where(BackgroundJob.workspace_id == workspace_id)
        .order_by(BackgroundJob.created_at.desc())
        .limit(100)
    ).all()
    return [_to_job_response(r) for r in rows]


@router.post(
    "/workspaces/{workspace_id}/jobs/{job_id}/cancel",
    response_model=BackgroundJobResponse,
)
def cancel_workspace_job(
    workspace_id: str,
    job_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> BackgroundJobResponse:
    """Request cancellation of a queued or running background job (ANALYST+)."""
    require_workspace_role(db, workspace_id, current_user, "ANALYST")
    job = job_manager.request_cancel(db, workspace_id=workspace_id, job_id=job_id)
    if job is None:
        raise AppError(
            code="JOB_NOT_FOUND",
            message="Background job not found in this workspace.",
            status_code=404,
        )
    return _to_job_response(job)
