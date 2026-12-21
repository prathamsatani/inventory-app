"""Session auth through the real current_user: cookies, revocation, renewal, rate limit."""

import time
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from main import app
from src.auth import router as auth_router
from src.auth import security
from src.config import settings
from tests.helpers import audit_row, audit_rows

PW = "correct-horse-battery"
MEMBER_EMAIL = "member@example.org"


@pytest.fixture
def api(client):
    # The conftest client reports host "testclient", which isn't a valid INET for
    # audit_log.ip; audit-writing routes need a real address.
    return TestClient(app, client=("10.0.0.1", 50000))


@pytest.fixture
def member(make_user):
    # Admin: since v0.2 only users with an Admin-level permission use the console.
    return make_user(
        "Admin", email="member@example.org", hashed_password=security.hash_password(PW)
    )


def _login(api, email="member@example.org", password=PW):
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def _token(user, **claims):
    now = int(time.time())
    base = {"sub": str(user.id), "ver": user.token_version, "iat": now}
    base |= {"exp": now + 3600, "auth_time": now, **claims}
    return jwt.encode(base, settings.jwt_secret, algorithm="HS256")


def _me(api, token):
    return api.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})


def test_register_route_is_gone(api):
    # v0.2 FR-AUTH-1: members join on WhatsApp; there is no web sign-up.
    r = api.post(
        "/api/v1/auth/register",
        json={"email": "new@example.org", "password": PW, "fname": "N", "lname": "U"},
    )
    assert r.status_code in (404, 405)


def test_general_user_console_login_is_refused_without_a_cookie(api, db, make_user):
    make_user(email="plain@example.org", hashed_password=security.hash_password(PW))
    r = _login(api, email="plain@example.org")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "no_console_access"
    assert "set-cookie" not in r.headers
    # Right password: not a failed login, so it can't lock the account.
    assert audit_rows(action="auth.login_failed") == []


def test_bot_only_member_without_password_cannot_log_in(api, make_user):
    make_user("Admin", email="nopw@example.org", hashed_password=None)
    assert _login(api, email="nopw@example.org").status_code == 401


def test_login_sets_cookie_and_audits(api, db, member):
    r = _login(api, email="  Member@Example.org ")
    assert r.status_code == 200
    assert r.json()["id"] == member.id
    assert security.COOKIE in r.cookies
    assert api.get("/api/v1/users/me").status_code == 200
    assert audit_row(actor_id=member.id).action == "auth.login"


def test_login_failure_is_generic_and_audited(api, db, member):
    for email in ("member@example.org", "nobody@example.org"):
        r = _login(api, email=email, password="wrong-password")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_credentials"
    failed = [r.after for r in audit_rows(action="auth.login_failed")]
    assert {a["email"] for a in failed} == {"member@example.org", "nobody@example.org"}


def test_inactive_user_cannot_log_in(api, member):
    member.is_active = False
    assert _login(api).status_code == 401


def test_login_rate_limited_after_five_failures_per_email(api, member):
    for _ in range(5):
        assert _login(api, password="wrong-password").status_code == 401
    other_ip = TestClient(app, client=("10.0.0.2", 50000))
    r = _login(other_ip)  # right password, different IP: the email is still locked
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert 0 < int(r.headers["Retry-After"]) <= 900


def test_login_rate_limited_per_ip(api, member):
    for n in range(5):
        _login(api, email=f"guess{n}@example.org", password="wrong-password")
    assert _login(api).status_code == 429
    assert _login(TestClient(app, client=("10.0.0.3", 1))).status_code == 200


def test_overlapping_failed_logins_are_each_counted(api, member, monkeypatch):
    # Each login starts while the one before is still checking its password.
    statuses, real = [], security.verify_password

    def verify(*args):
        while len(statuses) < 9:
            i = len(statuses)
            statuses.append(None)
            statuses[i] = _login(api, password="wrong-password").status_code
        return real(*args)

    monkeypatch.setattr(security, "verify_password", verify)
    statuses.append(_login(api, password="wrong-password").status_code)
    assert len(statuses) == 10 and statuses.count(401) == 5
    assert statuses.count(429) == 5


def test_password_reset_emails_are_limited_per_email(api, member, monkeypatch):
    sent = []
    monkeypatch.setattr(auth_router, "_send_reset_email", lambda *a: sent.append(a))
    for _ in range(6):
        r = api.post(
            "/api/v1/auth/password-reset/request", json={"email": MEMBER_EMAIL}
        )
        assert r.status_code == 202  # the same answer past the limit
    assert len(sent) == 5


def test_login_limit_spans_the_window_boundary(api, member, monkeypatch):
    boundary = datetime(2026, 12, 20, 12, 15, tzinfo=UTC)
    monkeypatch.setattr(auth_router, "now", lambda: boundary - timedelta(seconds=1))
    for _ in range(5):
        assert _login(api, password="wrong-password").status_code == 401
    monkeypatch.setattr(auth_router, "now", lambda: boundary)
    assert _login(api, password="wrong-password").status_code == 429


