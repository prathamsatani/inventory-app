"""Shared test harness: a real Postgres test DB (constraints, enums and triggers are
part of the design, so no SQLite).

- TEST_DB picks the database name (default inventory_test). It is dropped, recreated
  and migrated once per test session, so parallel runs need distinct names.
- `db`: a session whose work is rolled back after each test.
- `client`: TestClient with get_db overridden to use `db`.
- `make_user(role="General User", **fields)`: insert a user.
- `as_user(user)`: authenticate the client as that user (overrides current_user).
"""

import os
from itertools import count

BASE_URL = os.environ.get(
    "TEST_PG_URL", "postgresql+psycopg2://postgres@localhost:5432"
)
TEST_DB = os.environ.get("TEST_DB", "inventory_test")
os.environ["DATABASE_URL"] = f"{BASE_URL}/{TEST_DB}"
os.environ.pop("MIGRATION_DATABASE_URL", None)

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from alembic import command
from main import app
from src.auth.dependencies import current_user, get_db
from src.auth.models import Role, User
from src.database import engine

_emails = count(1)


@pytest.fixture(scope="session")
def _test_db():
    admin = create_engine(f"{BASE_URL}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    admin.dispose()
    command.upgrade(
        Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head"
    )


@pytest.fixture
def db(_test_db):
    conn = engine.connect()
    outer = conn.begin()
    # Code under test may commit; commits release savepoints, the outer txn rolls back.
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    outer.rollback()
    conn.close()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    # Real IP: audit_log.ip is INET, and the default host "testclient" is not.
    yield TestClient(app, client=("127.0.0.1", 50000))
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(db):
    def make(role: str = "General User", **fields) -> User:
        n = next(_emails)
        user = User(
            email=fields.pop("email", f"user{n}@example.org"),
            fname=fields.pop("fname", "Test"),
            lname=fields.pop("lname", f"User{n}"),
            hashed_password=fields.pop("hashed_password", "not-a-real-hash"),
            role_id=db.scalar(select(Role.id).where(Role.name == role)),
            **fields,
        )
        db.add(user)
        db.flush()
        return user

    return make


@pytest.fixture
def as_user():
    def login(user: User) -> User:
        app.dependency_overrides[current_user] = lambda: user
        return user

    return login
