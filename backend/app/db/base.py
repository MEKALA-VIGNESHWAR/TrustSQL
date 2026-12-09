"""SQLAlchemy 2.0 declarative base for TrustSQL application tables."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all application ORM models."""
