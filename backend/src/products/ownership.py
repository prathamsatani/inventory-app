"""Vendor ownership (SRS 3.13, design 5.2): which cart owner gets a vendor's items.

Invariant FR-OWN-9: every line and pending request in an open cart is for a vendor
its owner owns. Adds route by the owner and Session.check(vendor); changing a
vendor's owner refuses while the old owner's open cart uses it and locks that cart,
so an add racing the change fails one side (design 5.10).
"""

from fastapi import HTTPException, Request

from src.audit.service import log
from src.auth.models import User
from src.auth.permissions import has_permission
from src.carts.models import Cart, CartItem, CartStatus, ItemStatus
from src.db import Session
from src.notifications.service import notify, user_ids_with_permission
from src.products.models import Product, Vendor
from src.schemas import user_ref


def err(code: int, name: str, message: str, **extra) -> HTTPException:
    return HTTPException(code, {"code": name, "message": message, **extra})


def can_own(user: User) -> bool:
    """Who may own vendors and run a cart (FR-OWN-1)."""
    return user.is_active and has_permission(user, "cart:create")


def open_cart_of(db: Session, owner_id: int) -> Cart | None:
    return next(
        (
            c
            for c in db.all(Cart)
            if c.status == CartStatus.open and c.owner_id == owner_id
        ),
        None,
    )


def vendor_in_cart(db: Session, cart: Cart, vendor_id: int) -> bool:
    """A line for one of the vendor's products, or a pending request routed by it."""
    pids = {p.id for p in db.all(Product) if p.vendor_id == vendor_id}
    return any(
        i.product_id in pids
        or (i.status == ItemStatus.pending and i.req_vendor_id == vendor_id)
        for i in db.all(CartItem, cart.id)
    )


def notify_unowned(db: Session, vendor: Vendor, why: str) -> None:
    """FR-OWN-8 / FR-NOT-11: every Superadmin (vendor:assign holder) is told."""
    notify(
        db,
        user_ids_with_permission(db, "vendor:assign"),
        "vendor.unowned",
        f"{vendor.name} has no owner ({why}). Give it to an Admin so members can "
        "order from it.",
        "vendor",
        vendor.id,
        data={"vendor": vendor.name, "why": why},
    )


def set_owner(
    db: Session,
    vendor: Vendor,
    owner_id: int | None,
    actor: User,
    request: Request | None,
    action: str,
    why: str,
) -> None:
    """Change the owner (callers commit). `why` explains an unowned vendor."""
    old = vendor.owner_id
    if old == owner_id:
        return
    if old is not None:
        cart = open_cart_of(db, old)
        if cart is not None:
            if vendor_in_cart(db, cart, vendor.id):
                raise err(
                    409,
                    "vendor_in_open_cart",
                    f"{vendor.name} has items in an open cart; it can change owner "
                    "once that cart is checked out.",
                )
            db.lock(cart)  # an add committing first makes this commit fail
    vendor.owner_id = owner_id
    log(
        db,
        actor.id,
        action,
        "vendor",
        vendor.id,
        before={"owner_id": old},
        after={"owner_id": owner_id},
        request=request,
    )
    if owner_id is None:
        notify_unowned(db, vendor, why)


def release_if_not_owner(
    db: Session, user: User, actor: User, request: Request | None
) -> None:
    """After a change to `user` (role, overrides, deactivation): if they can no longer
    own vendors, release them all (FR-ADM-11). Refused while they have an open cart;
    the caller's pending changes are rolled back then."""
    if can_own(user):
        return
    if open_cart_of(db, user.id) is not None:
        db.rollback()
        raise err(
            409,
            "owner_has_open_cart",
            "This user has an open cart. Check it out or cancel it first.",
        )
    why = f"{user.fname} {user.lname} can no longer run a cart"
    for v in db.all(Vendor):
        if v.owner_id == user.id:
            set_owner(db, v, None, actor, request, "vendor.owner_changed", why)


def default_owner(actor: User, requested: int | None) -> int | None:
    """Owner of a vendor created in the catalog or by import (FR-OWN-5)."""
    if has_permission(actor, "vendor:assign"):
        return requested
    return actor.id if can_own(actor) else None


def cart_label(user: User) -> str:
    """Name of an owner's carts for members (FR-OWN-4)."""
    return user.cart_label or f"{user.fname}'s cart"


def owner_carts(db: Session) -> dict[int, dict]:
    """owner id -> {owner, title, open_cart_id} for every user who owns a vendor: where
    a product of theirs goes (FR-CAT-1). One read of USER and CART."""
    users = {u.id: u for u in db.all(User)}
    open_carts = {c.owner_id: c for c in db.all(Cart) if c.status == CartStatus.open}
    out = {}
    for uid in {v.owner_id for v in db.all(Vendor) if v.owner_id is not None}:
        u, c = users.get(uid), open_carts.get(uid)
        if u is not None:
            out[uid] = {
                "owner": user_ref(u),
                "title": (c.title if c and c.title else cart_label(u)),
                "open_cart_id": c.id if c else None,
            }
    return out
