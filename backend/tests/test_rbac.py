"""Roles, per-user overrides and the self / last-Superadmin guards (FR-ADM-2..5)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from main import app
from src.audit.models import AuditLog
from src.auth.models import Role


@pytest.fixture
def api(client):
    # conftest's "testclient" host isn't a valid INET for audit_log.ip.
    return TestClient(app, client=("10.0.2.1", 50000))


def _role_id(db, name):
    return db.scalar(select(Role.id).where(Role.name == name))


@pytest.mark.parametrize("role", ["General User", "Admin"])
def test_rbac_routes_need_rbac_manage(api, db, make_user, as_user, role):
    target = make_user()
    as_user(make_user(role))
    rid = _role_id(db, "General User")
    base = f"/api/v1/users/{target.id}"
    calls = [
        ("put", f"{base}/role", {"role_id": rid}),
        ("put", f"{base}/overrides/cart:checkout", {"allow": True}),
        ("delete", f"{base}/overrides/cart:checkout", None),
        ("get", "/api/v1/roles", None),
        ("post", "/api/v1/roles", {"name": "X", "parent_id": None, "permissions": []}),
        ("patch", f"/api/v1/roles/{rid}", {"name": "Y"}),
        ("get", "/api/v1/permissions", None),
    ]
    for method, path, body in calls:
        kwargs = {"json": body} if body is not None else {}
        assert getattr(api, method)(path, **kwargs).status_code == 403, path


def test_superadmin_changes_role_and_it_is_audited(api, db, make_user, as_user):
    actor = as_user(make_user("Superadmin"))
    target = make_user()
    r = api.put(
        f"/api/v1/users/{target.id}/role", json={"role_id": _role_id(db, "Admin")}
    )
    assert r.status_code == 200
    assert r.json()["role"]["name"] == "Admin"
    assert "cart:checkout" in r.json()["permissions"]
    row = db.scalar(select(AuditLog).where(AuditLog.action == "user.role_changed"))
    assert row.actor_id == actor.id and row.entity_id == target.id
    assert row.before["role"] == "General User" and row.after["role"] == "Admin"


def test_unknown_role_is_422(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    target = make_user()
    r = api.put(f"/api/v1/users/{target.id}/role", json={"role_id": 999999})
    assert r.status_code == 422 and "role_id" in r.json()["error"]["fields"]


def test_cannot_change_own_role_or_overrides(api, db, make_user, as_user):
    me = as_user(make_user("Superadmin"))
    base = f"/api/v1/users/{me.id}"
    for r in (
        api.put(f"{base}/role", json={"role_id": _role_id(db, "Admin")}),
        api.put(f"{base}/overrides/audit:read", json={"allow": False}),
        api.delete(f"{base}/overrides/audit:read"),
    ):
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "cannot_modify_self"


def test_override_deny_beats_role_grant(api, client, make_user, as_user):
    target = make_user("Superadmin")
    as_user(make_user("Superadmin"))
    r = api.put(
        f"/api/v1/users/{target.id}/overrides/audit:read", json={"allow": False}
    )
    assert r.status_code == 200
    assert r.json()["overrides"] == [{"permission": "audit:read", "allow": False}]
    assert "audit:read" not in r.json()["permissions"]
    as_user(target)
    assert api.get("/api/v1/audit").status_code == 403


def test_override_allow_grants_and_delete_removes(api, make_user, as_user):
    target = make_user()
    as_user(make_user("Superadmin"))
    url = f"/api/v1/users/{target.id}/overrides/audit:read"
    assert "audit:read" in api.put(url, json={"allow": True}).json()["permissions"]
    body = api.delete(url).json()
    assert body["overrides"] == [] and "audit:read" not in body["permissions"]


def test_unknown_permission_override_is_404(api, make_user, as_user):
    target = make_user()
    as_user(make_user("Superadmin"))
    r = api.put(f"/api/v1/users/{target.id}/overrides/nope:nope", json={"allow": True})
    assert r.status_code == 404


def test_removing_rbac_manage_from_last_superadmin_role_is_409(
    api, db, make_user, as_user
):
    as_user(make_user("Superadmin"))
    r = api.patch(
        f"/api/v1/roles/{_role_id(db, 'Superadmin')}",
        json={"permissions": ["user:manage", "cart:delete", "audit:read"]},
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "last_superadmin"


def test_demoting_other_superadmin_allowed_while_one_remains(
    api, db, make_user, as_user
):
    as_user(make_user("Superadmin"))
    other = make_user("Superadmin")
    r = api.put(
        f"/api/v1/users/{other.id}/role", json={"role_id": _role_id(db, "Admin")}
    )
    assert r.status_code == 200


def test_role_edit_ok_while_an_override_holder_keeps_rbac_manage(
    api, db, make_user, as_user
):
    # Stripping rbac:manage from the Superadmin role is fine while the actor still
    # holds it through an allow-override.
    actor = make_user("Admin")
    as_user(make_user("Superadmin"))
    api.put(f"/api/v1/users/{actor.id}/overrides/rbac:manage", json={"allow": True})
    as_user(actor)
    sa = db.scalar(select(Role.id).where(Role.name == "Superadmin"))
    r = api.patch(f"/api/v1/roles/{sa}", json={"permissions": ["audit:read"]})
    assert r.status_code == 200


def test_list_roles_shows_inherited_permissions(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    roles = {r["name"]: r for r in api.get("/api/v1/roles").json()}
    admin = roles["Admin"]
    assert admin["parent_id"] == roles["General User"]["id"]
    assert "catalog:read" not in admin["permissions"]
    assert "catalog:read" in admin["effective_permissions"]


def test_list_permissions(api, make_user, as_user):
    as_user(make_user("Superadmin"))
    names = [p["name"] for p in api.get("/api/v1/permissions").json()]
    assert "rbac:manage" in names and len(names) == 18


def test_create_and_edit_role(api, db, make_user, as_user):
    as_user(make_user("Superadmin"))
    parent = _role_id(db, "General User")
    r = api.post(
        "/api/v1/roles",
        json={"name": "Buyer", "parent_id": parent, "permissions": ["cart:checkout"]},
    )
    assert r.status_code == 200
    role = r.json()
    assert role["permissions"] == ["cart:checkout"]
    assert "catalog:read" in role["effective_permissions"]

    r = api.patch(
        f"/api/v1/roles/{role['id']}", json={"name": "Purchaser", "parent_id": None}
    )
    assert r.json()["name"] == "Purchaser" and r.json()["parent_id"] is None
    assert r.json()["effective_permissions"] == ["cart:checkout"]
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity_type == "role"))
    assert list(actions) == ["role.updated", "role.updated"]


def test_role_validation(api, db, make_user, as_user):
    as_user(make_user("Superadmin"))
    general, admin = _role_id(db, "General User"), _role_id(db, "Admin")
    bad = {"name": "X", "parent_id": None, "permissions": ["nope:nope"]}
    r = api.post("/api/v1/roles", json=bad)
    assert r.status_code == 422 and "permissions" in r.json()["error"]["fields"]
    r = api.post(
        "/api/v1/roles", json={"name": "admin", "parent_id": None, "permissions": []}
    )
    assert r.status_code == 409
    r = api.patch(f"/api/v1/roles/{general}", json={"parent_id": admin})
    assert r.status_code == 422 and "parent_id" in r.json()["error"]["fields"]
    r = api.patch(f"/api/v1/roles/{general}", json={"parent_id": general})
    assert r.status_code == 422
    assert api.patch("/api/v1/roles/999999", json={"name": "Z"}).status_code == 404
