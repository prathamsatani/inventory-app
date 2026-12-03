"""Settings from the environment and bot/.env (design 13.2).

Secrets (WA_ACCESS_TOKEN, WA_APP_SECRET, GEMINI_API_KEY, BOT_SERVICE_KEY) are
SecretStr, so they never appear in reprs or logs.
"""

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_DATABASE_URL = "postgresql+psycopg://postgres@localhost:5432/inventory"


class DatabaseSettings(BaseSettings):
    """Only what Alembic and the maintenance CLI need (no WhatsApp secrets)."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    bot_database_url: str = DEV_DATABASE_URL


class Settings(DatabaseSettings):
    app_env: str = "development"

    # Backend
    api_origin: str = "http://localhost:8000"
    bot_service_key: SecretStr
    api_timeout_seconds: float = 10.0

    # WhatsApp Cloud API
    wa_phone_number_id: str
    wa_business_account_id: str = ""
    wa_app_secret: SecretStr
    wa_access_token: SecretStr
    wa_verify_token: SecretStr
    wa_graph_version: str = "v23.0"
    # Overridable so a local fake Meta can stand in (end-to-end checks without Meta).
    wa_graph_base: str = "https://graph.facebook.com"

    # Gemini (M10; unused in M9)
    gemini_api_key: SecretStr | None = None
    llm_provider: str = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_fallback_model: str = "gemini-3.8-flash"

    # Household
    household_timezone: str = "UTC"
    currency: str = "USD"
    session_idle_minutes: int = 30

    # Pipeline tuning (design 7.1, 7.10, 7.12)
    worker_concurrency: int = 8
    worker_poll_seconds: float = 2.0
    outbox_poll_seconds: float = 5.0
    outbox_batch: int = 20
    rate_limit_count: int = 20
    rate_limit_window_seconds: int = 300
    # Start as many background loops as configured; tests switch them off.
    run_workers: bool = True

    @field_validator("api_origin", "wa_graph_base")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("bot_service_key")
    @classmethod
    def _key_length(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("BOT_SERVICE_KEY must be at least 32 characters")
        return v
