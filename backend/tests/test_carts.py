"""Open carts: create, view, ETag, items, ownership, cancel.

The helpers at the top are reused by the other cart/catalog test modules.
Tables are never assumed empty (test_checkout's concurrency test commits data).
"""

from decimal import Decimal
from itertools import count

from src.carts.models import Cart
from src.db import Session
from src.notifications.models import Notification
from src.products.models import Product, Vendor
from tests.helpers import audit_rows

API = "/api/v1"
_n = count(1)


def vendor(db, name=None, **kw) -> Vendor:
    v = Vendor(name=name or f"Vendor {next(_n)}", **kw)
    db.add(v)
    db.commit()
    return v


def product(db, price="6.15", name=None, v=None, **kw) -> Product:
    p = Product(
        vendor_id=(v or vendor(db)).id,
        name=name or f"Product {next(_n)}",
        price=Decimal(price),
        **kw,
    )
    db.add(p)
    db.commit()
    return p


def new_cart(client, as_user, admin, **body) -> int:
    """Open `admin`'s cart, giving them a vendor first if they own none."""
    db = Session()
    if not any(v.owner_id == admin.id for v in db.all(Vendor)):
        vendor(db, owner_id=admin.id)
    as_user(admin)
    r = client.post(f"{API}/carts", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


class Added:
    """POST /items response; .json() is the line on success (the old shape)."""

    def __init__(self, r):
        self.r, self.status_code = r, r.status_code

    def json(self):
        body = self.r.json()
        return body["item"] if self.status_code == 201 else body


def add(client, cart_id, product_id, quantity=1):
    """Add via the routed POST /items, expecting `cart_id`: an unowned vendor is
    first given to that cart's owner, so the product routes there."""
    db = Session()
    cart, p = db.get(Cart, cart_id), db.get(Product, product_id)
    if cart and p:
        v = db.get(Vendor, p.vendor_id)
        if v.owner_id is None:
            v.owner_id = cart.owner_id
            db.commit()
    return Added(
        client.post(
            f"{API}/items",
            json={
                "product_id": product_id,
                "quantity": quantity,
                "expect_cart_id": cart_id,
            },
        )
    )


def notes(db, user_id, type_):
    return [n for n in Session().all(Notification, user_id) if n.type == type_]


def audits(db, action, entity_id=None):
    rows = audit_rows(action=action)
    return [r for r in rows if entity_id is None or r.entity_id == entity_id]


# --- create / current ----------------------------------------------------------------


def test_general_user_cannot_create_cart(client, make_user, as_user):
    as_user(make_user())
    assert client.post(f"{API}/carts", json={}).status_code == 403


def test_admin_creates_cart_and_nobody_is_notified(client, db, make_user, as_user):
    general, admin = make_user(), make_user("Admin")
    cart_id = new_cart(client, as_user, admin, title="Oct", target_date="2026-10-20")
    body = client.get(f"{API}/carts/{cart_id}").json()
    assert body["status"] == "open" and body["title"] == "Oct"
    assert body["owner"]["id"] == admin.id
    assert body["target_date"] == "2026-10-20"
    assert body["totals"] == {"items": 0, "estimated_cost": "0.00"}
    assert not notes(db, general.id, "cart.created")  # FR-NOT-1 suspended


def test_second_open_cart_is_rejected(client, make_user, as_user):
    admin = make_user("Admin")
    new_cart(client, as_user, admin)
    r = client.post(f"{API}/carts", json={})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "open_cart_exists"


def test_open_carts_empty_when_none_open(client, make_user, as_user):
    as_user(make_user())
    r = client.get(f"{API}/carts/open")
    assert r.status_code == 200 and r.json() == []


def test_open_carts_etag_304_and_changes(client, db, make_user, as_user):
    admin, general = make_user("Admin"), make_user()
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    as_user(general)
    first = client.get(f"{API}/carts/open")
    etag = first.headers["ETag"]
    again = client.get(f"{API}/carts/open", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.headers["ETag"] == etag

    add(client, cart_id, p.id)
    changed = client.get(f"{API}/carts/open", headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["ETag"] != etag

    p.price = Decimal("9.99")  # live price change is visible, so the tag moves
    db.commit()
    repriced = client.get(
        f"{API}/carts/open", headers={"If-None-Match": changed.headers["ETag"]}
    )
    assert repriced.status_code == 200

    as_user(admin)  # same cart, different viewer
    assert client.get(f"{API}/carts/open").headers["ETag"] != repriced.headers["ETag"]


# --- items ---------------------------------------------------------------------------


def test_add_item_shape_and_vendor_grouping(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    v = vendor(db, name="Acme Test")
    p = product(db, price="6.15", name="A4 paper", v=v)
    user = as_user(make_user(fname="Jane", lname="Doe"))
    r = add(client, cart_id, p.id, 30)
    assert r.status_code == 201
    item = r.json()
    assert item["product"] == {"id": p.id, "name": "A4 paper", "price": "6.15"}
    assert item["subtotal"] == "184.50" and item["can_edit"] is True
    assert item["owner"] == {"id": user.id, "name": "Jane Doe"}
    assert item["request"] is None
    (view,) = client.get(f"{API}/carts/open").json()
    assert view["vendors"][0]["vendor"] == {"id": v.id, "name": "Acme Test"}
    assert view["vendors"][0]["subtotal"] == "184.50"
    assert view["totals"] == {"items": 30, "estimated_cost": "184.50"}


def test_adding_same_product_merges_into_own_line(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    as_user(make_user())
    first = add(client, cart_id, p.id, 2).json()
    second = add(client, cart_id, p.id, 3).json()
    assert second["id"] == first["id"] and second["quantity"] == 5
    other = as_user(make_user())
    third = add(client, cart_id, p.id, 1).json()  # another user: own line
    assert third["id"] != first["id"] and third["owner"]["id"] == other.id
    (view,) = client.get(f"{API}/carts/open").json()
    assert len(view["vendors"][0]["items"]) == 2


def test_inactive_product_cannot_be_added(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db, is_active=False)
    as_user(make_user())
    r = add(client, cart_id, p.id)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "product_inactive"
    hidden_vendor = product(db, v=vendor(db, is_active=False))
    assert add(client, cart_id, hidden_vendor.id).status_code == 422


def test_quantity_must_be_positive(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    assert add(client, cart_id, p.id, 0).status_code == 422


def test_owner_edits_and_removes_own_item_without_audit(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    owner = as_user(make_user())
    item_id = add(client, cart_id, p.id, 2).json()["id"]
    r = client.patch(f"{API}/carts/{cart_id}/items/{item_id}", json={"quantity": 7})
    assert r.status_code == 200 and r.json()["quantity"] == 7
    assert client.delete(f"{API}/carts/{cart_id}/items/{item_id}").status_code == 204
    assert not notes(db, owner.id, "item.changed_by_admin")
    assert not audits(db, "item.changed_by_admin", item_id)


def test_general_user_cannot_touch_others_items(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    as_user(make_user())
    item_id = add(client, cart_id, p.id).json()["id"]
    as_user(make_user())
    url = f"{API}/carts/{cart_id}/items/{item_id}"
    assert client.patch(url, json={"quantity": 3}).status_code == 403
    assert client.delete(url).status_code == 403
    (view,) = client.get(f"{API}/carts/open").json()
    assert view["vendors"][0]["items"][0]["can_edit"] is False


def test_admin_edit_is_silent_but_audited(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    owner = as_user(make_user())
    item_id = add(client, cart_id, p.id, 2).json()["id"]
    as_user(admin)
    url = f"{API}/carts/{cart_id}/items/{item_id}"
    r = client.patch(url, json={"quantity": 5})
    assert r.status_code == 200 and r.json()["can_edit"] is True
    (row,) = audits(db, "item.changed_by_admin", item_id)
    assert row.actor_id == admin.id
    assert row.before == {"quantity": 2} and row.after == {"quantity": 5}
    assert not notes(db, owner.id, "item.changed_by_admin")

    assert client.delete(url).status_code == 204
    assert audits(db, "item.removed_by_admin", item_id)
    assert not notes(db, owner.id, "item.removed_by_admin")


def _new(client, v, name="Desk lamp", price="19.99", quantity=1, **kw):
    item = {"vendor_id": v.id, "name": name, "price": price, **kw}
    return client.post(f"{API}/items", json={"new_product": item, "quantity": quantity})


def test_member_adds_new_product_straight_to_owner_cart(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    v = next(v for v in db.all(Vendor) if v.owner_id == admin.id)
    member = as_user(make_user())
    r = _new(client, v, url="https://example.com/lamp")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["cart"]["id"] == cart_id and body["item"]["quantity"] == 1
    (p,) = [p for p in Session().all(Product) if p.vendor_id == v.id]
    assert p.name == "Desk lamp" and p.price == Decimal("19.99")
    assert audits(db, "catalog.product_created", p.id)[0].actor_id == member.id
    assert not notes(db, admin.id, "request.submitted")

    r = _new(client, v, name="desk LAMP", price="5", quantity=2)  # same product
    assert r.status_code == 201 and r.json()["item"]["quantity"] == 3
    assert len([p for p in Session().all(Product) if p.vendor_id == v.id]) == 1


def test_new_product_needs_price_and_one_product(client, db, make_user, as_user):
    v = vendor(db)
    as_user(make_user())
    r = client.post(
        f"{API}/items",
        json={"new_product": {"vendor_id": v.id, "name": "X"}, "quantity": 1},
    )
    assert r.status_code == 422
    assert client.post(f"{API}/items", json={"quantity": 1}).status_code == 422
    both = {
        "product_id": 1,
        "new_product": {"vendor_id": v.id, "name": "X", "price": "1"},
    }
    assert client.post(f"{API}/items", json={**both, "quantity": 1}).status_code == 422


def test_new_product_for_unowned_vendor_creates_nothing(client, db, make_user, as_user):
    v = vendor(db)
    as_user(make_user())
    assert _new(client, v).status_code == 422
    assert not [p for p in Session().all(Product) if p.vendor_id == v.id]


def test_item_in_other_cart_is_404(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    item_id = add(client, cart_id, p.id).json()["id"]
    r = client.patch(
        f"{API}/carts/{cart_id + 1000}/items/{item_id}", json={"quantity": 2}
    )
    assert r.status_code == 404


# --- cancel --------------------------------------------------------------------------


def test_only_superadmin_cancels_and_cart_is_then_closed(
    client, db, make_user, as_user
):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    assert client.post(f"{API}/carts/{cart_id}/cancel").status_code == 403
    boss = as_user(make_user("Superadmin"))
    r = client.post(f"{API}/carts/{cart_id}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert audits(db, "cart.cancelled", cart_id)[0].actor_id == boss.id
    assert add(client, cart_id, p.id).json()["error"]["code"] == "cart_not_open"
    again = client.post(f"{API}/carts/{cart_id}/cancel")
    assert again.status_code == 409
    # The owner can open a new cart once the old one is cancelled.
    as_user(admin)
    assert client.post(f"{API}/carts", json={}).status_code == 201


def test_cart_creation_is_audited(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    (row,) = audits(db, "cart.created", cart_id)
    assert row.actor_id == admin.id and row.entity_type == "cart"


def test_summary_csv_neutralises_formulas(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    add(client, cart_id, product(db, name="=SUM(A1)").id)
    r = client.get(f"{API}/carts/{cart_id}/summary.csv")
    assert ",'=SUM(A1)," in r.text


def _owned_vendor(client, db, as_user, make_user):
    admin = make_user("Admin")
    new_cart(client, as_user, admin)
    return next(v for v in Session().all(Vendor) if v.owner_id == admin.id)


def test_new_product_keeps_brand_and_description_in_its_name(
    client, db, make_user, as_user
):
    v = _owned_vendor(client, db, as_user, make_user)
    as_user(make_user())
    r = _new(client, v, name="olive oil", brand="Kirkland", description="1 L")
    assert r.status_code == 201, r.text
    names = [p.name for p in Session().all(Product) if p.vendor_id == v.id]
    assert names == ["Kirkland olive oil (1 L)"]


def test_new_product_matching_an_inactive_one_is_refused(
    client, db, make_user, as_user
):
    v = _owned_vendor(client, db, as_user, make_user)
    product(db, name="Desk lamp", v=v, is_active=False)
    as_user(make_user())
    r = _new(client, v, name="desk lamp")
    assert r.status_code == 422 and "Desk lamp" in r.text


def test_new_product_needs_request_create(client, db, make_user, as_user):
    v = _owned_vendor(client, db, as_user, make_user)
    member = make_user()
    as_user(make_user("Superadmin"))
    url = f"{API}/users/{member.id}/overrides/request:create"
    assert client.put(url, json={"allow": False}).status_code == 200
    as_user(member)
    assert _new(client, v).status_code == 403
    assert not [p for p in Session().all(Product) if p.vendor_id == v.id]
