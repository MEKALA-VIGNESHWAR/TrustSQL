"""Application configuration loaded from environment variables."""

import json
from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, model_validator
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
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # Required database URL (no hardcoded credential defaults)
    app_db_url: str = Field(..., min_length=1)
    target_db_url: str = ""
    server_sources_json: str = "[]"

    # Auth & security
    auth_enabled: bool = True
    jwt_secret: str = ""
    jwt_expire_minutes: int = Field(default=30, ge=5, le=1440)
    auth_rate_limit: str = "10/minute"
    encryption_key: str = ""

    # LLM configuration
    llm_provider: str = "anthropic"
    llm_model: str = "claude-sonnet-5-5"
    llm_model_fast: str = "claude-haiku-5-5"
    llm_api_key: str = ""
    llm_timeout_s: float = Field(default=30.0, ge=1.0, le=180.0)
    llm_cost_table_json: str = (
        '{"claude-sonnet-5-5":{"input_per_1m":3.0,"output_per_1m":15.0},'
        '"claude-haiku-5-5":{"input_per_1m":0.8,"output_per_1m":4.0}}'
    )
    ollama_url: str = "http://localhost:11434"
    gemini_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"

    # Embeddings & vector store
    embedding_model: str = "all-MiniLM-L6-v2"
    chroma_persist_dir: str = "./data/chroma"
    retrieval_top_k: int = Field(default=6, ge=1, le=30)
    retrieval_preload_embeddings: bool = False

    # Privacy
    send_sample_values: bool = True
    pii_masking_enabled: bool = True
    pii_column_patterns: str = "ssn,password,password_hash,secret,token,api_key,credit_card,card_number"

    # File uploads & staging
    max_upload_mb: int = Field(default=25, ge=1, le=200)
    max_zip_uncompressed_mb: int = Field(default=100, ge=1, le=500)
    upload_staging_dir: str = "./data/uploads"
    dataset_retention_hours: int = Field(default=24, ge=1, le=8760)

    # Pipeline & safety settings
    num_candidates: int = Field(default=3, ge=1, le=5)
    enable_retrieval: bool = True
    enable_semantic_layer: bool = True
    enable_validation_repair: bool = True
    enable_multi_candidate: bool = True
    enable_confidence_abstain: bool = True
    query_timeout_s: int = Field(default=10, ge=1, le=120)
    row_limit: int = Field(default=1000, ge=1, le=10000)
    cost_threshold: int = Field(default=100000, ge=1)
    confidence_abstain: float = Field(default=0.35, ge=0.0, le=1.0)
    confidence_model_path: str = "./data/confidence_model.pkl"
    cache_ttl_s: int = Field(default=3600, ge=0)
    daily_question_quota: int = Field(default=500, ge=1)
    daily_llm_budget_usd: float = Field(default=5.0, ge=0.0)
    max_concurrent_queries: int = Field(default=5, ge=1, le=100)
    insights_enabled: bool = True

    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    trusted_hosts: str = "localhost,127.0.0.1,testserver"
    global_rate_limit: str = "120/minute"
    max_request_bytes: int = Field(default=27262976, ge=1024)
    enforce_migrations: bool = False
    metrics_enabled: bool = True

    # Background jobs & scheduled report delivery
    redis_url: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "reports@trustsql.local"
    smtp_use_tls: bool = True
    report_outbox_dir: str = "./data/report_outbox"

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Refuse unsafe configuration combinations, especially in production."""
        if self.app_env == "production":
            if not self.auth_enabled:
                raise ValueError("AUTH_ENABLED cannot be false when APP_ENV=production.")
            if (
                not self.jwt_secret
                or self.jwt_secret.startswith("replace-with-")
                or self.jwt_secret.startswith("CHANGE_ME_")
            ):
                raise ValueError("JWT_SECRET must be set to a valid secret in production.")
            if (
                not self.encryption_key
                or self.encryption_key.startswith("replace-with-")
                or self.encryption_key.startswith("CHANGE_ME_")
            ):
                raise ValueError("ENCRYPTION_KEY must be set to a valid secret in production.")
        return self

    def get_cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def get_trusted_hosts_list(self) -> list[str]:
        """Parse comma-separated trusted hosts into a clean list."""
        return [host.strip() for host in self.trusted_hosts.split(",") if host.strip()]

    def get_pii_column_patterns(self) -> list[str]:
        """Return lowercased column-name substrings that should be masked as PII."""
        return [p.strip().lower() for p in self.pii_column_patterns.split(",") if p.strip()]

    def get_llm_cost_table(self) -> dict[str, dict[str, float]]:
        """Parse per-1M-token pricing table from LLM_COST_TABLE_JSON."""
        parsed: Any = json.loads(self.llm_cost_table_json)
        table: dict[str, dict[str, float]] = {}
        if isinstance(parsed, dict):
            for model, rates in parsed.items():
                if isinstance(model, str) and isinstance(rates, dict):
                    table[model] = {
                        "input_per_1m": float(rates.get("input_per_1m", 0.0)),
                        "output_per_1m": float(rates.get("output_per_1m", 0.0)),
                    }
        return table

    def get_server_sources_catalog(self) -> list[dict[str, str]]:
        """Return server-declared data sources from SERVER_SOURCES_JSON or TARGET_DB_URL."""
        parsed: Any = json.loads(self.server_sources_json)
        sources: list[dict[str, str]] = []
        if isinstance(parsed, list):
            for item in parsed:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("id"), str)
                    and isinstance(item.get("name"), str)
                    and isinstance(item.get("dialect"), str)
                    and isinstance(item.get("dsn"), str)
                ):
                    sources.append(
                        {
                            "id": item["id"],
                            "name": item["name"],
                            "dialect": item["dialect"],
                            "dsn": item["dsn"],
                        }
                    )
        if not sources and self.target_db_url:
            if self.target_db_url.startswith("sqlite"):
                dialect = "sqlite"
            elif self.target_db_url.startswith("duckdb"):
                dialect = "duckdb"
            elif self.target_db_url.startswith("mysql"):
                dialect = "mysql"
            else:
                dialect = "postgresql"
            sources.append(
                {
                    "id": "demo_shop",
                    "name": "Demo Shop",
                    "dialect": dialect,
                    "dsn": self.target_db_url,
                }
            )
        return sources


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()  # type: ignore[call-arg]
