"""Vendors, products, CSV import (FR-CAT-*)."""

from test_carts import API, audits, product, vendor

from src.db import Session
from src.products.models import Product
from tests.helpers import fresh


def _named(name):
    return next((p for p in Session().all(Product) if p.name == name), None)


def test_general_user_reads_but_cannot_manage(client, db, make_user, as_user):
    p = product(
        db, name="Readable widget", v=vendor(db, owner_id=make_user("Admin").id)
    )
    as_user(make_user())
    r = client.get(f"{API}/products", params={"q": "readable widget"})
    assert r.status_code == 200
    assert [i["id"] for i in r.json()["items"]] == [p.id]
    assert client.get(f"{API}/vendors").status_code == 200
    assert client.post(f"{API}/vendors", json={"name": "X"}).status_code == 403
    body = {"vendor_id": p.vendor_id, "name": "Y", "price": "1.00"}
    assert client.post(f"{API}/products", json=body).status_code == 403
    assert (
        client.patch(f"{API}/products/{p.id}", json={"price": "2"}).status_code == 403
    )


def test_admin_creates_vendor_and_product(client, db, make_user, as_user):
    admin = as_user(make_user("Admin"))
    r = client.post(
        f"{API}/vendors", json={"name": "Globex Cat", "website": "https://g.example"}
    )
    assert r.status_code == 201
    v = r.json()
    assert v["is_active"] is True and v["contact_email"] is None
    assert v["owner"]["id"] == admin.id  # FR-OWN-5: an Admin owns what they create
    r = client.post(
        f"{API}/products",
        json={
            "vendor_id": v["id"],
            "name": "Stapler",
            "price": "12.5",
            "weight": "0.4",
        },
    )
    assert r.status_code == 201
    assert r.json() | {"id": 0} == {
        "id": 0,
        "name": "Stapler",
        "price": "12.50",
        "weight": "0.400",
        "url": None,
        "sku": None,
        "is_active": True,
        "vendor": {"id": v["id"], "name": "Globex Cat"},
        "cart": {
            "owner": {"id": admin.id, "name": f"{admin.fname} {admin.lname}"},
            "title": f"{admin.fname}'s cart",
            "open_cart_id": None,
        },
    }
    (row,) = audits(db, "catalog.product_created", r.json()["id"])
    assert row.actor_id == admin.id and row.after["price"] == "12.50"
    assert audits(db, "catalog.vendor_created", v["id"])


def test_names_are_unique_case_insensitively(client, db, make_user, as_user):
    v = vendor(db, name="Unique Vendor")
    product(db, name="Unique Thing", v=v)
    as_user(make_user("Admin"))
    r = client.post(f"{API}/vendors", json={"name": "unique VENDOR"})
    assert r.status_code == 409
    body = {"vendor_id": v.id, "name": "UNIQUE thing", "price": "1"}
    assert client.post(f"{API}/products", json=body).status_code == 409
    other = vendor(db)  # same product name under another vendor is fine
    assert (
        client.post(f"{API}/products", json=body | {"vendor_id": other.id}).status_code
        == 201
    )


def test_filters_and_inactive_hidden_by_default(client, db, make_user, as_user):
    admin = make_user("Admin")
    v = vendor(db, owner_id=admin.id)
    live = product(db, name="Filter live", v=v)
    dead = product(db, name="Filter dead", v=v, is_active=False)
    product(db, name="Filter elsewhere", v=vendor(db, owner_id=admin.id))
    as_user(make_user())
    r = client.get(f"{API}/products", params={"vendor_id": v.id})
    assert [i["id"] for i in r.json()["items"]] == [live.id]
    r = client.get(
        f"{API}/products", params={"vendor_id": v.id, "include_inactive": True}
    )
    assert {i["id"] for i in r.json()["items"]} == {live.id, dead.id}
    r = client.get(f"{API}/products", params={"q": "filter", "limit": 1})
    assert len(r.json()["items"]) == 1 and r.json()["total"] >= 2
    pct = product(db, name="100% cotton swab", v=v)
    r = client.get(f"{API}/products", params={"q": "0% cot", "vendor_id": v.id})
    assert [i["id"] for i in r.json()["items"]] == [
        pct.id
    ]  # % is literal, not a wildcard
    r = client.get(f"{API}/products", params={"q": "1%n", "vendor_id": v.id})
    assert r.json()["items"] == []


