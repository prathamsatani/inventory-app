"""The production path: schema bot already exists (deploy/postgres/init-roles.sh)
before the bot's first migration runs."""

import os
import subprocess

from sqlalchemy import create_engine, text

from tests.conftest import BASE_URL, ROOT

DB = os.environ.get("BOT_TEST_DB", "bot_test") + "_presch"


def test_upgrade_commits_when_schema_already_exists():
    admin = create_engine(f"{BASE_URL}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{DB}"'))
    url = f"{BASE_URL}/{DB}"
    eng = create_engine(url)
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE SCHEMA bot"))
        # A fresh process, as in the container (alembic's config is per process).
        subprocess.run(
            ["uv", "run", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env={**os.environ, "BOT_DATABASE_URL": url},
            check=True,
            capture_output=True,
        )
        with eng.connect() as conn:
            tables = set(
                conn.scalars(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'bot'")
                )
            )
        assert {
            "inbound_messages",
            "contacts",
            "onboarding",
            "alembic_version",
        } <= tables
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
        admin.dispose()
