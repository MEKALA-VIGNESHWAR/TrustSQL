"""Unified application error classes."""


class AppError(Exception):
    """Base structured error mapped to HTTP responses without exposing stack traces."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
    ) -> None:
        """Initialize an AppError with a stable machine code, message, and HTTP status."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
