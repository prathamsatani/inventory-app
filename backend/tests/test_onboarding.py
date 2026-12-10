"""Join approval, account states, phone numbers, preferences, maintenance
(v0.2 FR-ONB-4..10, FR-ADM-1/8/9, FR-NOT-8)."""

from datetime import timedelta

import pytest
from fastapi import HTTPException

from src.auth.models import AccountStatus, User
from src.cli import run_maintenance
from src.db import Session, UniqueViolation, now
from src.notifications.models import Notification
from src.users import router as users_router
from tests.helpers import audit_rows
from tests.helpers import fresh as reread

PHONE = "+15550002222"


@pytest.fixture
def pending(make_user):
    return make_user(
        email=None, phone_number=PHONE, fname="Priya", status=AccountStatus.pending
    )


def _actions(db, action):
    return audit_rows(action=action)


def _notes(user_id):
    return Session().all(Notification, user_id)


# --- schema


def test_phone_numbers_are_unique(db, make_user):
    make_user(email=None, phone_number=PHONE)
    with pytest.raises(UniqueViolation):
        make_user(email=None, phone_number=PHONE)


def test_user_needs_a_phone_or_an_email(db, make_user):
    with pytest.raises(ValueError):
        make_user(email=None)


def test_is_active_follows_status(db, make_user):
    user = make_user(is_active=False)
    assert user.status == AccountStatus.deactivated and not user.is_active
    pend = make_user(status=AccountStatus.pending)
    active_ids = {u.id for u in Session().all(User) if u.is_active}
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
    pending = reread(pending)
    assert pending.decided_by == admin.id and pending.decided_at is not None
    assert [a.entity_id for a in _actions(db, "member.approved")] == [pending.id]
    (note,) = _notes(pending.id)
    assert note.type == "member.approved" and note.data == {"fname": "Priya"}


def test_deny_marks_denied_and_tells_the_requester(
    client, db, make_user, as_user, pending
):
    as_user(make_user("Admin"))
    r = client.post(f"/api/v1/users/{pending.id}/deny")
    assert r.status_code == 200 and r.json()["status"] == "denied"
    assert len(_actions(db, "member.denied")) == 1
    (note,) = _notes(pending.id)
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
    assert not any(u.phone_number == PHONE for u in Session().all(User))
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
    for u in (old, old_active):
        u.created_at = now() - timedelta(days=15)
    db.commit()
    assert run_maintenance(db) == 1
    remaining = {u.id for u in Session().all(User)}
    assert old.id not in remaining and {fresh.id, old_active.id} <= remaining
    (row,) = _actions(db, "member.join_expired")
    assert row.entity_id == old.id


def test_notifications_expire_after_180_days_by_ttl(db, make_user):
    n = db.add(Notification(user_id=make_user().id, type="cart.created", message="m"))
    assert n.extra()["expires_at"] == int(
        (n.created_at + timedelta(days=180)).timestamp()
    )


# --- concurrency: two Admins tap Approve and Deny at the same moment


def test_concurrent_decisions_exactly_one_wins(db, make_user, monkeypatch):
    target = make_user(
        email=None, phone_number="+15558880000", status=AccountStatus.pending
    )
    first = make_user("Admin", fname="Alex", lname="First")
    second = make_user("Admin", fname="Sam", lname="Second")
    real_notify = users_router.notify
    outcomes = {}

    def decide(name, actor_id, approve):
        s = Session()
        try:
            users_router._decide(s, s.get(User, actor_id), target.id, approve, None)
            outcomes[name] = "ok"
        except HTTPException as e:
            outcomes[name] = e.detail

    def notify_after_b_decides(
        *args, **kwargs
    ):  # a has read the request, not committed
        if "b" not in outcomes:
            outcomes["b"] = None
            decide("b", second.id, False)
        return real_notify(*args, **kwargs)

    monkeypatch.setattr(users_router, "notify", notify_after_b_decides)
    decide("a", first.id, True)
    # b committed first; a's commit failed on _v and its retry names the decider.
    assert outcomes["b"] == "ok"
    assert outcomes["a"]["code"] == "not_pending"
    assert outcomes["a"]["decided_by"] == {"id": second.id, "name": "Sam Second"}
    assert Session().get(User, target.id).status == AccountStatus.denied
