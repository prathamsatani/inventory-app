"""Join approval, account states, phone numbers, preferences, maintenance
(v0.2 FR-ONB-4..10, FR-ADM-1/8/9, FR-NOT-8)."""

import threading
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.audit.models import AuditLog
from src.auth.models import AccountStatus, Role, User
from src.cli import run_maintenance
from src.database import engine
from src.notifications.models import Notification
from src.users import router as users_router

PHONE = "+15550002222"


@pytest.fixture
def pending(make_user):
    return make_user(
        email=None, phone_number=PHONE, fname="Priya", status=AccountStatus.pending
    )


def _actions(db, action):
    return db.scalars(select(AuditLog).where(AuditLog.action == action)).all()


# --- schema


def test_phone_numbers_are_unique(db, make_user):
    make_user(email=None, phone_number=PHONE)
    with pytest.raises(IntegrityError), db.begin_nested():
        make_user(email=None, phone_number=PHONE)


def test_user_needs_a_phone_or_an_email(db, make_user):
    with pytest.raises(IntegrityError), db.begin_nested():
        make_user(email=None)


def test_is_active_follows_status_in_python_and_sql(db, make_user):
    user = make_user(is_active=False)
    assert user.status == AccountStatus.deactivated and not user.is_active
    pend = make_user(status=AccountStatus.pending)
    active_ids = set(db.scalars(select(User.id).where(User.is_active)))
    assert user.id not in active_ids and pend.id not in active_ids


# --- approve / deny


@pytest.mark.parametrize("action", ["approve", "deny"])
def test_decisions_need_user_approve(client, make_user, as_user, pending, action):
    as_user(make_user())
    assert client.post(f"/api/v1/users/{pending.id}/{action}").status_code == 403


def test_approve_activates_audits_and_welcomes(client, db, make_user, as_user, pending):
    admin = as_user(make_user("Admin"))
    r = client.post(f"/api/v1/users/{pending.id}/approve")
    assert r.status_code == 200
    assert r.json()["status"] == "active" and r.json()["is_active"] is True
    db.refresh(pending)
    assert pending.decided_by == admin.id and pending.decided_at is not None
    assert [a.entity_id for a in _actions(db, "member.approved")] == [pending.id]
    note = db.scalar(select(Notification).where(Notification.user_id == pending.id))
    assert note.type == "member.approved" and note.data == {"fname": "Priya"}


def test_deny_marks_denied_and_tells_the_requester(
    client, db, make_user, as_user, pending
):
    as_user(make_user("Admin"))
    r = client.post(f"/api/v1/users/{pending.id}/deny")
    assert r.status_code == 200 and r.json()["status"] == "denied"
    assert len(_actions(db, "member.denied")) == 1
    note = db.scalar(select(Notification).where(Notification.user_id == pending.id))
    assert note.type == "member.denied"


def test_second_decision_is_409_naming_who_decided(client, make_user, as_user, pending):
    first = as_user(make_user("Admin", fname="Alex", lname="Morgan"))
    client.post(f"/api/v1/users/{pending.id}/approve")
    as_user(make_user("Admin"))
    r = client.post(f"/api/v1/users/{pending.id}/deny")
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "not_pending" and err["status"] == "active"
    assert err["decided_by"] == {"id": first.id, "name": "Alex Morgan"}
    assert "Alex Morgan already approved" in err["message"]


def test_decision_on_unknown_user_is_404(client, make_user, as_user):
    as_user(make_user("Admin"))
    assert client.post("/api/v1/users/999999/approve").status_code == 404


def test_reactivate_cannot_bypass_approval(client, make_user, as_user, pending):
    as_user(make_user("Superadmin"))
    r = client.post(f"/api/v1/users/{pending.id}/reactivate")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_deactivated"


# --- join requests list and clear-denial


def test_join_requests_lists_pending_or_denied(client, make_user, as_user, pending):
    as_user(make_user("Admin"))
    make_user()  # active: never listed
    denied = make_user(
        email=None, phone_number="+15550003333", status=AccountStatus.denied
    )
    body = client.get("/api/v1/users/join-requests").json()
    assert [u["id"] for u in body["items"]] == [pending.id] and body["total"] == 1
    item = body["items"][0]
    assert item["phone_number"] == PHONE and item["requested_at"]
    body = client.get("/api/v1/users/join-requests", params={"status": "denied"}).json()
    assert [u["id"] for u in body["items"]] == [denied.id]
    bad = client.get("/api/v1/users/join-requests", params={"status": "active"})
    assert bad.status_code == 422


def test_join_requests_need_user_approve(client, make_user, as_user):
    as_user(make_user())
    assert client.get("/api/v1/users/join-requests").status_code == 403


def test_clear_denial_deletes_the_account_and_audits_it(
    client, db, make_user, as_user, pending
):
    as_user(make_user("Admin"))
    client.post(f"/api/v1/users/{pending.id}/deny")
    r = client.post(f"/api/v1/users/{pending.id}/clear-denial")
    assert r.status_code == 204
    assert db.scalar(select(User).where(User.phone_number == PHONE)) is None
    (row,) = _actions(db, "member.denial_cleared")
    assert row.before["phone_number"] == PHONE and row.before["status"] == "denied"


def test_clear_denial_only_for_denied(client, make_user, as_user, pending):
    as_user(make_user("Admin"))
    r = client.post(f"/api/v1/users/{pending.id}/clear-denial")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_denied"


# --- user admin: phone, status filter, response shape


def test_superadmin_changes_phone_with_its_own_audit(client, db, make_user, as_user):
    as_user(make_user("Superadmin"))
    target = make_user(email=None, phone_number=PHONE)
    r = client.patch(
        f"/api/v1/users/{target.id}", json={"phone_number": "+44 7700 900123"}
    )
    assert r.status_code == 200 and r.json()["phone_number"] == "+447700900123"
    (row,) = _actions(db, "user.phone_changed")
    assert row.before == {"phone_number": PHONE}
    assert row.after == {"phone_number": "+447700900123"}
    assert _actions(db, "user.updated") == []


