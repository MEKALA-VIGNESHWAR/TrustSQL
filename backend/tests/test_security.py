"""Tests for Argon2 password hashing and JWT token lifecycle."""

import pytest

from app.core.errors import AppError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_argon2_hash_and_verify() -> None:
    """Argon2 hashes passwords and rejects wrong or malformed hashes."""
    pw = "CorrectHorseBatteryStaple99!"
    hashed = hash_password(pw)
    assert hashed != pw
    assert hashed.startswith("$argon2")
    assert verify_password(pw, hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password(pw, "not-a-valid-hash") is False


def test_jwt_create_and_decode() -> None:
    """JWT tokens encode subject and reject expired, tampered, or missing secrets."""
    secret = "unit-test-jwt-secret-32-chars-min"
    token = create_access_token("user-123", secret=secret, expires_minutes=15)
    assert decode_access_token(token, secret=secret) == "user-123"

    with pytest.raises(AppError) as exc_info:
        decode_access_token(token, secret="different-jwt-secret-32-chars-min")
    assert exc_info.value.code == "INVALID_TOKEN"
    assert exc_info.value.status_code == 401

    expired = create_access_token("user-123", secret=secret, expires_minutes=-1)
    with pytest.raises(AppError) as exp_info:
        decode_access_token(expired, secret=secret)
    assert exp_info.value.code == "TOKEN_EXPIRED"

    with pytest.raises(AppError) as cfg_info:
        create_access_token("user-123", secret="", expires_minutes=15)
    assert cfg_info.value.code == "CONFIG_ERROR"
