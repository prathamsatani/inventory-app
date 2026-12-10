from dataclasses import field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from src.db import Model, entity, now


class CartStatus(StrEnum):
    open = "open"
    ordered = "ordered"
    cancelled = "cancelled"


class ItemStatus(StrEnum):
    active = "active"
    pending = "pending"  # free-text item request awaiting Admin review


@entity
class Cart(Model):
    pk = "CART"
    # At most one open cart (D-1): a marker exists only while status is open.
    unique = {  # noqa: RUF012
        "one_open_cart": lambda c: "open" if c.status == CartStatus.open else None
    }
    # Ordered and cancelled carts never change again (was the carts_guard trigger).
    frozen_unless = {"status": CartStatus.open}  # noqa: RUF012
    id: int | None = None
    title: str | None = None
    target_date: date | None = None
    status: CartStatus = CartStatus.open
    created_by: int
    created_at: datetime = field(default_factory=now)
    ordered_by: int | None = None
    ordered_at: datetime | None = None
    cancelled_by: int | None = None
    cancelled_at: datetime | None = None


@entity
class CartItem(Model):
    """A cart line. Every write also touches its cart on condition status = open
    (was the cart_items_guard trigger), so a write racing checkout is rejected."""

    pk = "CART#{}"
    pk_field = "cart_id"
    # Product lines are unique per (cart, user, product); pending requests have no
    # product, so any number of them is allowed (FR-CART-5).
    unique = {  # noqa: RUF012
        "cart_items_cart_id_user_id_product_id_key": lambda i: (
            f"{i.cart_id}#{i.user_id}#{i.product_id}" if i.product_id else None
        )
    }
    parent_ref = (Cart, "cart_id")
    parent_ok = {"status": CartStatus.open}  # noqa: RUF012
    id: int | None = None
    cart_id: int
    user_id: int
    product_id: int | None = None
    quantity: int
    status: ItemStatus = ItemStatus.active

    # Item-request details (FR-REQ-1), kept after resolution for history (FR-REQ-7).
    req_name: str | None = None
    req_description: str | None = None
    req_brand: str | None = None
    req_url: str | None = None
    req_preferred_vendor: str | None = None
    req_estimated_price: Decimal | None = None
    req_notes: str | None = None
    resolved_by: int | None = None
    resolved_at: datetime | None = None

    # Snapshot taken at checkout (FR-ORD-3).
    snap_product_name: str | None = None
    snap_vendor_id: int | None = None
    snap_vendor_name: str | None = None
    snap_unit_price: Decimal | None = None

    added_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)


@entity
class CartVendorNote(Model):
    """Fulfilment notes on an ordered cart (FR-ORD-9); never touches cart rows."""

    pk = "NOTE#{}"
    pk_field = "cart_id"
    id: int | None = None
    cart_id: int
    vendor_id: int
    vendor_order_ref: str | None = None
    note: str | None = None
    created_by: int
    created_at: datetime = field(default_factory=now)
