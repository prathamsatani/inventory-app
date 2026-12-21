from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from zoneinfo import ZoneInfo

import pytest

from src import config
from src.carts.models import Cart, CartItem, CartStatus
from src.products.models import Product, Vendor

URL = "/api/v1/analytics"
_names = count(1)


@pytest.fixture
def admin(make_user, as_user):
    return as_user(make_user("Admin"))


@pytest.fixture
def product(db):
    """product(name, price) -> dict; each call gets its own vendor."""

    def make(name, price="1.00"):
        vendor = db.add(Vendor(name=f"Vendor {next(_names)}"))
        p = db.add(Product(vendor_id=vendor.id, name=name, price=Decimal(price)))
        db.commit()
        return {
            "id": p.id,
            "name": name,
            "vid": vendor.id,
            "vendor": vendor.name,
            "price": price,
        }

    return make


@pytest.fixture
def cart(db, make_user):
    """cart([(user, product, qty)], ordered_at, status) -> cart id.

    Items are added (with checkout snapshots) while open, then the cart is closed;
    the cart guard forbids item writes afterwards.
    """
    creator = make_user("Admin")

    def make(lines, ordered_at="2026-10-15 12:00", status="ordered"):
        c = db.add(Cart(owner_id=creator.id, created_by=creator.id))
        for user, p, qty in lines:
            db.add(
                CartItem(
                    cart_id=c.id,
                    user_id=user.id,
                    product_id=p["id"],
                    quantity=qty,
                    snap_product_name=p["name"],
                    snap_vendor_id=p["vid"],
                    snap_vendor_name=p["vendor"],
                    snap_unit_price=Decimal(p["price"]),
                )
            )
        db.commit()
        if status != "open":
            c.status = CartStatus(status)
            if status == "ordered":
                c.ordered_at = datetime.fromisoformat(ordered_at).replace(tzinfo=UTC)
            db.commit()
        return c.id

    return make


def test_general_user_gets_403(client, make_user, as_user):
    as_user(make_user())
    for path in (
        "trends",
        "top-products",
        "vendors",
        "basket",
        "participation",
        "suggestions",
    ):
        assert client.get(f"{URL}/{path}").status_code == 403


def test_ignores_open_and_cancelled_carts(client, admin, cart, product):
    p = product("Bread", "2.50")
    cart([(admin, p, 1)], status="cancelled")
    cart([(admin, p, 2)])
    cart([(admin, p, 5)], status="open")
    items = client.get(f"{URL}/top-products").json()["items"]
    assert items == [
        {"product_id": p["id"], "product_name": "Bread", "quantity": 2, "spend": "5.00"}
    ]


def test_trends_monthly_buckets_and_date_range(client, admin, make_user, cart, product):
    bob = make_user()
    a, b = product("A", "1.50"), product("B", "10.00")
    cart([(admin, a, 2), (bob, b, 1)], "2026-09-03 10:00")
    cart([(admin, a, 1)], "2026-10-01 09:00")
    cart([(bob, a, 4)], "2026-10-31 23:00")
    items = client.get(f"{URL}/trends").json()["items"]
    assert [(i["bucket"], i["spend"], i["quantity"]) for i in items] == [
        ("2026-09", "13.00", 3),  # 2*1.50 + 10.00
        ("2026-10", "7.50", 5),  # 1*1.50 + 4*1.50
    ]
    assert items[0]["distinct_products"] == 2 and items[0]["distinct_contributors"] == 2
    assert items[1]["label"] == "Oct 2026"
    # `to` is inclusive of the whole day.
    ranged = client.get(
        f"{URL}/trends", params={"from": "2026-10-01", "to": "2026-10-31"}
    )
    assert [i["bucket"] for i in ranged.json()["items"]] == ["2026-10"]


def test_dates_and_months_use_the_household_time_zone(
    client, admin, cart, product, monkeypatch
):
    tz = replace(config.settings, tz=ZoneInfo("America/New_York"))
    monkeypatch.setattr(config, "settings", tz)
    cart([(admin, product("A"), 1)], "2026-12-01 02:00")  # Nov 30, 9 pm in New York
    r = client.get(f"{URL}/trends", params={"to": "2026-11-30"})
    assert [i["bucket"] for i in r.json()["items"]] == ["2026-11"]


