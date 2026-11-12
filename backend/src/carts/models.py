from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base


class CartStatus(StrEnum):
    open = "open"
    ordered = "ordered"
    cancelled = "cancelled"


class ItemStatus(StrEnum):
    active = "active"
    pending = "pending"  # free-text item request awaiting Admin review


class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (
        # At most one open cart (D-1).
        Index(
            "one_open_cart",
            text("(true)"),
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str | None] = mapped_column(String(100))
    target_date: Mapped[date | None]
    status: Mapped[CartStatus] = mapped_column(
        Enum(CartStatus, name="cart_status"), server_default=CartStatus.open
    )
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    ordered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    ordered_at: Mapped[datetime | None]
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None]


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        # NULL product_ids are distinct, so many pending requests are allowed (FR-CART-5).
        UniqueConstraint("cart_id", "user_id", "product_id"),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint(
            "status = 'pending' OR product_id IS NOT NULL",
            name="product_unless_pending",
        ),
        CheckConstraint(
            "status = 'active' OR req_name IS NOT NULL", name="name_if_pending"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int]
    status: Mapped[ItemStatus] = mapped_column(
        Enum(ItemStatus, name="item_status"), server_default=ItemStatus.active
    )

    # Item-request details (FR-REQ-1), kept after resolution for history (FR-REQ-7).
    req_name: Mapped[str | None] = mapped_column(String(150))
    req_description: Mapped[str | None] = mapped_column(Text)
    req_brand: Mapped[str | None] = mapped_column(String(100))
    req_url: Mapped[str | None] = mapped_column(String(2048))
    req_preferred_vendor: Mapped[str | None] = mapped_column(String(100))
    req_estimated_price: Mapped[Decimal | None]
    req_notes: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None]

    # Snapshot taken at checkout (FR-ORD-3).
    snap_product_name: Mapped[str | None] = mapped_column(String(150))
    snap_vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"))
    snap_vendor_name: Mapped[str | None] = mapped_column(String(100))
    snap_unit_price: Mapped[Decimal | None]

    added_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class CartVendorNote(Base):
    """Fulfilment notes on an ordered cart (FR-ORD-9); never touches cart rows."""

    __tablename__ = "cart_vendor_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"), index=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"))
    vendor_order_ref: Mapped[str | None] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
