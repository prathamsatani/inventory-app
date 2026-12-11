"""Item requests: submit, edit/withdraw, resolve (incl. merge and inline catalog), reject."""

from test_carts import API, add, audits, new_cart, notes, product, vendor

from src.carts.models import Cart, CartItem
from src.db import Session
from src.products.models import Product, Vendor

REQ = {"req_name": "Label tape 12mm", "quantity": 4}


class Requested:
    """POST /requests response; .json() is the request on success (the old shape)."""

    def __init__(self, r):
        self.r, self.status_code = r, r.status_code

    def json(self):
        body = self.r.json()
        return body["request"] if self.status_code == 201 else body


def owned_vendor(owner_id: int) -> Vendor:
    db = Session()
    return next((v for v in db.all(Vendor) if v.owner_id == owner_id), None) or vendor(
        db, owner_id=owner_id
    )


def _request(client, cart_id, **extra):
    """A request routed to `cart_id` by one of its owner's vendors."""
    owner = Session().get(Cart, cart_id).owner_id
    body = REQ | {"vendor_id": owned_vendor(owner).id, "expect_cart_id": cart_id}
    return Requested(client.post(f"{API}/requests", json=body | extra))


def test_submit_request_scores_details_and_notifies_resolvers(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    as_user(make_user())
    r = _request(client, cart_id, req_brand="Brother", req_estimated_price="3.5")
    assert r.status_code == 201
    req = r.json()
    assert req["detail_score"] == 2 and req["can_edit"] is True
    assert req["req_estimated_price"] == "3.50" and req["req_description"] is None
    assert _request(client, cart_id).json()["detail_score"] == 0
    first = notes(db, admin.id, "request.submitted")
    assert len(first) == 2
    assert {n.data["item_id"] for n in first} >= {req["id"]}
    assert all(n.data["request"] and n.data["quantity"] for n in first)


def test_pending_requests_are_listed_but_excluded_from_totals(
    client, db, make_user, as_user
):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db, price="2.00")
    as_user(make_user())
    add(client, cart_id, p.id, 3)
    _request(client, cart_id, req_estimated_price="100")
    (view,) = client.get(f"{API}/carts/open").json()
    assert len(view["pending_requests"]) == 1
    assert view["totals"] == {"items": 3, "estimated_cost": "6.00"}
    as_user(make_user("Admin"))  # admins resolve but don't edit others' requests
    (view,) = client.get(f"{API}/carts/open").json()
    assert view["pending_requests"][0]["can_edit"] is False


def test_request_validation(client, make_user, as_user):
    new_cart(client, as_user, make_user("Admin"))
    url = f"{API}/requests"
    assert client.post(url, json={"quantity": 1}).status_code == 422
    assert client.post(url, json=REQ).status_code == 422  # vendor_id is required
    assert client.post(url, json={"req_name": " ", "quantity": 1}).status_code == 422
    assert client.post(url, json={"req_name": "x", "quantity": 0}).status_code == 422


