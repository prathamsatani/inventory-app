"""Several carts (SRS 3.13, design 5.3-5.5, 5.10): routing, the ownership rule,
races, the triage list and who is notified."""

import pytest
from test_carts import API, add, new_cart, notes, product, vendor
from test_requests import REQ, _request

from src.auth.models import User
from src.carts.models import Cart, CartItem, ItemStatus, TriageRequest, TriageStatus
from src.db import Conflict, Session
from src.products import ownership as own
from src.products.models import Vendor
from tests.helpers import role_id


def post_item(client, product_id, **extra):
    return client.post(
        f"{API}/items", json={"product_id": product_id, "quantity": 1} | extra
    )


def not_sure(client, **extra):
    return client.post(f"{API}/requests", json=REQ | {"vendor_id": None} | extra)


def two_owners(client, db, make_user, as_user):
    """Pooja (Groceries) and Ravi (Household), each with a vendor, a product and an
    open cart."""
    pooja = make_user("Admin", fname="Pooja", cart_label="Groceries")
    ravi = make_user("Admin", fname="Ravi", cart_label="Household")
    vp, vr = vendor(db, owner_id=pooja.id), vendor(db, owner_id=ravi.id)
    pp, pr = product(db, v=vp), product(db, v=vr)
    cp, cr = new_cart(client, as_user, pooja), new_cart(client, as_user, ravi)
    return pooja, ravi, vp, vr, pp, pr, cp, cr


# --- carts and routing ---------------------------------------------------------------


def test_each_owner_has_one_open_cart_and_items_follow_the_vendor(
    client, db, make_user, as_user
):
    pooja, ravi, _vp, _vr, pp, pr, cp, cr = two_owners(client, db, make_user, as_user)
    member = as_user(make_user())
    a, b = post_item(client, pp.id), post_item(client, pr.id)
    assert a.status_code == b.status_code == 201
    assert a.json()["cart"] == {
        "id": cp,
        "title": "Groceries",  # defaults to the owner's label
        "owner": {"id": pooja.id, "name": f"Pooja {pooja.lname}"},
    }
    assert b.json()["cart"]["id"] == cr
    carts = client.get(f"{API}/carts/open").json()
    assert {c["id"] for c in carts} == {cp, cr}
    as_user(ravi)
    assert client.get(f"{API}/carts/open").json()[0]["id"] == cr  # own first
    assert client.post(f"{API}/carts", json={}).json()["error"]["code"] == (
        "open_cart_exists"
    )
    lines = [i.user_id for i in Session().all(CartItem, cp)]
    assert lines == [member.id]