def test_patch_product_and_vendor(client, db, make_user, as_user):
    p = product(db, price="1.00")
    as_user(make_user("Admin"))
    r = client.patch(
        f"{API}/products/{p.id}", json={"price": "2.25", "is_active": False}
    )
    assert (
        r.status_code == 200
        and r.json()["price"] == "2.25"
        and not r.json()["is_active"]
    )
    (row,) = audits(db, "catalog.product_updated", p.id)
    assert row.before["price"] == "1.00" and row.after["price"] == "2.25"
    assert (
        client.patch(f"{API}/products/{p.id}", json={"name": None}).status_code == 422
    )
    r = client.patch(f"{API}/vendors/{p.vendor_id}", json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert (
        client.patch(f"{API}/products/999999", json={"price": "1"}).status_code == 404
    )


def test_request_resolver_without_catalog_manage_can_create_only(
    client, db, make_user, as_user
):
    user = make_user()
    user.overrides["request:resolve"] = True
    db.commit()
    as_user(user)
    r = client.post(f"{API}/vendors", json={"name": "Resolver Vendor"})
    assert r.status_code == 201
    assert (
        client.patch(f"{API}/vendors/{r.json()['id']}", json={"notes": "x"}).status_code
        == 403
    )


def _import(client, text):
    return client.post(
        f"{API}/products/import", files={"file": ("p.csv", text, "text/csv")}
    )


def test_csv_import_creates_updates_and_reports_errors(client, db, make_user, as_user):
    v = vendor(db, name="Import Existing")
    existing = product(db, name="Pens", price="1.00", v=v, sku="KEEP")
    as_user(make_user("Admin"))
    csv_text = (
        "name,vendor,price,weight,url,sku\n"
        "pens,import existing,1.50,,,\n"  # update by (vendor, lower(name)); blanks keep
        "Folder,Import Brand New,0.99,0.1,https://f.example,F1\n"  # new vendor
        ",Import Existing,1.00,,,\n"  # no name
        "Clip,Import Existing,abc,,,\n"  # bad price
    )
    r = _import(client, csv_text)
    assert r.status_code == 200
    body = r.json()
    assert body["created"] == 1 and body["updated"] == 1
    assert [e["row"] for e in body["errors"]] == [4, 5]
    assert body["errors"][1]["message"].startswith("price")
    existing = fresh(existing)
    assert str(existing.price) == "1.50" and existing.sku == "KEEP"
    folder = _named("Folder")
    assert folder is not None and folder.sku == "F1"
    assert audits(db, "catalog.import")


def test_csv_import_batches_stay_within_the_transaction_limit(
    client, make_user, as_user
):
    # Superadmin imports leave new vendors unowned: 2 writes + 3 notifications each.
    boss, *_ = [make_user("Superadmin") for _ in range(3)]
    as_user(boss)
    rows = ["Batch A,Batch Vendor A,1"]  # 7 writes
    rows += [f"Item {n},Batch Vendor A,1" for n in range(44)]  # 2 each: 95
    rows += ["Batch B,Batch Vendor B,1"]  # 7 more
    r = _import(client, "name,vendor,price\n" + "\n".join(rows) + "\n")
    assert r.status_code == 200 and r.json()["created"] == 46


def test_csv_import_rejects_bad_header_and_needs_manage(client, make_user, as_user):
    as_user(make_user("Admin"))
    assert _import(client, "title,cost\nx,1\n").status_code == 422
    as_user(make_user())
    assert _import(client, "name,vendor,price\nx,y,1\n").status_code == 403


def test_urls_must_be_http(client, db, make_user, as_user):
    v = vendor(db)
    as_user(make_user("Admin"))
    bad = {"vendor_id": v.id, "name": "Bad URL", "price": "1", "url": "javascript:x"}
    r = client.post(f"{API}/products", json=bad)
    assert r.status_code == 422 and "url" in r.json()["error"]["fields"]
    ok = bad | {"url": "https://shop.example/p"}
    assert client.post(f"{API}/products", json=ok).status_code == 201
    r = client.post(f"{API}/vendors", json={"name": "Bad Site", "website": "ftp://x"})
    assert r.status_code == 422 and "website" in r.json()["error"]["fields"]
    r = client.patch(f"{API}/vendors/{v.id}", json={"website": "javascript:x"})
    assert r.status_code == 422
    r = client.patch(f"{API}/vendors/{v.id}", json={"notes": "x" * 2001})
    assert r.status_code == 422


def test_product_cannot_move_to_inactive_vendor(client, db, make_user, as_user):
    p = product(db)
    off = vendor(db, is_active=False)
    as_user(make_user("Admin"))
    r = client.patch(f"{API}/products/{p.id}", json={"vendor_id": off.id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "vendor_inactive"
    assert fresh(p).vendor_id != off.id


def test_product_cannot_be_created_on_inactive_vendor(client, db, make_user, as_user):
    off = vendor(db, is_active=False)
    as_user(make_user("Admin"))
    r = client.post(
        f"{API}/products", json={"vendor_id": off.id, "name": "Ghost", "price": "1.00"}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "vendor_inactive"


def test_csv_import_reports_inactive_vendor_and_bad_url(client, db, make_user, as_user):
    vendor(db, name="Import Inactive", is_active=False)
    as_user(make_user("Admin"))
    r = _import(
        client,
        "name,vendor,price,url\n"
        "Stapler,Import Inactive,1.00,\n"
        "Tape,Import Active New,1.00,javascript:x\n",
    )
    body = r.json()
    assert body["created"] == 0
    assert [e["row"] for e in body["errors"]] == [2, 3]
    assert body["errors"][0]["message"] == "vendor: vendor is inactive"
    assert _named("Stapler") is None


def test_get_one_product_includes_inactive(client, db, make_user, as_user):
    p = product(db, name="Single widget", v=vendor(db, owner_id=make_user("Admin").id))
    as_user(make_user())
    r = client.get(f"{API}/products/{p.id}")
    assert r.status_code == 200
    assert (
        r.json()["name"] == "Single widget" and r.json()["vendor"]["id"] == p.vendor_id
    )
    p.is_active = False
    db.commit()
    assert client.get(f"{API}/products/{p.id}").json()["is_active"] is False
    assert client.get(f"{API}/products/999999").status_code == 404


def test_get_one_product_needs_catalog_read(client, db, make_user, as_user):
    p = product(db)
    user = as_user(make_user())
    user.overrides["catalog:read"] = False
    db.commit()
    assert client.get(f"{API}/products/{p.id}").status_code == 403