def test_owner_edits_and_withdraws_but_others_cannot(client, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    url = f"{API}/carts/{cart_id}/requests/{req_id}"
    r = client.patch(url, json={"quantity": 6, "req_url": "https://x.example"})
    assert r.status_code == 200
    assert r.json()["quantity"] == 6 and r.json()["detail_score"] == 1
    assert client.patch(url, json={"req_name": None}).status_code == 422
    as_user(make_user("Admin"))
    assert client.patch(url, json={"quantity": 1}).status_code == 403
    assert client.delete(url).status_code == 403


def test_withdraw_removes_request(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    assert client.delete(f"{API}/carts/{cart_id}/requests/{req_id}").status_code == 204
    assert Session().get(CartItem, req_id, cart_id) is None


def test_general_user_cannot_resolve_or_reject(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    base = f"{API}/carts/{cart_id}/requests/{req_id}"
    assert client.post(f"{base}/resolve", json={"product_id": p.id}).status_code == 403
    assert client.post(f"{base}/reject", json={"reason": "no"}).status_code == 403


def test_resolve_to_existing_product_keeps_request_details(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db, price="1.25", v=owned_vendor(admin.id))
    requester = as_user(make_user())
    req_id = _request(client, cart_id, req_brand="Brother").json()["id"]
    as_user(admin)
    base = f"{API}/carts/{cart_id}/requests/{req_id}"
    r = client.post(f"{base}/resolve", json={"product_id": p.id})
    assert r.status_code == 200
    item = r.json()
    assert item["id"] == req_id and item["product"]["id"] == p.id
    assert item["subtotal"] == "5.00" and item["owner"]["id"] == requester.id
    assert item["request"]["req_name"] == "Label tape 12mm"
    assert item["request"]["req_brand"] == "Brother"
    assert len(notes(db, requester.id, "request.resolved")) == 1
    assert (
        audits(db, "request.resolved", req_id)[0].before["req_name"] == REQ["req_name"]
    )
    # Resolved: it's a normal line now, the request endpoints say not_pending.
    as_user(requester)
    r = client.patch(base, json={"quantity": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_pending"
    (view,) = client.get(f"{API}/carts/open").json()
    assert view["pending_requests"] == [] and view["totals"]["items"] == 4


def test_resolve_merges_into_requesters_existing_line(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    as_user(make_user())
    line_id = add(client, cart_id, p.id, 2).json()["id"]
    req_id = _request(client, cart_id).json()["id"]
    as_user(admin)
    r = client.post(
        f"{API}/carts/{cart_id}/requests/{req_id}/resolve", json={"product_id": p.id}
    )
    assert r.status_code == 200
    assert r.json()["id"] == line_id and r.json()["quantity"] == 6
    assert Session().get(CartItem, req_id, cart_id) is None


def test_resolve_with_new_product_and_new_vendor(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    as_user(admin)
    body = {
        "new_product": {
            "name": "Tape 12mm",
            "price": "3.10",
            "new_vendor": {"name": "Inline Labels Co"},
        }
    }
    r = client.post(f"{API}/carts/{cart_id}/requests/{req_id}/resolve", json=body)
    assert r.status_code == 200
    prod = next(p for p in Session().all(Product) if p.name == "Tape 12mm")
    v = db.get(Vendor, prod.vendor_id)
    assert v.name == "Inline Labels Co" and r.json()["product"]["id"] == prod.id
    assert audits(db, "catalog.vendor_created", v.id)
    assert audits(db, "catalog.product_created", prod.id)


def test_resolve_with_new_product_for_existing_vendor(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = vendor(db, owner_id=admin.id)
    req_id = _request(client, cart_id).json()["id"]
    body = {"new_product": {"name": "Tape 9mm", "price": "2", "vendor_id": v.id}}
    url = f"{API}/carts/{cart_id}/requests/{req_id}/resolve"
    assert client.post(url, json=body).status_code == 200


def test_resolve_body_must_pick_exactly_one_option(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    req_id = _request(client, cart_id).json()["id"]
    url = f"{API}/carts/{cart_id}/requests/{req_id}/resolve"
    assert client.post(url, json={}).status_code == 422
    both = {
        "product_id": p.id,
        "new_product": {"name": "n", "price": "1", "vendor_id": p.vendor_id},
    }
    assert client.post(url, json=both).status_code == 422
    no_vendor = {"new_product": {"name": "n", "price": "1"}}
    assert client.post(url, json=no_vendor).status_code == 422
    inactive = product(db, is_active=False)
    r = client.post(url, json={"product_id": inactive.id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "product_inactive"


def test_reject_deletes_audits_and_notifies(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    requester = as_user(make_user())
    req_id = _request(client, cart_id, req_notes="urgent").json()["id"]
    as_user(admin)
    url = f"{API}/carts/{cart_id}/requests/{req_id}/reject"
    assert client.post(url, json={"reason": "Not stocked"}).status_code == 204
    assert Session().get(CartItem, req_id, cart_id) is None
    (row,) = audits(db, "request.rejected", req_id)
    assert row.before["req_notes"] == "urgent" and row.after == {
        "reason": "Not stocked"
    }
    (n,) = notes(db, requester.id, "request.rejected")
    assert "Not stocked" in n.message
    assert client.post(url, json={"reason": "again"}).status_code == 404


def test_request_url_must_be_http_and_text_is_bounded(client, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    as_user(make_user())
    r = _request(client, cart_id, req_url="javascript:alert(1)")
    assert r.status_code == 422 and "req_url" in r.json()["error"]["fields"]
    assert _request(client, cart_id, req_url="HTTP://ok.example").status_code == 201
    assert _request(client, cart_id, req_notes="x" * 2001).status_code == 422
    assert _request(client, cart_id, req_description="x" * 2001).status_code == 422
    req_id = _request(client, cart_id).json()["id"]
    url = f"{API}/carts/{cart_id}/requests/{req_id}"
    assert client.patch(url, json={"req_url": "data:text/html,x"}).status_code == 422


def test_resolve_rejects_product_of_inactive_vendor(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db, v=vendor(db, is_active=False))
    as_user(make_user())
    req_id = _request(client, cart_id).json()["id"]
    as_user(admin)
    r = client.post(
        f"{API}/carts/{cart_id}/requests/{req_id}/resolve", json={"product_id": p.id}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "product_inactive"


def test_resolve_merges_when_requester_adds_same_product_concurrently(
    client, db, make_user, as_user, monkeypatch
):
    from src.carts import service

    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    as_user(make_user())
    line_id = add(client, cart_id, p.id, 2).json()["id"]
    req_id = _request(client, cart_id).json()["id"]
    # The first lookup misses the line, as if it were inserted just after it ran.
    real, calls = service.requester_line, []
    monkeypatch.setattr(
        service,
        "requester_line",
        lambda *a: calls.append(1) or (real(*a) if len(calls) > 1 else None),
    )
    as_user(admin)
    r = client.post(
        f"{API}/carts/{cart_id}/requests/{req_id}/resolve", json={"product_id": p.id}
    )
    assert r.status_code == 200
    assert r.json()["id"] == line_id and r.json()["quantity"] == 6
    assert Session().get(CartItem, req_id, cart_id) is None
