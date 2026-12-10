from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven application configuration."""

    app_name: str = "AI Research Desk API"
    app_version: str = "0.2.0"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://researchdesk@localhost:5432/researchdesk"
    api_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    fixture_mode: bool = True
    auto_create_schema: bool = False
    log_level: str = "INFO"
    request_timeout_seconds: int = Field(default=15, ge=1, le=120)
    rate_limit_per_minute: int = Field(default=240, ge=1, le=100_000)
    market_data_provider: str = "fixture"
    market_data_freshness_minutes: int = Field(default=15, ge=1, le=1440)
    yfinance_timeout_seconds: int = Field(default=15, ge=1, le=120)
    upstox_access_token: str | None = None
    upstox_base_url: str = "https://api.upstox.com"
    upstox_instrument_keys_json: str = "{}"
    research_execution_mode: str = "background"
    research_worker_id: str = "research-worker-local"
    research_job_poll_interval_seconds: float = Field(default=2.0, ge=0.1, le=60)
    research_job_max_attempts: int = Field(default=3, ge=1, le=10)
    auth_enabled: bool = False
    auth_mode: str = "api_key"
    api_keys_json: str = "{}"
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    llm_provider: str = "fixture"
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    trusted_proxy_ips: str = ""
    require_research_context_for_orders: bool = False
    metrics_enabled: bool = True
    otel_exporter_otlp_endpoint: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.api_cors_origins.split(",") if origin.strip()]

    @property
    def configured_api_keys(self) -> dict[str, str]:
        """Return user-to-key mappings without logging their values."""
        import json

        try:
            value = json.loads(self.api_keys_json or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("API_KEYS_JSON must be valid JSON.") from exc
        if not isinstance(value, dict) or not all(isinstance(key, str) and isinstance(secret, str) for key, secret in value.items()):
            raise ValueError("API_KEYS_JSON must be a JSON object containing string user IDs and keys.")
        return value

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Reject unsafe production defaults before the API starts serving traffic."""

        if self.environment.strip().lower() != "production":
            return self

        problems: list[str] = []
        if not self.auth_enabled:
            problems.append("AUTH_ENABLED must be true")
        if self.fixture_mode:
            problems.append("FIXTURE_MODE must be false")
        if self.auto_create_schema:
            problems.append("AUTO_CREATE_SCHEMA must be false; use Alembic")
        if self.database_url == "postgresql+psycopg://researchdesk@localhost:5432/researchdesk":
            problems.append("DATABASE_URL must point to the production database")
        if not self.cors_origins or "*" in self.cors_origins:
            problems.append("API_CORS_ORIGINS must contain explicit HTTPS origins")
        if any(not origin.lower().startswith("https://") for origin in self.cors_origins):
            problems.append("API_CORS_ORIGINS must use HTTPS in production")
        oidc_ready = bool(self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url)
        if self.auth_mode.strip().lower() == "oidc":
            if not oidc_ready:
                problems.append("OIDC_ISSUER, OIDC_AUDIENCE, and OIDC_JWKS_URL must be configured")
        elif not self.configured_api_keys:
            problems.append("API_KEYS_JSON must contain at least one managed API key unless AUTH_MODE=oidc")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
