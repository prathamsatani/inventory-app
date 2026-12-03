"""Alembic for schema "bot" only; its version table lives in that schema too, so the
bot's migrations never touch the backend's public schema."""

import os
from logging.config import fileConfig

from sqlalchemy import create_engine, pool, text

import src.models  # noqa: F401 - registers the tables
from alembic import context
from src.config import DatabaseSettings
from src.db import SCHEMA, Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    # Tests set BOT_DATABASE_URL in the environment; it wins over bot/.env.
    return os.environ.get("BOT_DATABASE_URL") or DatabaseSettings().bot_database_url


def _include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == SCHEMA
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=SCHEMA,
        include_schemas=True,
        include_name=_include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        # The version table needs the schema first. In production the schema already
        # exists, owned by bot_app (deploy/postgres/init.sql), and bot_app may not
        # create schemas, so only create it when it is missing.
        exists = connection.scalar(
            text("SELECT 1 FROM pg_namespace WHERE nspname = :s"), {"s": SCHEMA}
        )
        if not exists:
            connection.execute(text(f'CREATE SCHEMA "{SCHEMA}"'))
        # End the transaction the check began; otherwise Alembic treats it as an
        # outer transaction, never commits it, and the upgrade is rolled back.
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=SCHEMA,
            include_schemas=True,
            include_name=_include_name,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
