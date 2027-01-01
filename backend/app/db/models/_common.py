"""Shared helper defaults for SQLAlchemy ORM models."""

from datetime import UTC, datetime
from uuid import uuid4


def _utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _uuid() -> str:
    """Return a new UUID4 string."""
    return str(uuid4())
