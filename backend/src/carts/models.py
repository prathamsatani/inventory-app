from dataclasses import field
from datetime import date, datetime, timedelta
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
    # At most one open cart per owner (D-21): a marker exists only while open.
    unique = {  # noqa: RUF012
        "one_open_cart_per_owner": lambda c: (
            str(c.owner_id) if c.status == CartStatus.open else None
        )
    }
    # Ordered and cancelled carts never change again (was the carts_guard trigger).
    frozen_unless = {"status": CartStatus.open}  # noqa: RUF012
    id: int | None = None
    title: str | None = None
    target_date: date | None = None
    status: CartStatus = CartStatus.open
    owner_id: int  # the cart owner (Admin); its lines are for vendors they own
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
    req_vendor_id: int | None = None  # the vendor the request was routed by (FR-REQ-1)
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


TRIAGE_RETENTION = timedelta(days=180)


class TriageStatus(StrEnum):
    open = "open"
    taken = "taken"  # routed into a cart (cart_id says which)
    rejected = "rejected"
    withdrawn = "withdrawn"


@entity
class TriageRequest(Model):
    """An item request whose requester was not sure of the vendor (FR-REQ-9). It is in
    no cart until a cart owner routes it. Ids come from the CartItem counter, so the
    request keeps its id when it becomes a cart line. Kept after handling so a late
    second action can be told who acted; maintenance deletes old handled rows."""

    pk = "TRIAGE"
    id: int | None = None
    user_id: int
    quantity: int
    status: TriageStatus = TriageStatus.open
    req_name: str
    req_description: str | None = None
    req_brand: str | None = None
    req_url: str | None = None
    req_estimated_price: Decimal | None = None
    req_notes: str | None = None
    handled_by: int | None = None
    handled_at: datetime | None = None
    cart_id: int | None = None
    reason: str | None = None
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)

    def extra(self) -> dict:
        # Handled rows expire by DynamoDB TTL after 180 days, like notifications.
        if self.status == TriageStatus.open or self.handled_at is None:
            return {}
        return {"expires_at": int((self.handled_at + TRIAGE_RETENTION).timestamp())}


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
