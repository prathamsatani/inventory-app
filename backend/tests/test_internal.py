"""Bot-only API (v0.2 design 6.4): service key, identify, join, bot tokens, outbox."""

import dataclasses
import threading
import time
from datetime import timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from main import app
from src.audit.models import AuditLog
from src.auth import security
from src.auth.dependencies import current_user
from src.auth.models import AccountStatus, User
from src.config import settings
from src.database import engine
from src.internal import router as internal
from src.notifications.models import ChannelStatus, Notification
from src.notifications.service import notify

KEY = "k" * 40
PHONE = "+15550001111"


@pytest.fixture
def bot(client, monkeypatch):
    monkeypatch.setattr(
        internal, "settings", dataclasses.replace(settings, bot_service_key=KEY)
    )
    api = TestClient(app, client=("10.0.0.9", 1), headers={"X-Service-Key": KEY})
    return api


def _identify(bot, phone=PHONE):
    return bot.post("/api/v1/internal/identify", json={"phone": phone})


# --- service key


@pytest.mark.parametrize("headers", [{}, {"X-Service-Key": "wrong" * 8}])
def test_internal_rejects_missing_or_wrong_service_key(bot, headers):
    api = TestClient(app, client=("10.0.0.9", 1), headers=headers)
    r = api.post("/api/v1/internal/identify", json={"phone": PHONE})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_service_key"


def test_internal_is_disabled_without_a_configured_key(client):
    r = TestClient(app, headers={"X-Service-Key": KEY}).post(
        "/api/v1/internal/identify", json={"phone": PHONE}
    )
    assert r.status_code == 503


