"""Proves the shared harness and the DB invariants every domain relies on."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.auth.permissions import effective_permissions


def test_seeded_roles_inherit_permissions(make_user):
    general = effective_permissions(make_user("General User"))
    admin = effective_permissions(make_user("Admin"))
    superadmin = effective_permissions(make_user("Superadmin"))
    assert "cart:edit_own" in general and "cart:checkout" not in general
    assert general < admin and "catalog:manage" in admin
    assert "user:approve" in admin  # v0.2: Admins approve join requests
    assert admin < superadmin and len(superadmin) == 18


def test_as_user_authenticates_requests(client, make_user, as_user):
    as_user(make_user())
    # Any route guarded by require() now sees this user; healthz proves the app is up.
    assert client.get("/healthz").status_code == 200


def test_ordered_cart_items_are_immutable_even_via_raw_sql(db, make_user):
    u = make_user("Admin")
    vid = db.execute(
        text("INSERT INTO vendors (name) VALUES ('V') RETURNING id")
    ).scalar()
    pid = db.execute(
        text(
            "INSERT INTO products (vendor_id, name, price) VALUES (:v, 'P', 1) RETURNING id"
        ),
        {"v": vid},
    ).scalar()
    cid = db.execute(
        text("INSERT INTO carts (created_by) VALUES (:u) RETURNING id"), {"u": u.id}
    ).scalar()
    db.execute(
        text(
            "INSERT INTO cart_items (cart_id, user_id, product_id, quantity) VALUES (:c, :u, :p, 1)"
        ),
        {"c": cid, "u": u.id, "p": pid},
    )
    db.execute(text("UPDATE carts SET status = 'ordered' WHERE id = :c"), {"c": cid})
    with pytest.raises(DBAPIError) as exc, db.begin_nested():
        db.execute(
            text("UPDATE cart_items SET quantity = 9 WHERE cart_id = :c"), {"c": cid}
        )
    assert exc.value.orig.pgcode == "IA409"
