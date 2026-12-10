from dataclasses import field
from datetime import datetime
from decimal import Decimal

from src.db import Model, entity, now


@entity
class Vendor(Model):
    pk = "VENDOR"
    unique = {"uq_vendors_name_lower": lambda v: v.name.lower()}  # noqa: RUF012
    id: int | None = None
    name: str
    contact_email: str | None = None
    phone: str | None = None
    website: str | None = None
    notes: str | None = None
    # Deactivate, never delete: archived cart items reference vendors.
    is_active: bool = True
    created_at: datetime = field(default_factory=now)


@entity
class Product(Model):
    pk = "PRODUCT"
    unique = {  # noqa: RUF012
        "uq_products_vendor_name_lower": lambda p: f"{p.vendor_id}#{p.name.lower()}"
    }
    id: int | None = None
    vendor_id: int
    name: str
    price: Decimal  # >= 0, checked by the schemas
    weight: Decimal | None = None  # optional by decision
    url: str | None = None
    sku: str | None = None
    is_active: bool = True
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)
