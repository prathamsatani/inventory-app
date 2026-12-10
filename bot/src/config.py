"""Settings from the environment and bot/.env (design 13.2).

Secrets (WA_ACCESS_TOKEN, WA_APP_SECRET, GEMINI_API_KEY, BOT_SERVICE_KEY) are
SecretStr, so they never appear in reprs or logs.
"""

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_env: str = "development"

    # Storage and queue (design 7.11). No INBOUND_QUEUE_URL: handle messages in the
    # webhook process (local development).
    bot_table: str = "inventory-bot"
    dynamodb_endpoint: str | None = None
    inbound_queue_url: str | None = None

    # Backend
    api_origin: str = "http://localhost:8000"
    bot_service_key: SecretStr
    origin_verify: SecretStr | None = None  # ORIGIN_VERIFY: see backend main.py
    api_timeout_seconds: float = 10.0

    # WhatsApp Cloud API
    wa_phone_number_id: str
    wa_business_account_id: str = ""
    wa_app_secret: SecretStr
    wa_access_token: SecretStr
    wa_verify_token: SecretStr
    wa_graph_version: str = "v23.0"
    # WhatsApp Flows (src/forms.py): turn on once `python -m src.forms publish` is done.
    wa_forms: bool = False
    # Overridable so a local fake Meta can stand in (end-to-end checks without Meta).
    wa_graph_base: str = "https://graph.facebook.com"

    # Gemini (design 7.4)
    gemini_api_key: SecretStr | None = None
    llm_provider: str = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_fallback_model: str = "gemini-3.8-flash"
    # Free-tier limits from AI Studio (requests per minute / per day), design 7.12.
    # Input tokens per minute are not paced: household prompts stay far below them.
    llm_rpm: int = 15
    llm_rpd: int = 500
    llm_fallback_rpm: int = 5
    llm_fallback_rpd: int = 20
    llm_max_calls: int = 6  # model calls per user message (7.4)
    llm_timeout_seconds: float = 25.0

    # Household
    household_timezone: str = "UTC"
    currency: str = "USD"
    session_idle_minutes: int = 30

    # Pipeline tuning (design 7.1, 7.10, 7.12)
    outbox_poll_seconds: float = 5.0  # local development only
    outbox_batch: int = 20
    rate_limit_count: int = 20
    rate_limit_window_seconds: int = 300
    # Local development: poll the outbox in the webhook process. Off on AWS (a
    # stream-triggered Lambda dispatches) and in tests.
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
