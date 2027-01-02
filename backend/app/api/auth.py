"""Authentication API endpoints (register, login, current user)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, limiter
from app.config import Settings, get_settings
from app.core.audit import record_audit_event
from app.core.errors import AppError
from app.core.security import (
    create_access_token,
    hash_password,
    revoke_access_token,
    verify_password,
)
from app.db.models import User, Workspace, WorkspaceMember
from app.db.session import get_db
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


def _to_user_response(user: User) -> UserResponse:
    """Convert a User ORM model to UserResponse."""
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
def register(
    request: Request,
    payload: RegisterRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    """Register a new user account, create a default workspace + OWNER membership, and issue a JWT."""
    del request
    normalized_email = payload.email.strip().lower()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise AppError(
            code="EMAIL_ALREADY_REGISTERED",
            message="An account with this email already exists.",
            status_code=409,
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    db.flush()

    default_ws = Workspace(name="Default Workspace", owner_id=user.id)
    db.add(default_ws)
    db.flush()

    db.add(
        WorkspaceMember(
            workspace_id=default_ws.id,
            user_id=user.id,
            role="OWNER",
            status="active",
        )
    )
    record_audit_event(
        db,
        workspace_id=default_ws.id,
        actor=user.email,
        action="auth_registered",
        detail={"user_id": user.id, "default_workspace_id": default_ws.id},
    )
    db.commit()
    db.refresh(user)

    token = create_access_token(
        subject=user.id,
        secret=settings.jwt_secret,
        expires_minutes=settings.jwt_expire_minutes,
    )
    return TokenResponse(
        access_token=token,
        expires_in=settings.jwt_expire_minutes * 60,
        user=_to_user_response(user),
    )


@router.post("/login", response_model=TokenResponse)
@limiter.limit("10/minute")
def login(
    request: Request,
    payload: LoginRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    """Authenticate a user by email and password and issue a short-lived JWT."""
    del request
    normalized_email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        record_audit_event(
            db,
            workspace_id=None,
            actor=normalized_email,
            action="auth_login_failed",
            detail={"reason": "invalid_credentials"},
            commit=True,
        )
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
            status_code=401,
        )

    primary_ws_id = db.scalar(
        select(Workspace.id).where(Workspace.owner_id == user.id).limit(1)
    )
    record_audit_event(
        db,
        workspace_id=primary_ws_id,
        actor=user.email,
        action="auth_login_succeeded",
        detail={"user_id": user.id},
        commit=True,
    )

    token = create_access_token(
        subject=user.id,
        secret=settings.jwt_secret,
        expires_minutes=settings.jwt_expire_minutes,
    )
    return TokenResponse(
        access_token=token,
        expires_in=settings.jwt_expire_minutes * 60,
        user=_to_user_response(user),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    current_user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Revoke the caller's active JWT and record an audit log event."""
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization.split(" ", 1)[1].strip()
        revoke_access_token(raw_token, settings.jwt_secret)

    primary_ws_id = db.scalar(
        select(Workspace.id).where(Workspace.owner_id == current_user.id).limit(1)
    )
    record_audit_event(
        db,
        workspace_id=primary_ws_id,
        actor=current_user.email,
        action="auth_logout",
        detail={"user_id": current_user.id},
        commit=True,
    )


@router.get("/me", response_model=UserResponse)
def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    """Return the currently authenticated user."""
    return _to_user_response(current_user)
