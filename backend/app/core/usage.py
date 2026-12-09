"""Per-workspace daily question quota and LLM budget metering."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.errors import AppError
from app.db.models import QueryLog
from app.schemas.engagement import UsageResponse


def _utc_day_start() -> datetime:
    """Return midnight UTC of the current day."""
    now = datetime.now(UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def get_daily_usage(
    db: Session,
    *,
    workspace_id: str,
    settings: Settings,
) -> UsageResponse:
    """Compute today's question count and LLM spend for a workspace."""
    day_start = _utc_day_start()
    row = db.execute(
        select(
            func.count(QueryLog.id),
            func.coalesce(func.sum(QueryLog.cost_usd), 0.0),
        ).where(
            QueryLog.workspace_id == workspace_id,
            QueryLog.created_at >= day_start,
        )
    ).one()
    questions_used = int(row[0] or 0)
    llm_cost_usd = round(float(row[1] or 0.0), 6)
    return UsageResponse(
        workspace_id=workspace_id,
        date_utc=day_start.date().isoformat(),
        questions_used=questions_used,
        daily_question_quota=settings.daily_question_quota,
        llm_cost_usd=llm_cost_usd,
        daily_llm_budget_usd=settings.daily_llm_budget_usd,
        quota_remaining=max(0, settings.daily_question_quota - questions_used),
        budget_remaining_usd=round(
            max(0.0, settings.daily_llm_budget_usd - llm_cost_usd), 6
        ),
    )


def enforce_usage_quotas(
    db: Session,
    *,
    workspace_id: str,
    settings: Settings,
) -> None:
    """Raise a clear 429 error if daily question quota or LLM budget is exhausted."""
    usage = get_daily_usage(db, workspace_id=workspace_id, settings=settings)
    if usage.questions_used >= settings.daily_question_quota:
        raise AppError(
            code="DAILY_QUOTA_EXCEEDED",
            message=(
                f"Daily question quota reached ({usage.questions_used}/"
                f"{settings.daily_question_quota})."
            ),
            status_code=429,
        )
    if (
        settings.daily_llm_budget_usd > 0
        and usage.llm_cost_usd >= settings.daily_llm_budget_usd
    ):
        raise AppError(
            code="DAILY_BUDGET_EXCEEDED",
            message=(
                rf"Daily LLM budget reached (\${usage.llm_cost_usd:.4f}/"
                rf"\${settings.daily_llm_budget_usd:.2f})."
            ),
            status_code=429,
        )
