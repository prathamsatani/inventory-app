"""Checkout, snapshots, summary/CSV, vendor notes, and checkout-vs-insert concurrency."""

import threading
import time
import uuid
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_carts import API, add, audits, new_cart, notes, product, vendor

from src.auth.models import Role, User
from src.carts import service
from src.carts.models import Cart, CartItem
from src.database import engine
from src.products.models import Product, Vendor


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
    db.flush()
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
    db.flush()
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


# --- concurrency (design 6.5 / 12): real commits on separate connections ------------


def _wait_for_lock_waiter(timeout=10.0):
    deadline = time.monotonic() + timeout
    with engine.connect() as conn:
        while time.monotonic() < deadline:
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = "
                    "current_database() AND wait_event_type = 'Lock'"
                )
            ).scalar()
            if waiting:
                return
            conn.rollback()
            time.sleep(0.02)
    raise AssertionError("no session ever blocked on the cart lock")


def _committed_cart():
    """Admin, two products and an open cart with one line, all committed."""
    tag = uuid.uuid4().hex[:8]
    with Session(engine) as s:
        admin = User(
            email=f"conc-{tag}@example.org",
            fname="Conc",
            lname="Admin",
            hashed_password="x",
            role_id=s.scalar(select(Role.id).where(Role.name == "Admin")),
        )
        v = Vendor(name=f"Conc vendor {tag}")
        s.add_all([admin, v])
        s.flush()
        p1 = Product(vendor_id=v.id, name="First", price=Decimal("1.00"))
        p2 = Product(vendor_id=v.id, name="Second", price=Decimal("2.00"))
        cart = Cart(created_by=admin.id)
        s.add_all([p1, p2, cart])
        s.flush()
        s.add(CartItem(cart_id=cart.id, user_id=admin.id, product_id=p1.id, quantity=1))
        s.commit()
        return admin.id, cart.id, p2.id


def _run_checkout(cart_id, admin_id, out):
    with Session(engine) as s:
        out["summary"] = service.checkout(s, cart_id, s.get(User, admin_id), None)


def _purge(admin_id, cart_id):
    """Remove everything _committed_cart and checkout committed, so other test modules
    (which may count users, carts, ...) never see it. Ordered carts and the audit log
    are immutable by trigger; replica mode (test superuser only) skips triggers."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        vendor_ids = (
            conn.execute(
                text(
                    "SELECT DISTINCT p.vendor_id FROM cart_items ci "
                    "JOIN products p ON p.id = ci.product_id WHERE ci.cart_id = :c"
                ),
                {"c": cart_id},
            )
            .scalars()
            .all()
        )
        for sql in (
            "DELETE FROM notifications WHERE user_id = :u",
            "DELETE FROM audit_log WHERE actor_id = :u",
            "DELETE FROM cart_items WHERE cart_id = :c",
            "DELETE FROM carts WHERE id = :c",
        ):
            conn.execute(text(sql), {"u": admin_id, "c": cart_id})
        conn.execute(
            text("DELETE FROM products WHERE vendor_id = ANY(:v)"), {"v": vendor_ids}
        )
        conn.execute(text("DELETE FROM vendors WHERE id = ANY(:v)"), {"v": vendor_ids})
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": admin_id})


def test_insert_committed_before_checkout_is_in_the_snapshot(_test_db):
    admin_id, cart_id, p2 = _committed_cart()
    try:
        writer = Session(engine)
        writer.add(
            CartItem(cart_id=cart_id, user_id=admin_id, product_id=p2, quantity=5)
        )
        writer.flush()  # trigger holds FOR SHARE on the cart until commit
        out = {}
        t = threading.Thread(target=_run_checkout, args=(cart_id, admin_id, out))
        t.start()
        _wait_for_lock_waiter()  # checkout's FOR UPDATE is queued behind the insert
        writer.commit()
        writer.close()
        t.join(10)
        lines = {
            line.product_id: line for v in out["summary"].vendors for line in v.lines
        }
        assert lines[p2].quantity == 5 and lines[p2].unit_price == Decimal("2.00")
        with Session(engine) as s:
            snaps = s.scalars(
                select(CartItem.snap_unit_price).where(CartItem.cart_id == cart_id)
            )
            assert None not in list(snaps)
    finally:
        _purge(admin_id, cart_id)


def test_insert_racing_a_checkout_is_rejected_not_lost(_test_db, monkeypatch):
    admin_id, cart_id, p2 = _committed_cart()
    reached, release = threading.Event(), threading.Event()
    real_notify = service.notify

    def paused_notify(
        *args, **kwargs
    ):  # runs after the lock + status update, pre-commit
        reached.set()
        release.wait(10)
        return real_notify(*args, **kwargs)

    monkeypatch.setattr(service, "notify", paused_notify)
    out, errors = {}, []

    def insert():
        with Session(engine) as s:
            s.add(
                CartItem(cart_id=cart_id, user_id=admin_id, product_id=p2, quantity=5)
            )
            try:
                s.commit()
            except DBAPIError as e:
                errors.append(e)

    try:
        checker = threading.Thread(target=_run_checkout, args=(cart_id, admin_id, out))
        checker.start()
        assert reached.wait(10)
        writer = threading.Thread(target=insert)
        writer.start()
        _wait_for_lock_waiter()  # the insert's FOR SHARE waits on checkout's lock
        release.set()
        checker.join(10)
        writer.join(10)
        assert [e.orig.pgcode for e in errors] == ["IA409"]
        assert p2 not in {
            line.product_id for v in out["summary"].vendors for line in v.lines
        }
        with Session(engine) as s:
            assert (
                s.scalar(
                    select(CartItem).where(
                        CartItem.cart_id == cart_id, CartItem.product_id == p2
                    )
                )
                is None
            )
    finally:
        release.set()
        _purge(admin_id, cart_id)
