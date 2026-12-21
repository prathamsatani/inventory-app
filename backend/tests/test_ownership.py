"""Vendor ownership (SRS 3.13, design 5.2): Session.check, claim/release/assign,
defaults on create, release on demotion, unowned vendors."""

import io

import pytest
from test_carts import API, add, audits, new_cart, notes, product, vendor
from test_requests import _request

from src.auth.models import User
from src.db import Conflict, Session
from src.products.models import Vendor
from tests.helpers import role_id


def owner_of(vendor_id):
    return Session().get(Vendor, vendor_id).owner_id


# --- data layer ----------------------------------------------------------------------


def test_check_fails_on_a_changed_item_but_checks_do_not_conflict(db):
    v = vendor(db)
    a, b = Session(), Session()
    a.check(a.get(Vendor, v.id))
    b.check(b.get(Vendor, v.id))
    a.add(Vendor(name="Check A"))
    b.add(Vendor(name="Check B"))
    a.commit()
    b.commit()  # only checked, never written: no conflict

    stale = Session()
    stale.check(stale.get(Vendor, v.id))
    writer = Session()
    writer.get(Vendor, v.id).notes = "changed"
    writer.commit()
    stale.add(Vendor(name="Check C"))
    with pytest.raises(Conflict):
        stale.commit()
    assert not any(x.name == "Check C" for x in Session().all(Vendor))


# --- claim / release / assign --------------------------------------------------------


def test_admin_claims_unowned_vendor_once(client, db, make_user, as_user):
    v = vendor(db)
    first = as_user(make_user("Admin"))
    r = client.post(f"{API}/vendors/{v.id}/claim")
    assert r.status_code == 200 and r.json()["owner"]["id"] == first.id
    assert audits(db, "vendor.claimed", v.id)
    as_user(make_user("Admin"))
    r = client.post(f"{API}/vendors/{v.id}/claim")
    assert r.status_code == 409 and r.json()["error"]["code"] == "vendor_owned"
    as_user(make_user())
    assert client.post(f"{API}/vendors/{v.id}/claim").status_code == 403


def test_release_unowns_and_tells_superadmins(client, db, make_user, as_user):
    boss = make_user("Superadmin")
    admin = make_user("Admin")
    v = vendor(db, owner_id=admin.id)
    as_user(make_user("Admin"))
    assert client.post(f"{API}/vendors/{v.id}/release").status_code == 403
    as_user(admin)
    r = client.post(f"{API}/vendors/{v.id}/release")
    assert r.status_code == 200 and r.json()["owner"] is None
    (n,) = notes(db, boss.id, "vendor.unowned")
    assert n.data["vendor"] == v.name and "released" in n.data["why"]
    assert audits(db, "vendor.released", v.id)


