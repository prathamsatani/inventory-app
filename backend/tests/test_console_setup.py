"""Console sign-in setup via a one-time link the bot sends (v0.2 FR-AUTH-9)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from main import app
from src.audit.models import AuditLog
from src.auth import security
from src.config import settings

PW = "correct-horse-battery"


@pytest.fixture
def api(client):
    return TestClient(app, client=("10.0.0.1", 50000))


@pytest.fixture
def admin(make_user):
    # Joined on WhatsApp: no email or password yet.
    return make_user(
        "Admin", email=None, phone_number="+15550005555", hashed_password=None
    )


def _confirm(api, token, email="admin@example.org", password=PW):
    return api.post(
        "/api/v1/auth/console-setup/confirm",
        json={"token": token, "email": email, "password": password},
    )


def test_admin_gets_a_30_minute_link_with_a_bot_token(api, admin):
    r = api.post(
        "/api/v1/auth/console-setup/link",
        headers={"Authorization": f"Bearer {security.channel_token(admin)}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["url"].startswith(f"{settings.console_url}/console-setup?token=")
    assert body["expires_in_minutes"] == 30
    token = body["url"].split("token=", 1)[1]
    assert security.decode(token, purpose="console_setup")["sub"] == str(admin.id)


def test_general_user_cannot_get_a_link(api, make_user):
    member = make_user(email=None, phone_number="+15550006666")
    r = api.post(
        "/api/v1/auth/console-setup/link",
        headers={"Authorization": f"Bearer {security.channel_token(member)}"},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "no_console_access"


def test_link_needs_a_session(api):
    assert api.post("/api/v1/auth/console-setup/link").status_code == 401


def test_confirm_sets_credentials_signs_in_and_audits(api, db, admin):
    r = _confirm(api, security.console_setup_token(admin), email="Admin@Example.org")
    assert r.status_code == 200
    assert r.json()["email"] == "admin@example.org"
    assert "httponly" in r.headers["set-cookie"].lower()
    row = db.scalar(select(AuditLog).where(AuditLog.action == "auth.console_setup"))
    assert row.actor_id == admin.id and row.channel == "console"
    assert row.after == {"email": "admin@example.org"}
    login = api.post(
        "/api/v1/auth/login", json={"email": "admin@example.org", "password": PW}
    )
    assert login.status_code == 200


def test_setup_link_works_once(api, admin):
    token = security.console_setup_token(admin)
    assert _confirm(api, token).status_code == 200
    again = _confirm(api, token, password="another-password")
    assert again.status_code == 400 and again.json()["error"]["code"] == "invalid_token"


def test_setup_rejects_other_token_kinds(api, admin):
    for token in (security.reset_token(admin), security.channel_token(admin)):
        assert _confirm(api, token).status_code == 400


def test_setup_rejects_a_taken_email(api, admin, make_user):
    make_user(email="taken@example.org")
    r = _confirm(api, security.console_setup_token(admin), email="TAKEN@example.org")
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


@pytest.mark.parametrize(
    "password", ["short", "x" * 129, "admin@example.org", "ADMIN@example.org"]
)
def test_setup_enforces_password_policy(api, admin, password):
    r = _confirm(api, security.console_setup_token(admin), password=password)
    assert r.status_code == 422 and "password" in r.json()["error"]["fields"]


def test_setup_for_a_user_who_lost_admin_rights_is_refused(api, make_user):
    member = make_user(email=None, phone_number="+15550007777")
    r = _confirm(api, security.console_setup_token(member))
    assert r.status_code == 403
