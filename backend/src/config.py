import os
from dataclasses import dataclass

# No credentials: works with Postgres.app and the docker-compose db (trust auth, dev only).
DEV_DATABASE_URL = "postgresql+psycopg2://postgres@localhost:5432/inventory"


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    migration_database_url: str
    jwt_secret: str
    access_token_minutes: int
    session_max_days: int
    frontend_url: str
    smtp_host: str | None
    smtp_port: int
    smtp_user: str | None
    smtp_password: str | None
    mail_from: str | None

    @property
    def is_prod(self) -> bool:
        return self.app_env == "production"


def load(env=os.environ) -> Settings:
    app_env = env.get("APP_ENV", "development")
    if app_env == "production":
        missing = [k for k in ("DATABASE_URL", "JWT_SECRET") if not env.get(k)]
        if missing:
            raise RuntimeError(f"Missing required env vars: {', '.join(missing)}")
        if len(env["JWT_SECRET"]) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters")
    database_url = env.get("DATABASE_URL", DEV_DATABASE_URL)
    return Settings(
        app_env=app_env,
        database_url=database_url,
        migration_database_url=env.get("MIGRATION_DATABASE_URL", database_url),
        jwt_secret=env.get("JWT_SECRET", "dev-only-secret-change-me-in-production"),
        access_token_minutes=int(env.get("ACCESS_TOKEN_MINUTES", 60)),
        session_max_days=int(env.get("SESSION_MAX_DAYS", 7)),
        frontend_url=env.get("FRONTEND_URL", "http://localhost:3000").rstrip("/"),
        smtp_host=env.get("SMTP_HOST") or None,
        smtp_port=int(env.get("SMTP_PORT", 587)),
        smtp_user=env.get("SMTP_USER") or None,
        smtp_password=env.get("SMTP_PASSWORD") or None,
        mail_from=env.get("MAIL_FROM") or None,
    )


settings = load()