def test_internal_routes_are_not_in_the_public_schema(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    assert not [p for p in paths if "/internal/" in p]


# --- identify


def test_identify_unknown_number(bot):
    assert _identify(bot).json() == {"state": "unknown", "user": None, "token": None}


@pytest.mark.parametrize("state", ["pending", "denied", "deactivated"])
def test_identify_non_active_states_get_no_token(bot, make_user, state):
    make_user(email=None, phone_number=PHONE, status=AccountStatus(state))
    assert _identify(bot).json() == {"state": state, "user": None, "token": None}


def test_identify_normalizes_whatsapp_ids(bot, make_user):
    make_user(email=None, phone_number=PHONE)
    assert _identify(bot, "15550001111").json()["state"] == "active"
    assert _identify(bot, "+1 (555) 000-1111").json()["state"] == "active"


def test_identify_rejects_invalid_phone(bot):
    assert _identify(bot, "12ab").status_code == 422


def test_identify_active_returns_user_and_10_minute_bot_token(bot, make_user):
    user = make_user("Admin", email=None, phone_number=PHONE, fname="Priya")
    body = _identify(bot).json()
    assert body["state"] == "active"
    assert body["user"]["id"] == user.id and body["user"]["fname"] == "Priya"
    assert body["user"]["role"] == "Admin"
    assert "user:approve" in body["user"]["permissions"]
    claims = jwt.decode(body["token"], settings.jwt_secret, algorithms=["HS256"])
    assert claims["ch"] == "wa" and claims["sub"] == str(user.id)
    assert claims["exp"] - claims["iat"] == 10 * 60


# --- bot tokens on the public API


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_bot_token_works_on_public_api_and_is_never_renewed(client, make_user):
    user = make_user(email=None, phone_number=PHONE)
    api = TestClient(app, client=("10.0.0.9", 1))
    r = api.get("/api/v1/users/me", headers=_bearer(security.channel_token(user)))
    assert r.status_code == 200 and r.json()["phone_number"] == PHONE
    assert "set-cookie" not in r.headers
    # Even with < 30 minutes left (a session token would be renewed here).
    assert security.RENEW_BELOW_SECONDS > settings.channel_token_minutes * 60


def test_bot_token_is_refused_as_a_cookie(client, make_user):
    user = make_user(email=None, phone_number=PHONE)
    api = TestClient(app, cookies={security.COOKIE: security.channel_token(user)})
    assert api.get("/api/v1/users/me").status_code == 401


def test_expired_bot_token_is_refused(client, make_user):
    user = make_user(email=None, phone_number=PHONE)
    now = int(time.time())
    token = jwt.encode(
        {"sub": str(user.id), "ver": 0, "iat": now - 700, "exp": now - 100, "ch": "wa"},
        settings.jwt_secret,
        algorithm="HS256",
    )
    assert (
        TestClient(app).get("/api/v1/users/me", headers=_bearer(token)).status_code
        == 401
    )


def test_deactivation_revokes_a_bot_token(client, db, make_user, as_user):
    user = make_user(email=None, phone_number=PHONE)
    token = security.channel_token(user)
    api = TestClient(app, client=("10.0.0.9", 1))
    assert api.get("/api/v1/users/me", headers=_bearer(token)).status_code == 200
    as_user(make_user("Superadmin"))
    assert client.post(f"/api/v1/users/{user.id}/deactivate").status_code == 200
    app.dependency_overrides.pop(current_user)  # back to real token checks
    assert api.get("/api/v1/users/me", headers=_bearer(token)).status_code == 401


def test_actions_with_a_bot_token_are_audited_as_bot(client, db, make_user):
    admin = make_user("Superadmin", email=None, phone_number=PHONE)
    target = make_user()
    api = TestClient(app, client=("10.0.0.9", 1))
    r = api.patch(
        f"/api/v1/users/{target.id}",
        json={"fname": "Renamed"},
        headers=_bearer(security.channel_token(admin)),
    )
    assert r.status_code == 200
    row = db.scalar(select(AuditLog).where(AuditLog.action == "user.updated"))
    assert row.channel == "bot" and row.actor_id == admin.id


# --- join


def test_join_creates_pending_user_audits_and_notifies_approvers(bot, db, make_user):
    admin = make_user("Admin")
    plain = make_user()
    r = bot.post(
        "/api/v1/internal/join",
        json={"phone": "15550001111", "fname": "Priya", "lname": "Shah"},
    )
    assert r.status_code == 201
    user = db.get(User, r.json()["user_id"])
    assert user.status == AccountStatus.pending and user.phone_number == PHONE
    assert user.email is None and user.hashed_password is None
    assert user.role.name == "General User"
    row = db.scalar(select(AuditLog).where(AuditLog.action == "member.join_requested"))
    assert row.actor_id is None and row.entity_id == user.id and row.channel == "bot"
    notes = db.scalars(
        select(Notification).where(Notification.type == "member.join_requested")
    ).all()
    recipients = {n.user_id for n in notes}
    assert admin.id in recipients and plain.id not in recipients
    note = next(n for n in notes if n.user_id == admin.id)
    assert note.data == {"name": "Priya Shah", "phone": PHONE, "user_id": user.id}
    assert "EEA" in note.message  # FR-ONB-11 reminder


def test_join_with_a_known_phone_is_409(bot, make_user):
    make_user(email=None, phone_number=PHONE, status=AccountStatus.denied)
    r = bot.post(
        "/api/v1/internal/join", json={"phone": PHONE, "fname": "A", "lname": "B"}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "phone_taken"


def test_join_requires_names(bot):
    r = bot.post(
        "/api/v1/internal/join", json={"phone": PHONE, "fname": "", "lname": "B"}
    )
    assert r.status_code == 422


def test_pending_user_cannot_use_the_api(client, make_user):
    user = make_user(email=None, phone_number=PHONE, status=AccountStatus.pending)
    token = security.channel_token(user)  # even if one were somehow issued
    r = TestClient(app).get("/api/v1/carts/current", headers=_bearer(token))
    assert r.status_code == 401


# --- outbox


def _notify(db, user, type="request.resolved", **kw):
    notify(db, [user.id], type, "msg", "cart", 1, data={"k": "v"}, **kw)
    db.flush()
    return db.scalar(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.id.desc())
    )


def _claim(bot, limit=20):
    r = bot.post("/api/v1/internal/outbox/claim", json={"limit": limit})
    assert r.status_code == 200
    return r.json()


def test_claim_leases_rows_and_returns_recipient(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE, fname="Priya")
    n = _notify(db, user)
    items = _claim(bot)
    assert [i["id"] for i in items] == [n.id]
    assert items[0]["recipient"] == {
        "user_id": user.id,
        "phone": PHONE,
        "fname": "Priya",
        "status": "active",
    }
    assert items[0]["data"] == {"k": "v"}
    assert items[0]["entity"] == {"type": "cart", "id": 1}
    db.refresh(n)
    assert n.channel_status == ChannelStatus.sending and n.channel_attempts == 1
    assert _claim(bot) == []  # leased: not handed out twice


def test_claim_respects_limit(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE)
    for _ in range(3):
        _notify(db, user)
    assert len(_claim(bot, limit=2)) == 2
    assert len(_claim(bot, limit=2)) == 1


def test_expired_lease_is_claimed_again(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE)
    n = _notify(db, user)
    _claim(bot)
    db.execute(
        update(Notification)
        .where(Notification.id == n.id)
        .values(channel_lease_until=func.now() - timedelta(seconds=1))
    )
    assert [i["id"] for i in _claim(bot)] == [n.id]
    db.refresh(n)
    assert n.channel_attempts == 2


def test_lease_expiry_after_last_attempt_marks_failed(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE)
    n = _notify(db, user)
    db.execute(
        update(Notification)
        .where(Notification.id == n.id)
        .values(
            channel_status=ChannelStatus.sending,
            channel_attempts=3,
            channel_lease_until=func.now() - timedelta(seconds=1),
        )
    )
    assert _claim(bot) == []
    db.refresh(n)
    assert n.channel_status == ChannelStatus.failed


def test_muted_broadcasts_are_skipped_but_personal_ones_sent(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE, mute_broadcasts=True)
    broadcast = _notify(db, user, type="cart.created")
    personal = _notify(db, user, type="item.changed_by_admin")
    assert [i["id"] for i in _claim(bot)] == [personal.id]
    db.refresh(broadcast)
    assert broadcast.channel_status == ChannelStatus.skipped


def test_rows_older_than_24h_are_skipped(bot, db, make_user):
    user = make_user(email=None, phone_number=PHONE)
    n = _notify(db, user)
    db.execute(
        update(Notification)
        .where(Notification.id == n.id)
        .values(created_at=func.now() - timedelta(hours=25))
    )
    assert _claim(bot) == []
    db.refresh(n)
    assert n.channel_status == ChannelStatus.skipped


def test_recipients_without_phone_or_inactive_are_skipped(bot, db, make_user):
    console_only = make_user("Admin")  # no phone
    gone = make_user(email=None, phone_number=PHONE, status=AccountStatus.deactivated)
    a, b = _notify(db, console_only), _notify(db, gone)
    assert _claim(bot) == []
    for n in (a, b):
        db.refresh(n)
        assert n.channel_status == ChannelStatus.skipped


def test_member_decisions_reach_non_active_requesters(bot, db, make_user):
    denied = make_user(email=None, phone_number=PHONE, status=AccountStatus.denied)
    n = _notify(db, denied, type="member.denied")
    assert [i["id"] for i in _claim(bot)] == [n.id]


def test_result_sent_records_message_id(bot, db, make_user):
    n = _notify(db, make_user(email=None, phone_number=PHONE))
    _claim(bot)
    r = bot.post(
        f"/api/v1/internal/outbox/{n.id}/result",
        json={"status": "sent", "wa_message_id": "wamid.1"},
    )
    assert r.status_code == 204
    db.refresh(n)
    assert n.channel_status == ChannelStatus.sent and n.wa_message_id == "wamid.1"
    assert n.channel_lease_until is None


def test_failed_sends_retry_up_to_three_attempts(bot, db, make_user):
    n = _notify(db, make_user(email=None, phone_number=PHONE))
    for attempt in (1, 2, 3):
        assert [i["id"] for i in _claim(bot)] == [n.id]
        bot.post(
            f"/api/v1/internal/outbox/{n.id}/result",
            json={"status": "failed", "error": "131026"},
        )
        db.refresh(n)
        expected = ChannelStatus.failed if attempt == 3 else ChannelStatus.pending
        assert n.channel_status == expected
    assert _claim(bot) == []


def test_result_for_unleased_row_is_409(bot, db, make_user):
    n = _notify(db, make_user(email=None, phone_number=PHONE))
    r = bot.post(f"/api/v1/internal/outbox/{n.id}/result", json={"status": "sent"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_sending"
    assert (
        bot.post("/api/v1/internal/outbox/999999/result", json={"status": "sent"})
    ).status_code == 404


def test_receipts_advance_but_never_regress(bot, db, make_user):
    n = _notify(db, make_user(email=None, phone_number=PHONE))
    _claim(bot)
    bot.post(
        f"/api/v1/internal/outbox/{n.id}/result",
        json={"status": "sent", "wa_message_id": "wamid.2"},
    )

    def receipt(status):
        r = bot.post(
            "/api/v1/internal/outbox/status",
            json={"wa_message_id": "wamid.2", "status": status},
        )
        assert r.status_code == 204
        db.refresh(n)
        return n.channel_status

    assert receipt("read") == ChannelStatus.read
    assert receipt("delivered") == ChannelStatus.read  # late, out of order
    unknown = bot.post(
        "/api/v1/internal/outbox/status",
        json={"wa_message_id": "wamid.unknown", "status": "read"},
    )
    assert unknown.status_code == 204


def test_new_notifications_start_pending_and_carry_data(client, db, make_user):
    user = make_user()
    n = _notify(db, user)
    assert n.channel_status == ChannelStatus.pending and n.data == {"k": "v"}


# --- concurrency: two dispatchers never get the same row (real commits)


def _committed_outbox(count):
    with Session(engine) as s:
        user = User(
            phone_number="+15559990000",
            fname="Out",
            lname="Box",
            role_id=s.scalar(text("SELECT id FROM roles WHERE name = 'General User'")),
        )
        s.add(user)
        s.flush()
        notify(s, [user.id], "request.resolved", "m")
        for _ in range(count - 1):
            s.add(Notification(user_id=user.id, type="request.resolved", message="m"))
        s.commit()
        return user.id


def _purge_user(user_id):
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM notifications WHERE user_id = :u"), {"u": user_id}
        )
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})


def test_concurrent_claims_never_return_the_same_row(_test_db, monkeypatch):
    monkeypatch.setattr(
        internal, "settings", dataclasses.replace(settings, bot_service_key=KEY)
    )
    user_id = _committed_outbox(10)
    try:
        first_locked, release = threading.Event(), threading.Event()
        results = {}
        real_scalar = Session.scalar

        def run(name, pause):
            with Session(engine) as s:
                if pause:
                    # Hold the row locks after the SELECT ... SKIP LOCKED.
                    def scalar(self, *a, **kw):
                        first_locked.set()
                        release.wait(10)
                        return real_scalar(self, *a, **kw)

                    s.scalar = scalar.__get__(s)
                results[name] = [
                    i.id for i in internal.claim(internal.s.ClaimIn(limit=6), s)
                ]

        a = threading.Thread(target=run, args=("a", True))
        a.start()
        assert first_locked.wait(10)
        b = threading.Thread(target=run, args=("b", False))
        b.start()
        b.join(10)  # SKIP LOCKED: b doesn't wait for a's locks
        release.set()
        a.join(10)
        assert len(results["a"]) == 6 and len(results["b"]) == 4
        assert not set(results["a"]) & set(results["b"])
    finally:
        release.set()
        _purge_user(user_id)