def test_release_refused_while_vendor_is_in_open_cart(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = vendor(db, owner_id=admin.id)
    add(client, cart_id, product(db, v=v).id)
    r = client.post(f"{API}/vendors/{v.id}/release")
    assert r.status_code == 409 and r.json()["error"]["code"] == "vendor_in_open_cart"
    assert client.post(f"{API}/carts/{cart_id}/checkout").status_code == 200
    assert client.post(f"{API}/vendors/{v.id}/release").status_code == 200


def test_release_refused_while_a_request_uses_the_vendor(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = vendor(db, owner_id=admin.id)
    as_user(make_user())
    assert _request(client, cart_id, vendor_id=v.id).status_code == 201
    as_user(admin)
    r = client.post(f"{API}/vendors/{v.id}/release")
    assert r.json()["error"]["code"] == "vendor_in_open_cart"


def test_superadmin_assigns_owner(client, db, make_user, as_user):
    admin, general = make_user("Admin"), make_user()
    v = vendor(db)
    as_user(make_user("Admin"))
    r = client.patch(f"{API}/vendors/{v.id}", json={"owner_id": admin.id})
    assert r.status_code == 403  # catalog:manage is not vendor:assign
    boss = as_user(make_user("Superadmin"))
    r = client.patch(f"{API}/vendors/{v.id}", json={"owner_id": admin.id})
    assert r.status_code == 200 and r.json()["owner"]["id"] == admin.id
    r = client.patch(f"{API}/vendors/{v.id}", json={"owner_id": general.id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_owner"
    r = client.patch(f"{API}/vendors/{v.id}", json={"owner_id": None})
    assert r.status_code == 200 and r.json()["owner"] is None
    assert notes(db, boss.id, "vendor.unowned")
    assert len(audits(db, "vendor.owner_changed", v.id)) == 2


# --- defaults on create (FR-OWN-5) ---------------------------------------------------


def test_who_owns_a_new_vendor(client, db, make_user, as_user):
    admin = as_user(make_user("Admin"))
    r = client.post(f"{API}/vendors", json={"name": "Own Default A"})
    assert r.json()["owner"]["id"] == admin.id
    r = client.post(
        f"{API}/vendors", json={"name": "Own Default B", "owner_id": admin.id}
    )
    assert r.status_code == 403  # only vendor:assign holders choose
    boss = as_user(make_user("Superadmin"))
    r = client.post(f"{API}/vendors", json={"name": "Own Default C"})
    assert r.json()["owner"] is None
    assert any(
        n.data["vendor"] == "Own Default C"
        for n in notes(db, boss.id, "vendor.unowned")
    )
    r = client.post(
        f"{API}/vendors", json={"name": "Own Default D", "owner_id": admin.id}
    )
    assert r.json()["owner"]["id"] == admin.id


def test_csv_import_vendors_belong_to_the_importing_admin(
    client, db, make_user, as_user
):
    admin = as_user(make_user("Admin"))
    csv = "name,vendor,price\nImported thing,Imported Vendor Co,1.00\n"
    files = {"file": ("p.csv", io.BytesIO(csv.encode()), "text/csv")}
    assert client.post(f"{API}/products/import", files=files).status_code == 200
    v = next(x for x in Session().all(Vendor) if x.name == "Imported Vendor Co")
    assert v.owner_id == admin.id


def test_vendor_made_while_resolving_belongs_to_cart_owner(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    as_user(make_user("Superadmin"))  # acting on someone else's cart
    body = {
        "new_product": {"name": "Res P", "price": "1", "new_vendor": {"name": "Res V"}}
    }
    r = client.post(f"{API}/carts/{cart_id}/requests/{req_id}/resolve", json=body)
    assert r.status_code == 200
    v = next(x for x in Session().all(Vendor) if x.name == "Res V")
    assert v.owner_id == admin.id


# --- losing the right to own (FR-ADM-11) ---------------------------------------------


def test_demotion_refused_with_open_cart_then_releases_vendors(
    client, db, make_user, as_user
):
    boss = make_user("Superadmin")
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = Session().all(Vendor)
    mine = [x.id for x in v if x.owner_id == admin.id]
    as_user(boss)
    url = f"{API}/users/{admin.id}/role"
    r = client.put(url, json={"role_id": role_id("General User")})
    assert r.status_code == 409 and r.json()["error"]["code"] == "owner_has_open_cart"
    assert Session().get(User, admin.id).role_id == role_id("Admin")
    assert client.post(f"{API}/carts/{cart_id}/cancel").status_code == 200
    assert client.put(url, json={"role_id": role_id("General User")}).status_code == 200
    assert all(owner_of(vid) is None for vid in mine)
    assert notes(db, boss.id, "vendor.unowned")


def test_deactivation_and_denied_override_release_vendors(
    client, db, make_user, as_user
):
    boss = make_user("Superadmin")
    a, b = make_user("Admin"), make_user("Admin")
    va, vb = vendor(db, owner_id=a.id), vendor(db, owner_id=b.id)
    as_user(boss)
    assert client.post(f"{API}/users/{a.id}/deactivate").status_code == 200
    assert owner_of(va.id) is None
    r = client.put(f"{API}/users/{b.id}/overrides/cart:create", json={"allow": False})
    assert r.status_code == 200
    assert owner_of(vb.id) is None


def test_role_losing_cart_create_releases_its_holders_vendors(
    client, db, make_user, as_user
):
    boss = make_user("Superadmin")
    admin = make_user("Admin")
    v = vendor(db, owner_id=admin.id)
    as_user(boss)
    rid = role_id("Admin")
    [role] = [r for r in client.get(f"{API}/roles").json() if r["id"] == rid]
    perms = [p for p in role["permissions"] if p != "cart:create"]
    r = client.patch(f"{API}/roles/{rid}", json={"name": "Admin", "permissions": perms})
    assert r.status_code == 200, r.text
    assert owner_of(v.id) is None


# --- unowned vendors (FR-OWN-7, FR-OWN-8) --------------------------------------------


def test_members_never_see_unowned_vendors_or_products(client, db, make_user, as_user):
    v = vendor(db, name="Unowned Hidden")
    p = product(db, name="Hidden widget", v=v)
    as_user(make_user())
    r = client.get(f"{API}/products", params={"q": "hidden widget"})
    assert r.json()["items"] == []
    assert client.get(f"{API}/products/{p.id}").status_code == 404
    names = [x["name"] for x in client.get(f"{API}/vendors?limit=200").json()["items"]]
    assert "Unowned Hidden" not in names
    as_user(make_user("Admin"))  # catalog:manage sees them, to give them an owner
    r = client.get(f"{API}/products", params={"q": "hidden widget"})
    assert [i["id"] for i in r.json()["items"]] == [p.id]
    assert r.json()["items"][0]["cart"] is None


def test_adding_unowned_product_refused_and_alerts_once_a_day(
    client, db, make_user, as_user
):
    boss = make_user("Superadmin")
    p = product(db)
    as_user(make_user())
    for _ in range(2):
        r = client.post(f"{API}/items", json={"product_id": p.id, "quantity": 1})
        assert r.status_code == 422 and r.json()["error"]["code"] == "vendor_unowned"
    alerts = [
        n
        for n in notes(db, boss.id, "vendor.unowned")
        if n.entity_id == p.vendor_id and "asked" in n.data["why"]
    ]
    assert len(alerts) == 1


def test_product_cannot_move_vendor_while_in_open_cart(client, db, make_user, as_user):
    admin, other = make_user("Admin"), make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db, v=vendor(db, owner_id=admin.id))
    add(client, cart_id, p.id)
    target = vendor(db, owner_id=other.id)
    r = client.patch(f"{API}/products/{p.id}", json={"vendor_id": target.id})
    assert r.status_code == 409 and r.json()["error"]["code"] == "product_in_open_cart"
    assert client.post(f"{API}/carts/{cart_id}/checkout").status_code == 200
    r = client.patch(f"{API}/products/{p.id}", json={"vendor_id": target.id})
    assert r.status_code == 200
