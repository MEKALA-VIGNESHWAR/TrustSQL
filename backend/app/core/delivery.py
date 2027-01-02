"""Scheduled report timezone scheduling, alert threshold evaluation, and pluggable delivery."""

from __future__ import annotations

import json
import re
import smtplib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import Settings
from app.core.errors import AppError

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Fallback fixed offsets for Windows environments without `tzdata` wheel installed
_FALLBACK_TZ_OFFSETS: dict[str, timezone] = {
    "UTC": UTC,
    "ETC/UTC": UTC,
    "GMT": UTC,
    "ASIA/KOLKATA": timezone(timedelta(hours=5, minutes=30)),
    "ASIA/CALCUTTA": timezone(timedelta(hours=5, minutes=30)),
    "ASIA/SINGAPORE": timezone(timedelta(hours=8)),
    "ASIA/TOKYO": timezone(timedelta(hours=9)),
    "EUROPE/LONDON": UTC,
    "EUROPE/BERLIN": timezone(timedelta(hours=1)),
    "AMERICA/NEW_YORK": timezone(timedelta(hours=-5)),
    "AMERICA/CHICAGO": timezone(timedelta(hours=-6)),
    "AMERICA/LOS_ANGELES": timezone(timedelta(hours=-8)),
}


def resolve_timezone(tz_name: str) -> tzinfo:
    """Resolve an IANA timezone name into a tzinfo instance safely across OS platforms."""
    cleaned = (tz_name or "UTC").strip()
    upper = cleaned.upper()
    if upper in ("UTC", "GMT", "ETC/UTC"):
        return UTC
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        if upper in _FALLBACK_TZ_OFFSETS:
            return _FALLBACK_TZ_OFFSETS[upper]
        raise AppError(
            code="INVALID_TIMEZONE",
            message=f"Unsupported or unknown timezone '{cleaned}'.",
            status_code=400,
        ) from exc


def validate_recipients(recipients: list[str]) -> list[str]:
    """Validate and normalize a list of report recipient email addresses."""
    cleaned: list[str] = []
    for raw in recipients:
        addr = raw.strip().lower()
        if not addr:
            continue
        if not _EMAIL_RE.match(addr) or len(addr) > 320:
            raise AppError(
                code="INVALID_RECIPIENT_EMAIL",
                message=f"Invalid recipient email address '{raw}'.",
                status_code=400,
            )
        if addr not in cleaned:
            cleaned.append(addr)
    if not cleaned:
        raise AppError(
            code="NO_RECIPIENTS",
            message="At least one valid recipient email address is required.",
            status_code=400,
        )
    return cleaned


def compute_next_run_at(
    *,
    frequency: str,
    tz_name: str,
    hour_local: int = 9,
    minute_local: int = 0,
    day_of_week: int = 0,
    day_of_month: int = 1,
    now_utc: datetime | None = None,
) -> datetime:
    """Compute the next UTC execution timestamp for daily, weekly, or monthly schedules."""
    tz = resolve_timezone(tz_name)
    ref_utc = now_utc or datetime.now(UTC)
    local_now = ref_utc.astimezone(tz)

    candidate = local_now.replace(
        hour=max(0, min(23, hour_local)),
        minute=max(0, min(59, minute_local)),
        second=0,
        microsecond=0,
    )

    freq = frequency.strip().lower()
    if freq == "daily":
        if candidate <= local_now:
            candidate += timedelta(days=1)
    elif freq == "weekly":
        target_dow = max(0, min(6, day_of_week))
        days_ahead = (target_dow - candidate.weekday()) % 7
        candidate += timedelta(days=days_ahead)
        if candidate <= local_now:
            candidate += timedelta(days=7)
    elif freq == "monthly":
        target_dom = max(1, min(28, day_of_month))
        candidate = candidate.replace(day=target_dom)
        if candidate <= local_now:
            if candidate.month == 12:
                candidate = candidate.replace(year=candidate.year + 1, month=1, day=target_dom)
            else:
                candidate = candidate.replace(month=candidate.month + 1, day=target_dom)
    else:
        raise AppError(
            code="INVALID_FREQUENCY",
            message=f"Unsupported schedule frequency '{frequency}'.",
            status_code=400,
        )

    return candidate.astimezone(UTC)


def evaluate_alert_condition(
    condition: dict[str, Any],
    numeric_values: list[float],
) -> tuple[bool, str]:
    """Evaluate optional alert threshold (`gt`, `lt`, `gte`, `lte`, `eq`) against primary metric."""
    if not condition or not numeric_values:
        return False, ""
    op = str(condition.get("operator", "")).strip().lower()
    raw_thr = condition.get("threshold")
    if op not in {"gt", "lt", "gte", "lte", "eq"} or not isinstance(raw_thr, (int, float)):
        return False, ""

    val = float(numeric_values[0])
    thr = float(raw_thr)
    triggered = (
        (op == "gt" and val > thr)
        or (op == "lt" and val < thr)
        or (op == "gte" and val >= thr)
        or (op == "lte" and val <= thr)
        or (op == "eq" and val == thr)
    )
    if not triggered:
        return False, ""
    return True, f"ALERT: Metric value {val:.4g} matched condition ({op} {thr:.4g})."


@dataclass(frozen=True)
class DeliveryOutcome:
    """Result of delivering a scheduled report across a channel."""

    delivered: bool
    mode: str  # smtp | outbox | webhook
    artifact_path: str = ""


class ReportDeliveryProvider(ABC):
    """Extensible interface for Email, Slack, and Webhook report delivery."""

    @abstractmethod
    def deliver(
        self,
        *,
        subject: str,
        plain_body: str,
        recipients: list[str],
        metadata: dict[str, Any],
    ) -> DeliveryOutcome:
        """Deliver a rendered report payload without exposing database secrets."""


class EmailDeliveryProvider(ReportDeliveryProvider):
    """Email delivery provider supporting real SMTP and durable outbox persistence."""

    def __init__(self, settings: Settings) -> None:
        """Configure SMTP credentials and local outbox fallback directory."""
        self._settings = settings

    def deliver(
        self,
        *,
        subject: str,
        plain_body: str,
        recipients: list[str],
        metadata: dict[str, Any],
    ) -> DeliveryOutcome:
        """Send report email via SMTP if configured, otherwise persist verified outbox message."""
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self._settings.smtp_from_email
        msg["To"] = ", ".join(recipients)
        msg.set_content(plain_body)

        if self._settings.smtp_host.strip():
            with smtplib.SMTP(
                self._settings.smtp_host.strip(),
                self._settings.smtp_port,
                timeout=15,
            ) as server:
                if self._settings.smtp_use_tls:
                    server.starttls()
                if self._settings.smtp_user:
                    server.login(self._settings.smtp_user, self._settings.smtp_password)
                server.send_message(msg)
            return DeliveryOutcome(delivered=True, mode="smtp")

        outbox_dir = Path(self._settings.report_outbox_dir).resolve()
        outbox_dir.mkdir(parents=True, exist_ok=True)
        out_file = outbox_dir / f"report_{uuid4().hex[:12]}.json"
        out_file.write_text(
            json.dumps(
                {
                    "subject": subject,
                    "from": self._settings.smtp_from_email,
                    "to": recipients,
                    "body": plain_body,
                    "metadata": metadata,
                    "created_at": datetime.now(UTC).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return DeliveryOutcome(delivered=True, mode="outbox", artifact_path=str(out_file))
