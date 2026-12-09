"""Tests for Fernet credential encryption and decryption."""

import pytest
from cryptography.fernet import Fernet

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import AppError


def test_fernet_round_trip_and_failure_paths() -> None:
    """Fernet encrypts/decrypts secrets and rejects missing, invalid, or wrong keys."""
    key = Fernet.generate_key().decode("utf-8")
    dsn = "postgresql+psycopg://demo_ro:secret_pw@db:5432/demo_shop"

    encrypted = encrypt_secret(dsn, key)
    assert encrypted != dsn
    assert "secret_pw" not in encrypted
    assert decrypt_secret(encrypted, key) == dsn

    wrong_key = Fernet.generate_key().decode("utf-8")
    with pytest.raises(AppError) as dec_err:
        decrypt_secret(encrypted, wrong_key)
    assert dec_err.value.code == "DECRYPTION_ERROR"

    with pytest.raises(AppError) as cfg_err:
        encrypt_secret(dsn, "")
    assert cfg_err.value.code == "CONFIG_ERROR"

    with pytest.raises(AppError) as bad_err:
        encrypt_secret(dsn, "not-a-fernet-key")
    assert bad_err.value.code == "CONFIG_ERROR"
