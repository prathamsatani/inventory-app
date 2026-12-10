"""GET /audit: audit:read only, newest first, filterable (FR-ADM-6)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.audit import service as audit


@pytest.mark.parametrize("role", ["General User", "Admin"])
def test_audit_needs_audit_read(client, make_user, as_user, role):
    as_user(make_user(role))
    assert client.get("/api/v1/audit").status_code == 403


def test_audit_requires_a_session(client):
    assert client.get("/api/v1/audit").status_code == 401


def test_audit_lists_newest_first_with_actor_ref(client, db, make_user, as_user):
    actor = as_user(make_user("Superadmin", fname="Ada", lname="Lovelace"))
    audit.log(db, actor.id, "user.updated", "user", actor.id, {"a": 1}, {"a": 2})
    audit.log(db, None, "auth.login_failed", after={"email": "x@example.org"})
    db.commit()
    # Both rows share the transaction's now(), so the id tiebreak decides the order.
    body = client.get("/api/v1/audit").json()
    assert body["total"] == 2
    first, second = body["items"]
    assert first["action"] == "auth.login_failed" and first["actor"] is None
    assert second["actor"] == {"id": actor.id, "name": "Ada Lovelace"}
    assert second["before"] == {"a": 1} and second["entity_type"] == "user"


def test_audit_filters(client, db, make_user, as_user):
    actor = as_user(make_user("Superadmin"))
    other = make_user()
    audit.log(db, actor.id, "role.updated", "role", 1)
    audit.log(db, other.id, "auth.login", "user", other.id)
    db.commit()
    get = lambda **p: client.get("/api/v1/audit", params=p).json()
    assert [i["action"] for i in get(actor_id=other.id)["items"]] == ["auth.login"]
    assert get(action="role.updated")["total"] == 1
    assert get(entity_type="user")["total"] == 1
    today = datetime.now(UTC).date()
    assert get(**{"from": str(today), "to": str(today)})["total"] == 2
    assert get(to=str(today - timedelta(days=1)))["total"] == 0
    assert get(**{"from": str(today + timedelta(days=1))})["total"] == 0
    page = get(limit=1, offset=1)
    assert page["total"] == 2 and len(page["items"]) == 1
