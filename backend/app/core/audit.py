"""Secret-safe security and operational audit logging helper."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog

_SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|secret|token|dsn|api_key|apikey|authorization|credential|private_key)",
    re.IGNORECASE,
)


def sanitize_audit_detail(detail: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively scrub secrets and credentials from audit metadata before persistence."""
    if not detail:
        return {}

    def _clean(value: Any) -> Any:
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                key_str = str(k)
                if _SENSITIVE_KEY_RE.search(key_str):
                    out[key_str] = "[REDACTED]"
                else:
                    out[key_str] = _clean(v)
            return out
        if isinstance(value, list):
            return [_clean(item) for item in value[:50]]
        if isinstance(value, str) and len(value) > 1000:
            return value[:1000] + "...[truncated]"
        return value

    cleaned = _clean(detail)
    return cleaned if isinstance(cleaned, dict) else {}


def record_audit_event(
    db: Session,
    *,
    workspace_id: str | None,
    actor: str,
    action: str,
    detail: dict[str, Any] | None = None,
    commit: bool = False,
) -> AuditLog:
    """Persist a secret-redacted AuditLog entry."""
    safe_detail = sanitize_audit_detail(detail)
    entry = AuditLog(
        workspace_id=workspace_id,
        actor=(actor or "anonymous")[:120],
        action=action[:80],
        detail_json=json.dumps(safe_detail, default=str),
    )
    db.add(entry)
    if commit:
        db.commit()
        db.refresh(entry)
    return entry
