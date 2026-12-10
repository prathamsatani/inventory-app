"""Shared test harness: DynamoDB mocked in memory by moto, fresh tables per test.

- `db`: a Session on those tables (roles and permissions seeded).
- `client`: TestClient with get_db overridden to use `db`.
- `make_user(role="General User", **fields)`: insert a user.
- `as_user(user)`: authenticate the client as that user (overrides current_user).
"""

import os

os.environ.update(
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_DEFAULT_REGION="us-east-1",
)
os.environ.pop("DYNAMODB_ENDPOINT", None)

from itertools import count

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from main import app
from src import db as dynamo
from src.auth.dependencies import current_user, get_db
from src.auth.models import AccountStatus, User
from src.auth.permissions import role_by_name, seed_rbac

_emails = count(1)


@pytest.fixture
def tables():
    with mock_aws():
        dynamo.reset_client()
        dynamo.create_tables()
        seed_rbac(dynamo.Session())
        yield
    dynamo.reset_client()


@pytest.fixture
def db(tables):
    return dynamo.Session()


@pytest.fixture
def client(db):
    def per_request():
        db.expire()  # each request reads what is stored, like a new session
        return db

    app.dependency_overrides[get_db] = per_request
    yield TestClient(app, client=("127.0.0.1", 50000))
    app.dependency_overrides.clear()


@pytest.fixture
def make_user(db):
    def make(role: str = "General User", **fields) -> User:
        n = next(_emails)
        if "is_active" in fields:
            active = fields.pop("is_active")
            fields["status"] = (
                AccountStatus.active if active else AccountStatus.deactivated
            )
        user = User(
            email=fields.pop("email", f"user{n}@example.org"),
            fname=fields.pop("fname", "Test"),
            lname=fields.pop("lname", f"User{n}"),
            hashed_password=fields.pop("hashed_password", "not-a-real-hash"),
            role_id=role_by_name(db, role).id,
            **fields,
        )
        db.add(user)
        db.commit()
        return user

    return make


@pytest.fixture
def as_user():
    def login(user: User) -> User:
        app.dependency_overrides[current_user] = lambda: user
        return user

    return login