def test_phone_change_rejects_taken_and_invalid_numbers(client, make_user, as_user):
    as_user(make_user("Superadmin"))
    make_user(email=None, phone_number=PHONE)
    target = make_user()
    r = client.patch(f"/api/v1/users/{target.id}", json={"phone_number": PHONE})
    assert r.status_code == 409 and r.json()["error"]["code"] == "phone_taken"
    r = client.patch(f"/api/v1/users/{target.id}", json={"phone_number": "123"})
    assert r.status_code == 422 and "phone_number" in r.json()["error"]["fields"]


def test_users_can_be_filtered_by_status(client, make_user, as_user, pending):
    as_user(make_user("Superadmin"))
    r = client.get("/api/v1/users", params={"status": "pending"}).json()
    assert [u["id"] for u in r["items"]] == [pending.id]
    assert r["items"][0]["email"] is None and r["items"][0]["status"] == "pending"


def test_users_can_be_searched_by_phone(client, make_user, as_user, pending):
    as_user(make_user("Superadmin"))
    r = client.get("/api/v1/users", params={"q": "5550002"}).json()
    assert [u["id"] for u in r["items"]] == [pending.id]


# --- preferences


def test_member_mutes_and_unmutes_broadcasts(client, make_user, as_user):
    as_user(make_user())
    assert client.get("/api/v1/users/me/preferences").json() == {
        "mute_broadcasts": False
    }
    r = client.patch("/api/v1/users/me/preferences", json={"mute_broadcasts": True})
    assert r.status_code == 200 and r.json() == {"mute_broadcasts": True}
    assert client.get("/api/v1/users/me/preferences").json()["mute_broadcasts"]


def test_preferences_need_a_session(client):
    assert client.get("/api/v1/users/me/preferences").status_code == 401


# --- maintenance


def test_maintenance_expires_old_join_requests_only(db, make_user):
    old = make_user(email=None, phone_number=PHONE, status=AccountStatus.pending)
    fresh = make_user(
        email=None, phone_number="+15550004444", status=AccountStatus.pending
    )
    old_active = make_user()
    db.execute(
        update(User)
        .where(User.id.in_([old.id, old_active.id]))
        .values(created_at=func.now() - timedelta(days=15))
    )
    expired, _ = run_maintenance(db)
    assert expired == 1
    remaining = set(db.scalars(select(User.id)))
    assert old.id not in remaining and {fresh.id, old_active.id} <= remaining
    (row,) = _actions(db, "member.join_expired")
    assert row.entity_id == old.id


def test_maintenance_deletes_notifications_after_180_days(db, make_user):
    user = make_user()
    for age in (181, 10):
        db.add(
            Notification(
                user_id=user.id,
                type="cart.created",
                message="m",
                created_at=func.now() - timedelta(days=age),
            )
        )
    db.flush()
    _, deleted = run_maintenance(db)
    assert deleted == 1
    assert db.scalar(select(func.count()).where(Notification.user_id == user.id)) == 1


# --- concurrency: two Admins tap Approve and Deny at the same moment (real commits)


def _committed_request():
    with Session(engine) as s:
        role = {r.name: r.id for r in s.scalars(select(Role))}
        users = [
            User(
                phone_number="+15558880000",
                fname="New",
                lname="Member",
                status=AccountStatus.pending,
                role_id=role["General User"],
            ),
            User(
                phone_number="+15558880001",
                fname="Alex",
                lname="First",
                role_id=role["Admin"],
            ),
            User(
                phone_number="+15558880002",
                fname="Sam",
                lname="Second",
                role_id=role["Admin"],
            ),
        ]
        s.add_all(users)
        s.commit()
        return [u.id for u in users]


def _purge(ids):
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        for sql in (
            "DELETE FROM notifications WHERE user_id = ANY(:ids)",
            (
                "DELETE FROM audit_log WHERE actor_id = ANY(:ids) OR "
                "(entity_type = 'user' AND entity_id = ANY(:ids))"
            ),
            "DELETE FROM users WHERE id = ANY(:ids)",
        ):
            conn.execute(text(sql), {"ids": ids})


def test_concurrent_decisions_exactly_one_wins(_test_db, monkeypatch):
    target, first, second = ids = _committed_request()
    reached, release = threading.Event(), threading.Event()
    real_notify = users_router.notify
    outcomes = {}

    def paused_notify(*args, **kwargs):  # runs after the row lock, before commit
        if not reached.is_set():
            reached.set()
            release.wait(10)
        return real_notify(*args, **kwargs)

    monkeypatch.setattr(users_router, "notify", paused_notify)

    def decide(name, actor_id, approve):
        with Session(engine) as s:
            try:
                users_router._decide(s, s.get(User, actor_id), target, approve, None)
                outcomes[name] = "ok"
            except HTTPException as e:
                outcomes[name] = e.detail

    try:
        a = threading.Thread(target=decide, args=("a", first, True))
        a.start()
        assert reached.wait(10)
        b = threading.Thread(target=decide, args=("b", second, False))
        b.start()
        b.join(0.5)
        assert b.is_alive()  # waiting on a's row lock
        release.set()
        a.join(10)
        b.join(10)
        assert outcomes["a"] == "ok"
        assert outcomes["b"]["code"] == "not_pending"
        assert outcomes["b"]["decided_by"] == {"id": first, "name": "Alex First"}
        with Session(engine) as s:
            assert s.get(User, target).status == AccountStatus.active
    finally:
        release.set()
        _purge(ids)
