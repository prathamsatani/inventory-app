"""Open cart: create, view, ETag, items, ownership, cancel.

The helpers at the top are reused by the other cart/catalog test modules.
Tables are never assumed empty (test_checkout's concurrency test commits data).
"""

from decimal import Decimal
from itertools import count

from sqlalchemy import select

from src.audit.models import AuditLog
from src.notifications.models import Notification
from src.products.models import Product, Vendor

API = "/api/v1"
_n = count(1)


def vendor(db, name=None, **kw) -> Vendor:
    v = Vendor(name=name or f"Vendor {next(_n)}", **kw)
    db.add(v)
    db.flush()
    return v


def product(db, price="6.15", name=None, v=None, **kw) -> Product:
    p = Product(
        vendor_id=(v or vendor(db)).id,
        name=name or f"Product {next(_n)}",
        price=Decimal(price),
        **kw,
    )
    db.add(p)
    db.flush()
    return p


def new_cart(client, as_user, admin, **body) -> int:
    as_user(admin)
    r = client.post(f"{API}/carts", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add(client, cart_id, product_id, quantity=1):
    return client.post(
        f"{API}/carts/{cart_id}/items",
        json={"product_id": product_id, "quantity": quantity},
    )


def notes(db, user_id, type_):
    return db.scalars(
        select(Notification).where(
            Notification.user_id == user_id, Notification.type == type_
        )
    ).all()


def audits(db, action, entity_id=None):
    q = select(AuditLog).where(AuditLog.action == action)
    if entity_id is not None:
        q = q.where(AuditLog.entity_id == entity_id)
    return db.scalars(q).all()


# --- create / current ----------------------------------------------------------------


def test_general_user_cannot_create_cart(client, make_user, as_user):
    as_user(make_user())
    assert client.post(f"{API}/carts", json={}).status_code == 403


def test_admin_creates_cart_and_everyone_is_notified(client, db, make_user, as_user):
    general = make_user()
    cart_id = new_cart(
        client, as_user, make_user("Admin"), title="Oct", target_date="2026-10-20"
    )
    body = client.get(f"{API}/carts/{cart_id}").json()
    assert body["status"] == "open" and body["title"] == "Oct"
    assert body["target_date"] == "2026-10-20"
    assert body["totals"] == {"items": 0, "estimated_cost": "0.00"}
    (note,) = notes(db, general.id, "cart.created")
    assert note.data["cart"] and note.data["by"]


def test_second_open_cart_is_rejected(client, make_user, as_user):
    admin = make_user("Admin")
    new_cart(client, as_user, admin)
    r = client.post(f"{API}/carts", json={})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "open_cart_exists"


def test_current_cart_404_when_none_open(client, make_user, as_user):
    as_user(make_user())
    r = client.get(f"{API}/carts/current")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "no_open_cart"


def test_current_cart_etag_304_and_changes(client, db, make_user, as_user):
    admin, general = make_user("Admin"), make_user()
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    as_user(general)
    first = client.get(f"{API}/carts/current")
    etag = first.headers["ETag"]
    again = client.get(f"{API}/carts/current", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.headers["ETag"] == etag

    add(client, cart_id, p.id)
    changed = client.get(f"{API}/carts/current", headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["ETag"] != etag

    p.price = Decimal("9.99")  # live price change is visible, so the tag moves
    db.flush()
    repriced = client.get(
        f"{API}/carts/current", headers={"If-None-Match": changed.headers["ETag"]}
    )
    assert repriced.status_code == 200

    as_user(admin)  # same cart, different viewer
    assert (
        client.get(f"{API}/carts/current").headers["ETag"] != repriced.headers["ETag"]
    )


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
    view = client.get(f"{API}/carts/current").json()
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
    view = client.get(f"{API}/carts/current").json()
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
    view = client.get(f"{API}/carts/current").json()
    assert view["vendors"][0]["items"][0]["can_edit"] is False


def test_admin_edit_notifies_owner_and_audits(client, db, make_user, as_user):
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
    (note,) = notes(db, owner.id, "item.changed_by_admin")
    assert note.data["product"] == p.name and "2" in note.data["change"]

    assert client.delete(url).status_code == 204
    assert audits(db, "item.removed_by_admin", item_id)
    assert len(notes(db, owner.id, "item.removed_by_admin")) == 1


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
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db)
    assert client.post(f"{API}/carts/{cart_id}/cancel").status_code == 403
    boss = as_user(make_user("Superadmin"))
    r = client.post(f"{API}/carts/{cart_id}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert audits(db, "cart.cancelled", cart_id)[0].actor_id == boss.id
    assert add(client, cart_id, p.id).json()["error"]["code"] == "cart_closed"
    again = client.post(f"{API}/carts/{cart_id}/cancel")
    assert again.status_code == 409
    # A new cart can be opened once the old one is cancelled.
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
