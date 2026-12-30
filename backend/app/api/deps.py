"""Shared API dependencies for authentication, workspace ownership, and rate limiting."""

from typing import Annotated

from fastapi import Depends, Header
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.permissions import require_workspace_role
from app.core.security import (
    DEV_LOCAL_USER_EMAIL,
    DEV_LOCAL_USER_ID,
    decode_access_token,
    hash_password,
)
from app.db.models import User, Workspace
from app.db.session import get_db

limiter = Limiter(key_func=get_remote_address)


def _ensure_dev_user(db: Session) -> User:
    """Return or create the single local dev user when AUTH_ENABLED=false."""
    user = db.get(User, DEV_LOCAL_USER_ID)
    if user is None:
        user = User(
            id=DEV_LOCAL_USER_ID,
            email=DEV_LOCAL_USER_EMAIL,
            full_name="Local Developer",
            password_hash=hash_password("local-dev-only-unused"),
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def get_current_user(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """Resolve the authenticated user from a Bearer JWT (or local dev user if auth disabled)."""
    if not settings.auth_enabled and settings.app_env != "production":
        return _ensure_dev_user(db)

    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError(
            code="UNAUTHORIZED",
            message="Missing or invalid Authorization header.",
            status_code=401,
        )

    token = authorization.split(" ", 1)[1].strip()
    user_id = decode_access_token(token, settings.jwt_secret)
    user = db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if user is None:
        raise AppError(
            code="UNAUTHORIZED",
            message="User account not found or inactive.",
            status_code=401,
        )
    return user


def get_workspace_for_user(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Workspace:
    """Fetch a workspace and enforce that the caller has active VIEWER+ membership."""
    workspace, _ = require_workspace_role(db, workspace_id, current_user, "VIEWER")
    return workspace


def get_workspace_analyst(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Workspace:
    """Fetch a workspace and enforce that the caller has active ANALYST+ membership."""
    workspace, _ = require_workspace_role(db, workspace_id, current_user, "ANALYST")
    return workspace


def get_workspace_admin(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Workspace:
    """Fetch a workspace and enforce that the caller has active ADMIN+ membership."""
    workspace, _ = require_workspace_role(db, workspace_id, current_user, "ADMIN")
    return workspace


def get_workspace_owner(
    workspace_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Workspace:
    """Fetch a workspace and enforce that the caller has active OWNER membership."""
    workspace, _ = require_workspace_role(db, workspace_id, current_user, "OWNER")
    return workspace