def test_logout_revokes_every_session_and_clears_cookie(api, member):
    _login(api)
    other = TestClient(app, client=("10.0.0.4", 1))
    _login(other)
    r = api.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert (
        'session=""' in r.headers["set-cookie"]
        or "Max-Age=0" in r.headers["set-cookie"]
    )
    assert other.get("/api/v1/users/me").status_code == 401


def test_missing_token_is_401(api):
    r = api.get("/api/v1/users/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"


def test_bearer_token_is_accepted(api, member):
    assert _me(api, _token(member)).status_code == 200


def test_bad_tokens_are_401(api, member):
    wrong_key = jwt.encode(
        {"sub": str(member.id), "ver": 0, "iat": 0, "exp": 2**31}, "x" * 32, "HS256"
    )
    for token in (
        "garbage",
        wrong_key,
        _token(member, exp=int(time.time()) - 1),
        _token(member, ver=member.token_version + 1),
        _token(member, purpose="reset"),
        security.reset_token(member),
    ):
        assert _me(api, token).status_code == 401


def test_token_rejected_after_version_bump(api, member):
    token = _token(member)
    member.token_version += 1
    assert _me(api, token).status_code == 401


def test_token_rejected_for_inactive_user(api, member):
    token = _token(member)
    member.is_active = False
    assert _me(api, token).status_code == 401


def test_sliding_renewal_when_under_thirty_minutes_left(api, member):
    r = _me(api, _token(member, exp=int(time.time()) + 600))
    assert r.status_code == 200
    renewed = r.cookies[security.COOKIE]
    assert security.decode(renewed)["exp"] > time.time() + 3000


def test_renewal_keeps_original_auth_time(api, member):
    auth_time = int(time.time()) - 3600
    r = _me(api, _token(member, exp=int(time.time()) + 60, auth_time=auth_time))
    assert security.decode(r.cookies[security.COOKIE])["auth_time"] == auth_time


def test_renewal_survives_304_from_polled_endpoint(api, member):
    # The cart/notification pollers mostly get 304s; sessions must still slide.
    token = _token(member, exp=int(time.time()) + 600)
    hdrs = {"Authorization": f"Bearer {token}"}
    etag = api.get("/api/v1/notifications/unread-count", headers=hdrs).headers["etag"]
    api.cookies.clear()  # drop the cookie renewed above; resend the near-expiry token
    r = api.get(
        "/api/v1/notifications/unread-count", headers=hdrs | {"If-None-Match": etag}
    )
    assert r.status_code == 304
    assert security.decode(r.cookies[security.COOKIE])["exp"] > time.time() + 3000


def test_logout_near_expiry_is_not_reissued_a_cookie(api, member):
    api.cookies.set(security.COOKIE, _token(member, exp=int(time.time()) + 600))
    r = api.post("/api/v1/auth/logout")
    assert r.status_code == 204
    assert not r.cookies.get(security.COOKIE)


def test_no_renewal_with_plenty_of_time_left(api, member):
    assert "set-cookie" not in _me(api, _token(member)).headers


def test_no_renewal_after_max_session_age(api, member):
    old = int(time.time()) - 8 * 86400
    r = _me(api, _token(member, exp=int(time.time()) + 600, auth_time=old))
    assert r.status_code == 200
    assert "set-cookie" not in r.headers


def test_password_reset_request_is_always_202(api, capsys):
    r = api.post("/api/v1/auth/password-reset/request", json={"email": "nobody@x.org"})
    assert r.status_code == 202
    assert "reset-password" not in capsys.readouterr().out


def test_password_reset_flow_is_single_use(api, member, capsys):
    api.post(
        "/api/v1/auth/password-reset/request", json={"email": "MEMBER@example.org"}
    )
    out = capsys.readouterr().out
    assert f"{settings.frontend_url}/reset-password?token=" in out
    token = out.split("token=")[1].split()[0]
    session = _token(member)

    confirm = {"token": token, "password": "brand-new-password"}
    assert (
        api.post("/api/v1/auth/password-reset/confirm", json=confirm).status_code == 204
    )
    assert _me(api, session).status_code == 401  # old sessions end
    assert _login(api, password="brand-new-password").status_code == 200

    again = api.post("/api/v1/auth/password-reset/confirm", json=confirm)
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


def test_password_reset_rejects_session_token_and_email_password(api, member):
    r = api.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": _token(member), "password": "brand-new-password"},
    )
    assert r.status_code == 400
    r = api.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": security.reset_token(member), "password": "member@example.org"},
    )
    assert r.status_code == 422
    assert "password" in r.json()["error"]["fields"]


def test_cross_origin_writes_are_rejected(api, member):
    r = api.post(
        "/api/v1/auth/login",
        json={"email": "member@example.org", "password": PW},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"


def test_frontend_origin_and_safe_methods_pass(api, member):
    ok = api.post(
        "/api/v1/auth/login",
        json={"email": "member@example.org", "password": PW},
        headers={"Origin": settings.frontend_url},
    )
    assert ok.status_code == 200
    r = api.get("/api/v1/users/me", headers={"Origin": "https://evil.example"})
    assert r.status_code == 200
