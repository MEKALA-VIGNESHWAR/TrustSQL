"""Query response caching keyed by normalized question, schema hash, and semantic version."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import QueryCache
from app.schemas.ask import AskResponse

_WS_RE = re.compile(r"\s+")


def normalize_question(question: str) -> str:
    """Normalize a user question for deterministic cache lookup."""
    cleaned = _WS_RE.sub(" ", question.strip().lower())
    return cleaned.rstrip("?!.")


def compute_cache_key(
    *,
    workspace_id: str,
    source_id: str,
    normalized_question: str,
    schema_hash: str,
    semantic_version: int,
) -> str:
    """Compute SHA-256 cache key scoped to workspace, source, schema, and semantic version."""
    raw = f"{workspace_id}|{source_id}|{normalized_question}|{schema_hash}|{semantic_version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _as_utc(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware UTC (handles SQLite naive datetimes)."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def get_cached_response(
    db: Session,
    *,
    workspace_id: str,
    source_id: str,
    cache_key: str,
) -> AskResponse | None:
    """Return a non-expired cached AskResponse for the given key, if present."""
    row = db.scalar(
        select(QueryCache)
        .where(
            QueryCache.workspace_id == workspace_id,
            QueryCache.source_id == source_id,
            QueryCache.cache_key == cache_key,
        )
        .order_by(QueryCache.created_at.desc())
    )
    if row is None:
        return None
    if _as_utc(row.expires_at) <= datetime.now(UTC):
        return None
    return AskResponse.model_validate_json(row.response_json)


def set_cached_response(
    db: Session,
    *,
    workspace_id: str,
    source_id: str,
    cache_key: str,
    response: AskResponse,
    ttl_s: int,
) -> None:
    """Persist a completed AskResponse into query_cache when ttl_s > 0."""
    if ttl_s <= 0:
        return
    now = datetime.now(UTC)
    entry = QueryCache(
        workspace_id=workspace_id,
        source_id=source_id,
        cache_key=cache_key,
        response_json=response.model_dump_json(),
        expires_at=now + timedelta(seconds=ttl_s),
    )
    db.add(entry)
    db.commit()