def test_trends_per_cart(client, admin, cart, product):
    a = product("A")
    c1 = cart([(admin, a, 1)], "2026-09-01")
    c2 = cart([(admin, a, 3)], "2026-09-02")
    items = client.get(f"{URL}/trends", params={"bucket": "cart"}).json()["items"]
    assert [(i["bucket"], i["quantity"]) for i in items] == [(str(c1), 1), (str(c2), 3)]


def test_top_products_by_quantity_and_spend(client, admin, cart, product):
    cheap, dear = product("Cheap", "1.00"), product("Dear", "20.00")
    cart([(admin, cheap, 10), (admin, dear, 1)])
    by_qty = client.get(f"{URL}/top-products").json()["items"]
    by_spend = client.get(f"{URL}/top-products", params={"by": "spend", "limit": 1})
    assert [i["product_name"] for i in by_qty] == ["Cheap", "Dear"]
    assert by_spend.json()["items"] == [
        {
            "product_id": dear["id"],
            "product_name": "Dear",
            "quantity": 1,
            "spend": "20.00",
        }
    ]


def test_vendors_spend(client, admin, cart, product):
    a, b = product("A", "3.00"), product("B", "1.00")
    cart([(admin, a, 2), (admin, b, 1)])
    items = client.get(f"{URL}/vendors").json()["items"]
    assert items == [
        {
            "vendor_id": a["vid"],
            "vendor_name": a["vendor"],
            "spend": "6.00",
            "quantity": 2,
        },
        {
            "vendor_id": b["vid"],
            "vendor_name": b["vendor"],
            "spend": "1.00",
            "quantity": 1,
        },
    ]


@pytest.fixture
def five_carts(admin, cart, product):
    """Carts: {A,B} {A,B,C} {A,C} {B,D} {A,B,D}.  N = 5.

    Carts containing: A=4, B=4, C=2, D=2.  Pairs: AB=3, AC=2, BD=2, AD=1, BC=1, CD=0.
    """
    a, b, c, d = (product(n) for n in "ABCD")
    for basket in ([a, b], [a, b, c], [a, c], [b, d], [a, b, d]):
        cart([(admin, p, 1) for p in basket])
    return a, b, c, d


def _rules(body):
    return {(r["a"]["name"], r["b"]["name"]): r for r in body["items"]}


def test_basket_support_confidence_lift_match_hand_computation(client, five_carts):
    body = client.get(
        f"{URL}/basket", params={"min_support": 0.4, "min_confidence": 0.3}
    ).json()
    rules = _rules(body)
    assert body["baskets"] == 5
    # Support >= 0.4 needs >= 2 shared carts: AB, AC, BD in both directions.
    assert set(rules) == {
        ("A", "B"),
        ("B", "A"),
        ("A", "C"),
        ("C", "A"),
        ("B", "D"),
        ("D", "B"),
    }
    # A->B: support 3/5 = 0.6, confidence 3/4 = 0.75, lift 0.75 / (4/5) = 0.9375
    ab = rules[("A", "B")]
    assert (ab["support"], ab["confidence"]) == pytest.approx((0.6, 0.75))
    assert ab["lift"] == pytest.approx(0.9375)
    # C->A: support 2/5 = 0.4, confidence 2/2 = 1.0, lift 1.0 / (4/5) = 1.25
    ca = rules[("C", "A")]
    assert (ca["support"], ca["confidence"], ca["lift"]) == pytest.approx(
        (0.4, 1.0, 1.25)
    )
    # A->C: support 2/5 = 0.4, confidence 2/4 = 0.5, lift 0.5 / (2/5) = 1.25
    ac = rules[("A", "C")]
    assert (ac["support"], ac["confidence"], ac["lift"]) == pytest.approx(
        (0.4, 0.5, 1.25)
    )
    # Highest lift first.
    assert body["items"][-1]["lift"] == pytest.approx(0.9375)


