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
        jwt_secret=env.get("JWT_SECRET", "dev-secret-change-me"),
    )


settings = load()
