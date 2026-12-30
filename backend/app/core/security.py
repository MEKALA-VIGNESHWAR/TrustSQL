"""Password hashing (Argon2) and short-lived JWT helpers."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from app.core.errors import AppError

_PASSWORD_HASHER = PasswordHasher()
_JWT_ALGORITHM = "HS256"
_REVOKED_JTIS: dict[str, float] = {}

DEV_LOCAL_USER_ID = "00000000-0000-0000-0000-000000000001"
DEV_LOCAL_USER_EMAIL = "dev@trustsql.local"


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (Argon2Error, InvalidHashError):
        return False


def create_access_token(
    subject: str,
    secret: str,
    expires_minutes: int = 30,
) -> str:
    """Create a signed, short-lived HS256 JWT access token."""
    if not secret:
        raise AppError(
            code="CONFIG_ERROR",
            message="JWT_SECRET must be configured when auth is enabled.",
            status_code=500,
        )
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "jti": uuid4().hex,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
    }
    return jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)


def revoke_access_token(token: str, secret: str) -> None:
    """Record a JWT's jti as revoked until its expiration timestamp."""
    if not secret or not token:
        return
    now_ts = datetime.now(UTC).timestamp()
    # Prune expired revocations opportunistically
    expired = [k for k, exp_ts in _REVOKED_JTIS.items() if exp_ts <= now_ts]
    for k in expired:
        _REVOKED_JTIS.pop(k, None)
    try:
        payload = jwt.decode(token, secret, algorithms=[_JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return
    jti = payload.get("jti")
    exp_val = payload.get("exp")
    if isinstance(jti, str) and jti:
        exp_ts = float(exp_val) if isinstance(exp_val, (int, float)) else (now_ts + 3600.0)
        _REVOKED_JTIS[jti] = exp_ts


def decode_access_token(token: str, secret: str) -> str:
    """Decode and validate an HS256 JWT access token and return the subject user id."""
    if not secret:
        raise AppError(
            code="CONFIG_ERROR",
            message="JWT_SECRET must be configured when auth is enabled.",
            status_code=500,
        )
    try:
        payload = jwt.decode(token, secret, algorithms=[_JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise AppError(
            code="TOKEN_EXPIRED",
            message="Authentication token has expired.",
            status_code=401,
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid authentication token.",
            status_code=401,
        ) from exc

    jti = payload.get("jti")
    if isinstance(jti, str) and jti in _REVOKED_JTIS:
        raise AppError(
            code="TOKEN_REVOKED",
            message="Authentication token has been logged out.",
            status_code=401,
        )

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid authentication token subject.",
            status_code=401,
        )
    return subject
