"""Checkout, snapshots, summary/CSV, vendor notes, and checkout-vs-insert concurrency."""

from decimal import Decimal

import pytest
from test_carts import API, add, audits, new_cart, notes, product, vendor

from src.carts import service
from src.carts.models import CartItem
from src.db import GuardViolation, Session


def _checkout(client, cart_id):
    return client.post(f"{API}/carts/{cart_id}/checkout")


def test_checkout_needs_permission(client, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    as_user(make_user())
    assert _checkout(client, cart_id).status_code == 403


def test_empty_cart_cannot_be_checked_out(client, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    r = _checkout(client, cart_id)
    assert r.status_code == 409 and r.json()["error"]["code"] == "cart_empty"


def test_pending_requests_block_checkout(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    add(client, cart_id, product(db).id)
    client.post(
        f"{API}/carts/{cart_id}/requests", json={"req_name": "x", "quantity": 1}
    )
    r = _checkout(client, cart_id)
    assert r.status_code == 409 and r.json()["error"]["code"] == "requests_pending"


def test_cancelled_cart_cannot_be_checked_out(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Superadmin"))
    add(client, cart_id, product(db).id)
    client.post(f"{API}/carts/{cart_id}/cancel")
    r = _checkout(client, cart_id)
    assert r.status_code == 409 and r.json()["error"]["code"] == "cart_closed"


def test_checkout_summary_aggregates_across_users(client, db, make_user, as_user):
    admin, general = make_user("Admin"), make_user()
    cart_id = new_cart(client, as_user, admin)
    acme, beta = vendor(db, name="Acme Sum"), vendor(db, name="Beta Sum")
    paper = product(db, price="6.15", name="A4 paper", v=acme)
    pens = product(db, price="1.00", name="Pens", v=acme)
    tape = product(db, price="2.50", name="Tape", v=beta)
    add(client, cart_id, paper.id, 10)
    add(client, cart_id, tape.id, 2)
    as_user(general)
    add(client, cart_id, paper.id, 20)
    add(client, cart_id, pens.id, 3)
    as_user(admin)
    r = _checkout(client, cart_id)
    assert r.status_code == 200
    summ = r.json()
    assert summ["status"] == "ordered" and summ["ordered_at"]
    assert summ["grand_total"] == "192.50"
    a, b = summ["vendors"]
    assert (
        a["vendor"] == {"id": acme.id, "name": "Acme Sum"} and a["subtotal"] == "187.50"
    )
    assert a["lines"] == [
        {"product_id": paper.id, "product_name": "A4 paper", "quantity": 30,
         "unit_price": "6.15", "subtotal": "184.50"},
        {"product_id": pens.id, "product_name": "Pens", "quantity": 3,
         "unit_price": "1.00", "subtotal": "3.00"},
    ]  # fmt: skip
    assert b["subtotal"] == "5.00"
    assert audits(db, "cart.checkout", cart_id)[0].actor_id == admin.id
    (note,) = notes(db, general.id, "cart.checked_out")
    assert note.data["total"] == "192.50"  # WhatsApp template parameters
    assert note.data["by"] == f"{admin.fname} {admin.lname}"
    view = client.get(f"{API}/carts/{cart_id}").json()
    assert view["ordered_by"]["id"] == admin.id
    assert all(not i["can_edit"] for g in view["vendors"] for i in g["items"])


def test_snapshot_survives_catalog_edits_and_recheckout_is_idempotent(
    client, db, make_user, as_user
):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    v = vendor(db, name="Snap Vendor")
    p = product(db, price="4.00", name="Snap Item", v=v)
    add(client, cart_id, p.id, 2)
    first = _checkout(client, cart_id).json()
    p.price, p.name, v.name = Decimal("99.00"), "Renamed", "Renamed Vendor"
    db.commit()
    again = _checkout(client, cart_id)
    assert again.status_code == 200 and again.json() == first
    assert len(audits(db, "cart.checkout", cart_id)) == 1
    view = client.get(f"{API}/carts/{cart_id}").json()
    (group,) = view["vendors"]
    assert group["vendor"]["name"] == "Snap Vendor"
    assert group["items"][0]["product"] == {
        "id": p.id,
        "name": "Snap Item",
        "price": "4.00",
    }
    assert view["totals"]["estimated_cost"] == "8.00"
    assert client.get(f"{API}/carts/{cart_id}/summary").json()["grand_total"] == "8.00"


def test_writes_after_checkout_are_rejected(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Superadmin"))
    p = product(db)
    item_id = add(client, cart_id, p.id).json()["id"]
    _checkout(client, cart_id)
    item_url = f"{API}/carts/{cart_id}/items/{item_id}"
    for r in (
        add(client, cart_id, p.id),
        client.patch(item_url, json={"quantity": 5}),
        client.delete(item_url),
        client.post(
            f"{API}/carts/{cart_id}/requests", json={"req_name": "x", "quantity": 1}
        ),
        client.post(f"{API}/carts/{cart_id}/cancel"),
    ):
        assert r.status_code == 409 and r.json()["error"]["code"] == "cart_closed"
    assert client.get(f"{API}/carts/current").status_code == 404


def test_summary_csv_and_vendor_filter(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    a, b = vendor(db, name="Csv A"), vendor(db, name="Csv B")
    add(client, cart_id, product(db, price="1.50", name="=cmd()", v=a).id, 2)
    add(client, cart_id, product(db, price="3.00", name="Bolt", v=b).id, 1)
    _checkout(client, cart_id)
    r = client.get(f"{API}/carts/{cart_id}/summary.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert (
        r.headers["content-disposition"] == f'attachment; filename="cart-{cart_id}.csv"'
    )
    assert r.text.splitlines() == [
        "vendor,product,quantity,unit_price,subtotal",
        "Csv A,'=cmd(),2,1.50,3.00",
        "Csv B,Bolt,1,3.00,3.00",
    ]
    only_b = client.get(
        f"{API}/carts/{cart_id}/summary.csv", params={"vendor_id": b.id}
    )
    assert only_b.text.splitlines()[1:] == ["Csv B,Bolt,1,3.00,3.00"]
    as_user(make_user())
    assert client.get(f"{API}/carts/{cart_id}/summary.csv").status_code == 403
    assert client.get(f"{API}/carts/{cart_id}/summary").status_code == 403


def test_open_cart_summary_uses_live_prices(client, db, make_user, as_user):
    cart_id = new_cart(client, as_user, make_user("Admin"))
    p = product(db, price="2.00")
    add(client, cart_id, p.id, 3)
    p.price = Decimal("3.00")
    db.commit()
    summ = client.get(f"{API}/carts/{cart_id}/summary").json()
    assert summ["status"] == "open" and summ["grand_total"] == "9.00"


def test_vendor_notes_only_on_ordered_carts(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p = product(db)
    add(client, cart_id, p.id)
    body = {"vendor_id": p.vendor_id, "vendor_order_ref": "PO-123", "note": "ok"}
    url = f"{API}/carts/{cart_id}/vendor-notes"
    assert client.post(url, json=body).status_code == 409
    _checkout(client, cart_id)
    r = client.post(url, json=body)
    assert r.status_code == 201
    assert r.json()["vendor_order_ref"] == "PO-123"
    assert r.json()["created_by"]["id"] == admin.id
    as_user(make_user())
    assert client.post(url, json=body).status_code == 403
    assert [n["id"] for n in client.get(url).json()] == [r.json()["id"]]


# --- concurrency (design 6.5 / 12): another session writes a line mid-checkout ------


def _cart_with_line(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = new_cart(client, as_user, admin)
    p1, p2 = (
        product(db, price="1.00", name="First"),
        product(db, price="2.00", name="Second"),
    )
    add(client, cart_id, p1.id, 1)
    return admin, cart_id, p2


def test_insert_committed_before_checkout_commits_is_in_the_snapshot(
    client, db, make_user, as_user, monkeypatch
):
    admin, cart_id, p2 = _cart_with_line(client, db, make_user, as_user)
    real_log, calls = service.log, []

    def log_then_insert(*args, **kwargs):  # runs after the lines were read
        if not calls:
            calls.append(1)
            other = Session()
            other.add(
                CartItem(
                    cart_id=cart_id, user_id=admin.id, product_id=p2.id, quantity=5
                )
            )
            other.commit()
        return real_log(*args, **kwargs)

    monkeypatch.setattr(service, "log", log_then_insert)
    r = _checkout(client, cart_id)
    assert r.status_code == 200
    lines = {
        line["product_id"]: line for v in r.json()["vendors"] for line in v["lines"]
    }
    assert lines[p2.id]["quantity"] == 5 and lines[p2.id]["unit_price"] == "2.00"
    assert None not in [i.snap_unit_price for i in Session().all(CartItem, cart_id)]


def test_insert_after_checkout_is_rejected_not_lost(client, db, make_user, as_user):
    admin, cart_id, p2 = _cart_with_line(client, db, make_user, as_user)
    assert _checkout(client, cart_id).status_code == 200
    other = Session()
    other.add(CartItem(cart_id=cart_id, user_id=admin.id, product_id=p2.id, quantity=5))
    with pytest.raises(GuardViolation):
        other.commit()
    assert p2.id not in {i.product_id for i in Session().all(CartItem, cart_id)}
    assert add(client, cart_id, p2.id).json()["error"]["code"] == "cart_closed"