def test_basket_thresholds_filter(client, five_carts):
    # Only rules with confidence 1.0: C->A (2/2) and D->B (2/2).
    body = client.get(
        f"{URL}/basket", params={"min_support": 0.4, "min_confidence": 0.8}
    ).json()
    assert set(_rules(body)) == {("C", "A"), ("D", "B")}
    # Support 0.2 admits the single-cart pairs AD (1/5) and BC (1/5) as well.
    loose = client.get(
        f"{URL}/basket", params={"min_support": 0.2, "min_confidence": 0}
    )
    assert ("A", "D") in _rules(loose.json()) and ("C", "D") not in _rules(loose.json())
    assert client.get(f"{URL}/basket", params={"min_support": 2}).status_code == 422


def test_basket_unit_user_splits_cart_per_contributor(
    client, admin, make_user, cart, product
):
    bob = make_user()
    p, q, r = product("P"), product("Q"), product("R")
    cart([(admin, p, 1), (admin, q, 1), (bob, q, 1), (bob, r, 1)])
    params = {"min_support": 0, "min_confidence": 0}
    per_cart = client.get(f"{URL}/basket", params=params).json()
    assert per_cart["baskets"] == 1 and ("P", "R") in _rules(per_cart)
    per_user = client.get(f"{URL}/basket", params={**params, "unit": "user"}).json()
    # Baskets {P,Q} (admin) and {Q,R} (bob): P->Q support 1/2, confidence 1/1,
    # lift 1 / (2/2) = 1.0; P and R never share a basket.
    rules = _rules(per_user)
    assert per_user["baskets"] == 2 and ("P", "R") not in rules
    pq = rules[("P", "Q")]
    assert (pq["support"], pq["confidence"], pq["lift"]) == pytest.approx(
        (0.5, 1.0, 1.0)
    )


def test_basket_with_no_carts(client, admin):
    assert client.get(f"{URL}/basket").json() == {"baskets": 0, "items": []}


def test_participation(client, admin, make_user, cart, product):
    bob = make_user(fname="Bob", lname="Smith")
    a, b = product("A"), product("B")
    cart([(bob, a, 2), (bob, b, 1), (admin, a, 1)])
    cart([(bob, a, 1)])
    items = client.get(f"{URL}/participation").json()["items"]
    assert items[0] == {
        "user": {"id": bob.id, "name": "Bob Smith"},
        "carts": 2,
        "items": 4,
    }
    assert items[1]["user"]["id"] == admin.id and items[1]["carts"] == 1


def test_csv_export(client, admin, cart, product):
    a, b = product("A", "2.00"), product("B")
    cart([(admin, a, 3), (admin, b, 1)])
    r = client.get(f"{URL}/top-products", params={"format": "csv"})
    assert r.headers["content-type"].startswith("text/csv")
    assert r.text.splitlines()[:2] == [
        "product_id,product_name,quantity,spend",
        f"{a['id']},A,3,6.00",
    ]
    basket = client.get(
        f"{URL}/basket", params={"format": "csv", "min_support": 0, "min_confidence": 0}
    )
    assert (
        basket.text.splitlines()[0] == "a_id,a_name,b_id,b_name,support,confidence,lift"
    )


def test_suggestions_use_last_six_carts(client, admin, cart, product):
    old, staple, sometimes, rare = (
        product(n) for n in ("Old", "Staple", "Sometimes", "Rare")
    )
    # The oldest cart falls outside the last 6, so "Old" (1 of 7 overall) is not counted.
    cart([(admin, old, 1)], "2026-01-01")
    for month in range(2, 8):  # 6 most recent carts
        lines = [(admin, staple, 1)]
        if month <= 4:
            lines.append((admin, sometimes, 1))  # 3 of 6 = 50%: suggested
        if month == 7:
            lines.append((admin, rare, 1))  # 1 of 6: not suggested
        cart(lines, f"2026-0{month}-01")
    items = client.get(f"{URL}/suggestions").json()["items"]
    assert [(i["product_name"], i["carts_ordered_in"]) for i in items] == [
        ("Staple", 6),
        ("Sometimes", 3),
    ]
    assert items[0]["vendor_name"] == staple["vendor"]


def test_participation_csv_neutralises_formulas(
    client, admin, make_user, cart, product
):
    evil = make_user(fname='=HYPERLINK("x")', lname="Y")
    cart([(evil, product("A"), 1)])
    r = client.get(f"{URL}/participation", params={"format": "csv"})
    assert "'=HYPERLINK" in r.text and "\n=HYPERLINK" not in r.text
