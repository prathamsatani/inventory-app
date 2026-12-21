"""Profile self-service and user administration (FR-AUTH-4/5, FR-ADM-1)."""

import pytest
from fastapi.testclient import TestClient

from main import app
from src.auth import security
from src.auth.dependencies import current_user
from tests.helpers import audit_row

PW = "correct-horse-battery"


@pytest.fixture
def api(client):
    # conftest's "testclient" host isn't a valid INET for audit_log.ip.
    return TestClient(app, client=("10.0.1.1", 50000))


def test_me_requires_a_session(api):
    assert api.get("/api/v1/users/me").status_code == 401


def test_me_returns_profile_and_effective_permissions(api, make_user, as_user):
    as_user(make_user("Admin", region="North"))
    body = api.get("/api/v1/users/me").json()
    assert body["role"]["name"] == "Admin"
    assert body["region"] == "North"
    assert "cart:checkout" in body["permissions"]
    assert "rbac:manage" not in body["permissions"]
    assert "overrides" not in body


def test_patch_me_updates_profile_and_audits(api, db, make_user, as_user):
    user = as_user(make_user())
    r = api.patch("/api/v1/users/me", json={"fname": "Ada", "region": None})
    assert r.status_code == 200
    assert r.json()["fname"] == "Ada"
    row = audit_row(action="user.updated")
    assert row.entity_id == user.id and row.after == {"fname": "Ada"}


def test_patch_me_rejects_null_name_and_ignores_email(api, make_user, as_user):
    user = as_user(make_user())
    assert api.patch("/api/v1/users/me", json={"fname": None}).status_code == 422
    api.patch("/api/v1/users/me", json={"email": "hijack@example.org"})
    assert user.email != "hijack@example.org"


def test_change_password_needs_current_password(api, make_user):
    make_user(
        "Admin", email="pw@example.org", hashed_password=security.hash_password(PW)
    )
    api.post("/api/v1/auth/login", json={"email": "pw@example.org", "password": PW})
    r = api.post(
        "/api/v1/users/me/password",
        json={"current_password": "wrong-password", "new_password": "another-password"},
    )
    assert r.status_code == 422
    assert "current_password" in r.json()["error"]["fields"]


def test_change_password_rejects_email_as_password(api, make_user):
    make_user(
        "Admin", email="pw@example.org", hashed_password=security.hash_password(PW)
    )
    api.post("/api/v1/auth/login", json={"email": "pw@example.org", "password": PW})
    r = api.post(
        "/api/v1/users/me/password",
        json={"current_password": PW, "new_password": "pw@example.org"},
    )
    assert r.status_code == 422
    assert "new_password" in r.json()["error"]["fields"]


def test_change_password_revokes_other_sessions_keeps_this_one(api, make_user):
    make_user(
        "Admin", email="pw@example.org", hashed_password=security.hash_password(PW)
    )
    creds = {"email": "pw@example.org", "password": PW}
    other = TestClient(app, client=("10.0.1.2", 1))
    other.post("/api/v1/auth/login", json=creds)
    api.post("/api/v1/auth/login", json=creds)
    r = api.post(
        "/api/v1/users/me/password",
        json={"current_password": PW, "new_password": "another-password"},
    )
    assert r.status_code == 204
    assert security.COOKIE in r.cookies
    assert api.get("/api/v1/users/me").status_code == 200
    assert other.get("/api/v1/users/me").status_code == 401


@pytest.mark.parametrize("role", ["General User", "Admin"])
def test_user_admin_routes_need_user_manage(api, make_user, as_user, role):
    target = make_user()
    as_user(make_user(role))
    base = f"/api/v1/users/{target.id}"
    for method, path in [
        ("get", "/api/v1/users"),
        ("get", base),
        ("patch", base),
        ("post", f"{base}/deactivate"),
        ("post", f"{base}/reactivate"),
    ]:
        kwargs = {"json": {}} if method == "patch" else {}
        assert getattr(api, method)(path, **kwargs).status_code == 403, path


def test_list_users_filters_and_paginates(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    make_user(fname="Grace", lname="Hopper", email="grace@example.org")
    make_user(fname="Gracie", is_active=False)
    r = api.get("/api/v1/users", params={"q": "grac"}).json()
    assert r["total"] == 2
    r = api.get("/api/v1/users", params={"q": "grace hop", "is_active": True}).json()
    assert [u["email"] for u in r["items"]] == ["grace@example.org"]
    assert "permissions" not in r["items"][0]
    page = api.get("/api/v1/users", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert api.get("/api/v1/users", params={"limit": 500}).status_code == 422


def test_list_users_filters_by_role(api, make_user, as_user, db):
    admin = make_user("Admin")
    as_user(make_user("Superadmin"))
    r = api.get("/api/v1/users", params={"role_id": admin.role_id}).json()
    assert [u["id"] for u in r["items"]] == [admin.id]


def test_get_user_detail_includes_overrides(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    target = make_user()
    body = api.get(f"/api/v1/users/{target.id}").json()
    assert body["overrides"] == [] and "permissions" in body
    assert api.get("/api/v1/users/999999").status_code == 404


def test_admin_can_edit_user_but_not_to_taken_email(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    make_user(email="taken@example.org")
    target = make_user()
    r = api.patch(f"/api/v1/users/{target.id}", json={"email": "New@Example.org"})
    assert r.status_code == 200 and r.json()["email"] == "new@example.org"
    r = api.patch(f"/api/v1/users/{target.id}", json={"email": "TAKEN@example.org"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_taken"


def test_contact_details_of_a_superadmin_need_rbac_manage(api, make_user, as_user):
    as_user(make_user("Admin", overrides={"user:manage": True}))
    boss = make_user("Superadmin")
    r = api.patch(f"/api/v1/users/{boss.id}", json={"phone_number": "+15550009999"})
    assert r.status_code == 403
    r = api.patch(f"/api/v1/users/{boss.id}", json={"region": "North"})
    assert r.status_code == 200


def test_deactivate_revokes_sessions_and_blocks_login(api, make_user, as_user):
    target = make_user(
        email="leaver@example.org", hashed_password=security.hash_password(PW)
    )
    version = target.token_version
    as_user(make_user("Superadmin"))
    r = api.post(f"/api/v1/users/{target.id}/deactivate")
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert target.token_version == version + 1
    app.dependency_overrides.pop(current_user)
    r = api.post(
        "/api/v1/auth/login", json={"email": "leaver@example.org", "password": PW}
    )
    assert r.status_code == 401


def test_reactivate_restores_access(api, make_user, as_user):
    target = make_user(is_active=False)
    as_user(make_user("Superadmin"))
    r = api.post(f"/api/v1/users/{target.id}/reactivate")
    assert r.status_code == 200 and r.json()["is_active"] is True


def test_cannot_deactivate_self(api, make_user, as_user):
    me = as_user(make_user("Superadmin"))
    for action in ("deactivate", "reactivate"):
        r = api.post(f"/api/v1/users/{me.id}/{action}")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "cannot_modify_self"


def test_deactivating_last_superadmin_is_refused(api, db, make_user, as_user):
    only = make_user("Superadmin")
    # An Admin granted user:manage (but not rbac:manage) tries to lock everyone out.
    admin = make_user("Admin")
    admin.overrides["user:manage"] = True
    db.commit()
    as_user(admin)
    r = api.post(f"/api/v1/users/{only.id}/deactivate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "last_superadmin"
