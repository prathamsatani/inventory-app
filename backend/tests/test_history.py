"""Cart history list with filters, read-only detail, and /me/history (FR-HIST-*)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from test_carts import API, add, new_cart, product, vendor

from src.auth.models import Permission, UserPermissionOverride


def _ordered_cart(client, as_user, admin, items, title=None):
    """items: [(user, product, qty)]. Returns the ordered cart id."""
    cart_id = new_cart(client, as_user, admin, title=title)
    for user, p, qty in items:
        as_user(user)
        add(client, cart_id, p.id, qty)
    as_user(admin)
    assert client.post(f"{API}/carts/{cart_id}/checkout").status_code == 200
    return cart_id


def _ids(client, **params):
    r = client.get(f"{API}/carts", params=params | {"limit": 200})
    assert r.status_code == 200
    return [c["id"] for c in r.json()["items"]]


def test_history_list_counts_costs_and_filters(client, db, make_user, as_user):
    admin, general = make_user("Admin"), make_user()
    v1, v2 = vendor(db), vendor(db)
    p1, p2 = product(db, price="2.00", v=v1), product(db, price="5.00", v=v2)
    first = _ordered_cart(
        client, as_user, admin, [(general, p1, 3), (admin, p2, 1)], "First"
    )
    second = _ordered_cart(client, as_user, admin, [(general, p1, 1)])
    open_id = new_cart(client, as_user, admin)

    as_user(general)
    r = client.get(f"{API}/carts", params={"status": "ordered", "limit": 200})
    row = next(c for c in r.json()["items"] if c["id"] == first)
    assert row["title"] == "First" and row["status"] == "ordered"
    assert row["item_count"] == 4 and row["total_cost"] == "11.00"
    assert row["ordered_by"]["id"] == admin.id
    ordered = _ids(client, status="ordered")
    assert {first, second} <= set(ordered) and open_id not in ordered
    assert ordered.index(second) < ordered.index(first)  # newest first

    assert set(_ids(client, vendor_id=v2.id)) == {first}
    assert set(_ids(client, product_id=p1.id)) == {first, second}
    today = datetime.now(UTC).date()
    assert first in _ids(client, **{"from": today.isoformat(), "to": today.isoformat()})
    assert first not in _ids(client, to=(today - timedelta(days=1)).isoformat())
    assert first not in _ids(
        client, **{"from": (today + timedelta(days=1)).isoformat()}
    )


def test_history_detail_is_readable_by_everyone(client, db, make_user, as_user):
    admin = make_user("Admin")
    cart_id = _ordered_cart(client, as_user, admin, [(admin, product(db), 2)])
    as_user(make_user())
    r = client.get(f"{API}/carts/{cart_id}")
    assert r.status_code == 200 and r.json()["status"] == "ordered"
    assert client.get(f"{API}/carts/999999").status_code == 404


def test_me_history_lists_only_own_items_from_ordered_carts(
    client, db, make_user, as_user
):
    admin, me, other = make_user("Admin"), make_user(), make_user()
    v = vendor(db, name="Hist Vendor")
    mine = product(db, price="1.25", name="Mine", v=v)
    theirs = product(db, price="9.00", v=v)
    cart_id = _ordered_cart(
        client, as_user, admin, [(me, mine, 4), (other, theirs, 1)], "Hist"
    )
    open_id = new_cart(client, as_user, admin)
    as_user(me)
    add(client, open_id, mine.id, 1)  # open cart: not history yet
    r = client.get(f"{API}/me/history")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    (row,) = body["items"]
    assert row["cart"]["id"] == cart_id and row["cart"]["title"] == "Hist"
    assert row["cart"]["ordered_at"]
    assert row | {"cart": None} == {
        "cart": None,
        "product_name": "Mine",
        "vendor_name": "Hist Vendor",
        "quantity": 4,
        "unit_price": "1.25",
        "subtotal": "5.00",
    }


def test_history_list_defaults_to_ordered_carts(client, db, make_user, as_user):
    admin = make_user("Admin")
    ordered = _ordered_cart(client, as_user, admin, [(admin, product(db), 1)])
    open_id = new_cart(client, as_user, admin)
    as_user(make_user())
    ids = _ids(client)
    assert ordered in ids and open_id not in ids
    assert open_id in _ids(client, status="open")  # explicit filter still works


def test_history_detail_guards_open_and_cancelled_carts(client, db, make_user, as_user):
    admin, boss = make_user("Admin"), make_user("Superadmin")
    open_id = new_cart(client, as_user, admin)
    general = make_user()
    as_user(general)
    assert client.get(f"{API}/carts/{open_id}").status_code == 200
    perm = db.scalar(select(Permission).where(Permission.name == "cart:read"))
    db.add(
        UserPermissionOverride(user_id=general.id, permission_id=perm.id, allow=False)
    )
    db.flush()
    db.refresh(general)
    assert client.get(f"{API}/carts/{open_id}").status_code == 403

    as_user(boss)
    assert client.post(f"{API}/carts/{open_id}/cancel").status_code == 200
    as_user(make_user())
    assert client.get(f"{API}/carts/{open_id}").status_code == 404
    as_user(admin)  # cart:manage_any
    r = client.get(f"{API}/carts/{open_id}")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