def test_opening_a_cart_needs_a_vendor(client, make_user, as_user):
    as_user(make_user("Admin"))
    r = client.post(f"{API}/carts", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_vendors"


def test_closed_cart_gives_a_heads_up(client, db, make_user, as_user):
    ravi = make_user("Admin", fname="Ravi", cart_label="Household")
    p = product(db, v=vendor(db, owner_id=ravi.id))
    as_user(make_user())
    r = post_item(client, p.id)
    assert r.status_code == 409
    e = r.json()["error"]
    assert e["code"] == "cart_not_open" and e["title"] == "Household"
    assert e["owner"]["id"] == ravi.id and "isn't open" in e["message"]
    found = client.get(f"{API}/products/{p.id}").json()["cart"]
    assert found["title"] == "Household" and found["open_cart_id"] is None


def test_stale_expected_cart_is_refused(client, db, make_user, as_user):
    _, _, _, _, pp, _, cp, cr = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    r = post_item(client, pp.id, expect_cart_id=cr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "cart_changed"
    assert r.json()["error"]["cart_id"] == cp
    assert Session().all(CartItem, cp) == []


def test_cart_label_comes_from_profile(client, db, make_user, as_user):
    admin = as_user(make_user("Admin"))
    r = client.patch(
        f"{API}/users/me", json={"fname": admin.fname, "cart_label": "Pantry"}
    )
    assert r.status_code == 200 and r.json()["cart_label"] == "Pantry"
    cart_id = new_cart(client, as_user, admin)
    assert client.get(f"{API}/carts/{cart_id}").json()["title"] == "Pantry"


# --- the ownership rule (FR-OWN-12) --------------------------------------------------


def test_admins_act_only_on_their_own_cart(client, db, make_user, as_user):
    _pooja, ravi, vp, _vr, pp, _pr, cp, _cr = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    line = add(client, cp, pp.id).json()["id"]
    req = _request(client, cp).json()["id"]
    as_user(ravi)  # an Admin, but not this cart's owner
    view = client.get(f"{API}/carts/{cp}").json()
    assert view["vendors"][0]["items"][0]["can_edit"] is False
    base = f"{API}/carts/{cp}"
    for r in (
        client.patch(f"{base}/items/{line}", json={"quantity": 3}),
        client.delete(f"{base}/items/{line}"),
        client.post(f"{base}/requests/{req}/resolve", json={"product_id": pp.id}),
        client.post(f"{base}/requests/{req}/reject", json={"reason": "no"}),
        client.post(f"{base}/requests/{req}/route", json={"vendor_id": None}),
        client.post(f"{base}/checkout"),
    ):
        assert r.status_code == 403
    # A Superadmin (cart:manage_all) may act on anyone's cart.
    as_user(make_user("Superadmin"))
    assert client.patch(f"{base}/items/{line}", json={"quantity": 3}).status_code == 200
    r = client.post(f"{base}/requests/{req}/reject", json={"reason": "no"})
    assert r.status_code == 204
    assert client.post(f"{base}/checkout").status_code == 200
    as_user(ravi)
    body = {"vendor_id": vp.id}
    assert client.post(f"{base}/vendor-notes", json=body).status_code == 403


def test_resolve_needs_a_product_of_the_carts_owner(client, db, make_user, as_user):
    pooja, _ravi, _vp, _vr, pp, pr, cp, _cr = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    req = _request(client, cp).json()["id"]
    as_user(pooja)
    url = f"{API}/carts/{cp}/requests/{req}/resolve"
    r = client.post(url, json={"product_id": pr.id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "wrong_owner"
    assert client.post(url, json={"product_id": pp.id}).status_code == 200


# --- races (design 5.10) -------------------------------------------------------------


def test_add_racing_an_owner_change_fails_one_side(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = vendor(db, owner_id=admin.id)
    p1, p2 = product(db, v=v), product(db, v=v)

    # Release reads an empty cart, then an add commits, then the release commits.
    other = Session()
    own.set_owner(
        other, other.get(Vendor, v.id), None, other.get(User, admin.id), None,
        "vendor.released", "test",
    )  # fmt: skip
    as_user(make_user())
    assert post_item(client, p1.id).status_code == 201
    with pytest.raises(Conflict):
        other.commit()
    assert Session().get(Vendor, v.id).owner_id == admin.id

    # An add reads the vendor, then the owner changes, then the add commits.
    stale = Session()
    sv = stale.get(Vendor, v.id)
    stale.add(CartItem(cart_id=cart_id, user_id=admin.id, product_id=p2.id, quantity=1))
    stale.check(sv)
    as_user(make_user("Superadmin"))
    lines = Session().all(CartItem, cart_id)
    for line in lines:  # empty the cart so the reassignment is allowed
        line._db.delete(line)
        line._db.commit()
    r = client.patch(f"{API}/vendors/{v.id}", json={"owner_id": None})
    assert r.status_code == 200, r.text
    with pytest.raises(Conflict):
        stale.commit()
    assert Session().all(CartItem, cart_id) == []


def test_demotion_racing_cart_creation_fails_one_side(client, db, make_user, as_user):
    admin = make_user("Admin")
    vendor(db, owner_id=admin.id)
    other = Session()
    other.get(User, admin.id).role_id = role_id("General User")
    as_user(admin)
    assert client.post(f"{API}/carts", json={}).status_code == 201
    with pytest.raises(Conflict):
        other.commit()


# --- triage list (FR-REQ-9, FR-REQ-10) -----------------------------------------------


def test_not_sure_goes_to_triage_visible_to_resolvers_and_requester(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    member = as_user(make_user())
    r = not_sure(client, req_brand="Ecover")
    assert r.status_code == 201 and r.json()["cart"] is None
    tid = r.json()["request"]["id"]
    assert [t["id"] for t in client.get(f"{API}/requests/triage").json()] == [tid]
    (n,) = notes(db, admin.id, "request.submitted")
    assert n.data["cart"] == "the triage list" and n.entity_type == "triage"
    as_user(make_user())
    assert client.get(f"{API}/requests/triage").json() == []
    assert (
        client.patch(f"{API}/requests/triage/{tid}", json={"quantity": 2}).status_code
        == 403
    )
    as_user(member)
    r = client.patch(f"{API}/requests/triage/{tid}", json={"quantity": 9})
    assert r.status_code == 200 and r.json()["quantity"] == 9
    as_user(admin)
    assert client.get(f"{API}/requests/triage").json()[0]["quantity"] == 9


def test_take_from_triage_keeps_the_id_and_first_action_wins(
    client, db, make_user, as_user
):
    pooja, ravi, vp, _vr, _pp, _pr, cp, _cr = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    tid = not_sure(client).json()["request"]["id"]
    as_user(ravi)
    r = client.post(f"{API}/requests/triage/{tid}/route", json={"vendor_id": vp.id})
    assert r.status_code == 200 and r.json()["cart"]["id"] == cp
    item = Session().get(CartItem, tid, cp)
    assert item.status == ItemStatus.pending and item.req_vendor_id == vp.id
    moved = notes(db, pooja.id, "request.submitted")
    assert moved and moved[-1].data["moved_by"].startswith("Ravi")
    as_user(pooja)
    r = client.post(f"{API}/requests/triage/{tid}/reject", json={"reason": "late"})
    assert r.status_code == 409
    e = r.json()["error"]
    assert e["code"] == "already_handled" and e["action"] == "taken"
    assert e["handled_by"]["id"] == ravi.id


def test_concurrent_triage_actions_report_who_won(
    client, db, make_user, as_user, monkeypatch
):
    from src.carts import service

    pooja, ravi, vp, *_ = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    tid = not_sure(client).json()["request"]["id"]
    real = service.to_cart

    def reject_first(*a, **kw):  # Ravi rejects between our read and our commit
        other = Session()
        t = other.get(TriageRequest, tid)
        t.status, t.handled_by = TriageStatus.rejected, ravi.id
        other.commit()
        return real(*a, **kw)

    monkeypatch.setattr(service, "to_cart", reject_first)
    as_user(pooja)
    r = client.post(f"{API}/requests/triage/{tid}/route", json={"vendor_id": vp.id})
    assert r.status_code == 409 and r.json()["error"]["action"] == "rejected"


def test_withdraw_and_reject_triage(client, db, make_user, as_user):
    admin = make_user("Admin")
    member = as_user(make_user())
    first = not_sure(client).json()["request"]["id"]
    second = not_sure(client).json()["request"]["id"]
    assert client.delete(f"{API}/requests/triage/{first}").status_code == 204
    assert Session().get(TriageRequest, first).status == TriageStatus.withdrawn
    as_user(admin)
    r = client.post(f"{API}/requests/triage/{second}/reject", json={"reason": "no"})
    assert r.status_code == 204
    (n,) = notes(db, member.id, "request.rejected")
    assert n.data["cart"] == "the triage list"
    assert client.get(f"{API}/requests/triage").json() == []


def test_move_between_carts_and_back_to_triage(client, db, make_user, as_user):
    pooja, ravi, _vp, vr, _pp, _pr, cp, cr = two_owners(client, db, make_user, as_user)
    as_user(make_user())
    req = _request(client, cp).json()["id"]
    as_user(pooja)
    r = client.post(f"{API}/carts/{cp}/requests/{req}/route", json={"vendor_id": vr.id})
    assert r.status_code == 200 and r.json()["cart"]["id"] == cr
    assert Session().get(CartItem, req, cp) is None
    assert Session().get(CartItem, req, cr).req_vendor_id == vr.id
    assert notes(db, ravi.id, "request.submitted")[-1].data["moved_by"]
    as_user(ravi)
    r = client.post(f"{API}/carts/{cr}/requests/{req}/route", json={"vendor_id": None})
    assert r.status_code == 200 and r.json()["cart"] is None
    assert Session().get(TriageRequest, req).status == TriageStatus.open
    # Taken again, its old triage row is reused when it comes back.
    r = client.post(f"{API}/requests/triage/{req}/route", json={"vendor_id": vr.id})
    assert r.status_code == 200
    r = client.post(f"{API}/carts/{cr}/requests/{req}/route", json={"vendor_id": None})
    assert r.status_code == 200
    assert [t.id for t in Session().all(TriageRequest)].count(req) == 1


def test_routed_request_notifies_only_the_cart_owner(client, db, make_user, as_user):
    pooja, ravi, _vp, *_ = two_owners(client, db, make_user, as_user)
    other_admin = make_user("Admin")
    as_user(make_user())
    cp = Session().all(Cart)
    assert (
        _request(client, next(c.id for c in cp if c.owner_id == pooja.id)).status_code
        == 201
    )
    assert notes(db, pooja.id, "request.submitted")
    assert not notes(db, ravi.id, "request.submitted")
    assert not notes(db, other_admin.id, "request.submitted")


# --- history and analytics by owner --------------------------------------------------


def test_history_and_analytics_filter_by_owner(client, db, make_user, as_user):
    pooja, ravi, _vp, vr, pp, pr, cp, cr = two_owners(client, db, make_user, as_user)
    add(client, cr, pr.id, 2)
    as_user(pooja)
    add(client, cp, pp.id, 1)
    assert client.post(f"{API}/carts/{cp}/checkout").status_code == 200
    as_user(ravi)
    assert client.post(f"{API}/carts/{cr}/checkout").status_code == 200
    rows = client.get(f"{API}/carts", params={"owner_id": pooja.id}).json()["items"]
    assert [c["id"] for c in rows] == [cp] and rows[0]["owner"]["id"] == pooja.id
    by_owner = client.get(f"{API}/analytics/owners").json()["items"]
    assert {r["owner"]["id"] for r in by_owner} >= {pooja.id, ravi.id}
    vendors = client.get(
        f"{API}/analytics/vendors", params={"owner_id": ravi.id}
    ).json()["items"]
    assert [r["vendor_id"] for r in vendors] == [vr.id]
