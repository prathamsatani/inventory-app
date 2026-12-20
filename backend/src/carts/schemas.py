from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from src.carts.models import CartStatus
from src.products.schemas import (
    Money,
    Notes,
    PatchModel,
    ProductFields,
    Url,
    VendorIn,
    VendorRef,
    text_field,
)
from src.schemas import UserRef

Quantity = Annotated[int, Field(ge=1, le=1_000_000)]


def _opt(n: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=n)] | None


# --- inputs --------------------------------------------------------------------------


class CartCreate(BaseModel):
    title: _opt(100) = None
    target_date: date | None = None


class NewItem(BaseModel):
    """A product a member adds that isn't in the catalog yet: it is created on the fly."""

    vendor_id: int
    name: text_field(150)
    price: Money
    url: Url | None = None
    # A product has no brand or description: they are kept in its name.
    brand: _opt(100) = None
    description: _opt(500) = None

    def product_name(self) -> str:
        name = self.name
        if self.brand and self.brand.casefold() not in name.casefold():
            name = f"{self.brand} {name}"
        if self.description:
            name = f"{name} ({self.description})"
        return name[:150]


class ItemAdd(BaseModel):
    product_id: int | None = None
    new_product: NewItem | None = None
    quantity: Quantity
    # The cart the client showed the user; 409 cart_changed if routing now differs.
    expect_cart_id: int | None = None

    @model_validator(mode="after")
    def _one_product(self):
        if (self.product_id is None) == (self.new_product is None):
            raise ValueError("Give exactly one of product_id or new_product.")
        return self


class ItemPatch(BaseModel):
    quantity: Quantity


class RequestFields(BaseModel):
    req_description: Notes | None = None
    req_brand: _opt(100) = None
    req_url: Url | None = None
    req_estimated_price: Money | None = None
    req_notes: Notes | None = None


class RequestIn(RequestFields):
    req_name: text_field(150)
    quantity: Quantity
    vendor_id: int | None  # required; null = "not sure" -> triage list (FR-REQ-1)
    expect_cart_id: int | None = None


class Route(BaseModel):
    vendor_id: int | None  # null = back to the triage list (FR-REQ-10)


class RouteFromTriage(BaseModel):
    vendor_id: int


class RequestPatch(RequestFields, PatchModel):
    not_null = ("req_name", "quantity")
    req_name: text_field(150) | None = None
    quantity: Quantity | None = None


class NewProduct(ProductFields):
    vendor_id: int | None = None
    new_vendor: VendorIn | None = None

    @model_validator(mode="after")
    def _one_vendor(self):
        if (self.vendor_id is None) == (self.new_vendor is None):
            raise ValueError("Give exactly one of vendor_id or new_vendor.")
        return self


class Resolve(BaseModel):
    product_id: int | None = None
    new_product: NewProduct | None = None

    @model_validator(mode="after")
    def _one_product(self):
        if (self.product_id is None) == (self.new_product is None):
            raise ValueError("Give exactly one of product_id or new_product.")
        return self


class Reject(BaseModel):
    reason: text_field(500)


class VendorNoteIn(BaseModel):
    vendor_id: int
    vendor_order_ref: _opt(100) = None
    note: Notes | None = None


# --- outputs -------------------------------------------------------------------------


class ProductRef(BaseModel):
    id: int
    name: str
    price: Decimal


class RequestDetails(BaseModel):
    req_name: str
    req_description: str | None
    req_brand: str | None
    req_url: str | None
    req_vendor_id: int | None
    req_estimated_price: Decimal | None
    req_notes: str | None


class Item(BaseModel):
    id: int
    product: ProductRef
    quantity: int
    subtotal: Decimal
    owner: UserRef
    can_edit: bool
    added_at: datetime
    request: RequestDetails | None


class Request(RequestDetails):
    id: int
    quantity: int
    owner: UserRef
    can_edit: bool
    added_at: datetime
    detail_score: int


class VendorGroup(BaseModel):
    vendor: VendorRef
    subtotal: Decimal
    items: list[Item]


class Totals(BaseModel):
    items: int
    estimated_cost: Decimal


class CartRef(BaseModel):
    id: int
    title: str | None
    owner: UserRef


class Added(BaseModel):
    """POST /items: the line and the cart it was routed to."""

    cart: CartRef
    item: Item


class Requested(BaseModel):
    """POST /requests and routes: cart None means the triage list."""

    cart: CartRef | None
    request: Request


class CartView(BaseModel):
    id: int
    title: str | None
    target_date: date | None
    status: CartStatus
    owner: UserRef
    created_by: UserRef
    created_at: datetime
    ordered_by: UserRef | None
    ordered_at: datetime | None
    vendors: list[VendorGroup]
    pending_requests: list[Request]
    totals: Totals


class CartListItem(BaseModel):
    id: int
    title: str | None
    owner: UserRef
    status: CartStatus
    created_at: datetime
    ordered_at: datetime | None
    ordered_by: UserRef | None
    item_count: int
    total_cost: Decimal


class SummaryLine(BaseModel):
    product_id: int
    product_name: str
    quantity: int
    unit_price: Decimal
    subtotal: Decimal


class SummaryVendor(BaseModel):
    vendor: VendorRef
    subtotal: Decimal
    lines: list[SummaryLine]


class Summary(BaseModel):
    cart_id: int
    status: CartStatus
    ordered_at: datetime | None
    vendors: list[SummaryVendor]
    grand_total: Decimal


class VendorNote(BaseModel):
    id: int
    vendor_id: int
    vendor_order_ref: str | None
    note: str | None
    created_by: UserRef
    created_at: datetime


class HistoryCart(BaseModel):
    id: int
    title: str | None
    ordered_at: datetime


class HistoryRow(BaseModel):
    cart: HistoryCart
    product_name: str
    vendor_name: str
    quantity: int
    unit_price: Decimal
    subtotal: Decimal
