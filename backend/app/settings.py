from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven application configuration."""

    app_name: str = "AI Research Desk API"
    app_version: str = "0.2.0"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://researchdesk:researchdesk@localhost:5432/researchdesk"
    api_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    fixture_mode: bool = True
    auto_create_schema: bool = False
    log_level: str = "INFO"
    request_timeout_seconds: int = Field(default=15, ge=1, le=120)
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
    api_keys_json: str = "{}"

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
