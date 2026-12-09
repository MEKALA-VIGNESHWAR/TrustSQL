"""Shared pytest fixtures and test environment defaults."""

import os

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("APP_DB_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("TARGET_DB_URL", "")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-32-chars-minimum")
os.environ.setdefault(
    "ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
)
