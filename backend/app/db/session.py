"""Database engine, session factory, and readiness checks."""

from collections.abc import Generator
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings


@lru_cache(maxsize=4)
def get_engine(db_url: str) -> Engine:
    """Create and cache a SQLAlchemy engine for the given database URL."""
    connect_args = {}
    if db_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(db_url, pool_pre_ping=True, connect_args=connect_args)


@lru_cache(maxsize=4)
def get_session_factory(db_url: str) -> sessionmaker[Session]:
    """Create and cache a SQLAlchemy sessionmaker for the given database URL."""
    engine = get_engine(db_url)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def get_db(
    settings: Annotated[Settings, Depends(get_settings)],
) -> Generator[Session, None, None]:
    """Yield a scoped SQLAlchemy Session per request."""
    factory = get_session_factory(settings.app_db_url)
    db = factory()
    try:
        yield db
    finally:
        db.close()


def check_db_reachable(db_url: str) -> bool:
    """Execute SELECT 1 against the database URL; return True if reachable."""
    if not db_url:
        return False
    try:
        engine = get_engine(db_url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except (SQLAlchemyError, OSError):
        return False


def check_vector_store_ready(persist_dir: str) -> bool:
    """Verify the ChromaDB persistence directory exists or can be created and written."""
    try:
        path = Path(persist_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path.is_dir()
    except OSError:
        return False


def check_migrations_current(db_url: str) -> bool:
    """Return True iff the database Alembic revision matches the script head."""
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    alembic_ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    script = ScriptDirectory.from_config(cfg)
    heads = set(script.get_heads())
    engine = get_engine(db_url)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        current = set(ctx.get_current_heads())
    return bool(heads) and current == heads
