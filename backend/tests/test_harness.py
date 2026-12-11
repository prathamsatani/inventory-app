"""Proves the shared harness and the storage invariants every domain relies on."""

import pytest

from src.auth.permissions import effective_permissions
from src.carts.models import Cart, CartItem, CartStatus
from src.db import Conflict, GuardViolation, Session, UniqueViolation


def test_seeded_roles_inherit_permissions(make_user):
    general = effective_permissions(make_user("General User"))
    admin = effective_permissions(make_user("Admin"))
    superadmin = effective_permissions(make_user("Superadmin"))
    assert "cart:edit_own" in general and "cart:checkout" not in general
    assert general < admin and "catalog:manage" in admin
    assert "user:approve" in admin  # v0.2: Admins approve join requests
    assert admin < superadmin and len(superadmin) == 20


def test_as_user_authenticates_requests(client, make_user, as_user):
    as_user(make_user())
    assert client.get("/healthz").status_code == 200


def _open_cart(db, user):
    cart = db.add(Cart(owner_id=user.id, created_by=user.id))
    db.commit()
    return cart


def test_ordered_cart_lines_are_immutable(db, make_user):
    u = make_user("Admin")
    cart = _open_cart(db, u)
    db.add(CartItem(cart_id=cart.id, user_id=u.id, product_id=1, quantity=1))
    db.commit()
    other = Session()  # another request
    other.get(Cart, cart.id).status = CartStatus.ordered
    other.commit()
    line = Session().all(CartItem, cart.id)[0]
    line.quantity = 9
    with pytest.raises(GuardViolation):
        line._db.commit()


def test_a_closed_cart_cannot_change(db, make_user):
    cart = _open_cart(db, make_user("Admin"))
    cart.status = CartStatus.cancelled
    db.commit()
    cart.title = "renamed"
    with pytest.raises(GuardViolation):
        db.commit()


def test_one_open_cart_and_unique_lines(db, make_user):
    u = make_user("Admin")
    cart = _open_cart(db, u)
    db.add(Cart(owner_id=u.id, created_by=u.id))
    with pytest.raises(UniqueViolation) as exc:
        db.commit()
    assert exc.value.constraint == "one_open_cart_per_owner"
    db.rollback()
    _open_cart(db, make_user("Admin"))  # another owner may have one open too
    for _ in range(2):
        db.add(CartItem(cart_id=cart.id, user_id=u.id, product_id=5, quantity=1))
    with pytest.raises(UniqueViolation):
        db.commit()


def test_a_stale_write_conflicts(db, make_user):
    u = make_user()
    a, b = Session().get(type(u), u.id), Session().get(type(u), u.id)
    a.fname = "A"
    a._db.commit()
    b.fname = "B"
    with pytest.raises(Conflict):
        b._db.commit()


def test_changing_a_unique_value_moves_its_marker(db, make_user):
    u = make_user(email="old@example.org")
    u.email = "new@example.org"
    db.commit()
    make_user(email="old@example.org")  # free again
    with pytest.raises(UniqueViolation):
        make_user(email="NEW@example.org")
