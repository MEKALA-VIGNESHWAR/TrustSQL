"""Fernet symmetric encryption for stored data-source credentials."""

from cryptography.fernet import Fernet, InvalidToken

from app.core.errors import AppError


def _get_fernet(key: str) -> Fernet:
    """Build a Fernet instance from a base64-encoded 32-byte key."""
    if not key or key.startswith("replace-with-"):
        raise AppError(
            code="CONFIG_ERROR",
            message="ENCRYPTION_KEY must be configured with a valid Fernet key.",
            status_code=500,
        )
    try:
        return Fernet(key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise AppError(
            code="CONFIG_ERROR",
            message="ENCRYPTION_KEY is not a valid Fernet key.",
            status_code=500,
        ) from exc


def encrypt_secret(plaintext: str, key: str) -> str:
    """Encrypt a plaintext secret with Fernet and return UTF-8 ciphertext."""
    fernet = _get_fernet(key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, key: str) -> str:
    """Decrypt a Fernet ciphertext string and return plaintext."""
    fernet = _get_fernet(key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise AppError(
            code="DECRYPTION_ERROR",
            message="Failed to decrypt stored credential.",
            status_code=500,
        ) from exc
