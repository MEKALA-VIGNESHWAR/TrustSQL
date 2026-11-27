"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for TrustSQL backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "trustsql-backend"
    app_version: str = "0.1.0"

    app_db_url: str = (
        "postgresql+psycopg://trustsql:trustsql_app_dev@postgres-app:5432/trustsql_app"
    )
    target_db_url: str = (
        "postgresql+psycopg://demo_ro:demo_ro_dev@postgres-demo:5432/demo_shop"
    )

    llm_provider: str = "anthropic"
    llm_model: str = "claude-3-5-sonnet-20241022"
    llm_api_key: str = ""
    ollama_url: str = "http://localhost:11434"

    embedding_model: str = "all-MiniLM-L6-v2"

    num_candidates: int = 3
    query_timeout_s: int = 10
    row_limit: int = 1000
    cost_threshold: int = 100000
    confidence_abstain: float = 0.35
    cache_ttl_s: int = 3600

    encryption_key: str = ""
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    def get_cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
