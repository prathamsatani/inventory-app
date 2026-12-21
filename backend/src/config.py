import os
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    app_env: str
    jwt_secret: str
    access_token_minutes: int
    session_max_days: int
    frontend_url: str
    smtp_host: str | None
    smtp_port: int
    smtp_user: str | None
    smtp_password: str | None
    mail_from: str | None
    bot_service_key: str | None
    channel_token_minutes: int
    console_url: str
    origin_verify: str | None
    tz: ZoneInfo  # the household's; date filters and months use it

    @property
    def is_prod(self) -> bool:
        return self.app_env == "production"


def load(env=os.environ) -> Settings:
    app_env = env.get("APP_ENV", "development")
    if env.get("AWS_LAMBDA_FUNCTION_NAME") and app_env != "production":
        raise RuntimeError("APP_ENV must be production on AWS Lambda")
    if app_env == "production":
        missing = [k for k in ("JWT_SECRET",) if not env.get(k)]
        if missing:
            raise RuntimeError(f"Missing required env vars: {', '.join(missing)}")
        if len(env["JWT_SECRET"]) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters")
        if env.get("BOT_SERVICE_KEY") and len(env["BOT_SERVICE_KEY"]) < 32:
            raise RuntimeError("BOT_SERVICE_KEY must be at least 32 characters")
    frontend_url = env.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
    return Settings(
        app_env=app_env,
        jwt_secret=env.get("JWT_SECRET", "dev-only-secret-change-me-in-production"),
        access_token_minutes=int(env.get("ACCESS_TOKEN_MINUTES", 60)),
        session_max_days=int(env.get("SESSION_MAX_DAYS", 7)),
        frontend_url=frontend_url,
        smtp_host=env.get("SMTP_HOST") or None,
        smtp_port=int(env.get("SMTP_PORT", 587)),
        smtp_user=env.get("SMTP_USER") or None,
        smtp_password=env.get("SMTP_PASSWORD") or None,
        mail_from=env.get("MAIL_FROM") or None,
        # Unset: /internal/* answers 503, so the API runs without the bot.
        bot_service_key=env.get("BOT_SERVICE_KEY") or None,
        channel_token_minutes=int(env.get("CHANNEL_TOKEN_MINUTES", 10)),
        console_url=(env.get("CONSOLE_URL") or frontend_url).rstrip("/"),
        # Set on AWS: the Function URL is public, so only requests carrying this
        # secret (added by CloudFront, or by the bot) are served.
        origin_verify=env.get("ORIGIN_VERIFY") or None,
        tz=ZoneInfo(env.get("HOUSEHOLD_TIMEZONE") or "UTC"),
    )


settings = load()


def day_start(d: date) -> datetime:
    """Midnight at the start of `d` in the household's time zone."""
    return datetime.combine(d, time.min, settings.tz)
