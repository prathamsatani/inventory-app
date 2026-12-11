from decimal import Decimal
from typing import Annotated, ClassVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from src.schemas import UserRef


def text_field(n: int):
    return Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=n)
    ]


# Quantized so responses echo the DB's numeric(10,2)/(10,3) form ("12.50").
Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=10, decimal_places=2),
    AfterValidator(lambda d: d.quantize(Decimal("0.01"))),
]
Weight = Annotated[
    Decimal,
    Field(ge=0, max_digits=10, decimal_places=3),
    AfterValidator(lambda d: d.quantize(Decimal("0.001"))),
]


def _http_url(v: str) -> str:
    # Rendered as <a href> in the UI: only web links, never javascript: etc.
    if not v.lower().startswith(("http://", "https://")):
        raise ValueError("must be an http:// or https:// URL")
    return v


Url = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=2048),
    AfterValidator(_http_url),
]
Notes = Annotated[str, StringConstraints(max_length=2000)]
Sku = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]


class PatchModel(BaseModel):
    """PATCH body: absent = unchanged; explicit null only allowed on nullable columns."""

    not_null: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="after")
    def _no_nulls(self):
        for f in self.not_null:
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} cannot be null")
        return self


class VendorIn(BaseModel):
    name: text_field(100)
    contact_email: EmailStr | None = Field(None, max_length=254)
    phone: Annotated[str, StringConstraints(max_length=20)] | None = None
    website: Url | None = None
    notes: Notes | None = None
    # Superadmins (vendor:assign) may name the owner; others own what they create.
    owner_id: int | None = None


class VendorPatch(PatchModel):
    not_null = ("name", "is_active")
    name: text_field(100) | None = None
    contact_email: EmailStr | None = Field(None, max_length=254)
    phone: Annotated[str, StringConstraints(max_length=20)] | None = None
    website: Url | None = None
    notes: Notes | None = None
    is_active: bool | None = None
    owner_id: int | None = None  # vendor:assign only; null = unowned


class VendorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    contact_email: str | None
    phone: str | None
    website: str | None
    notes: str | None
    is_active: bool
    owner: UserRef | None = None


class VendorRef(BaseModel):
    id: int
    name: str


class ProductFields(BaseModel):
    name: text_field(150)
    price: Money
    weight: Weight | None = None
    url: Url | None = None
    sku: Sku | None = None


class ProductIn(ProductFields):
    vendor_id: int


class ProductPatch(PatchModel):
    not_null = ("vendor_id", "name", "price", "is_active")
    vendor_id: int | None = None
    name: text_field(150) | None = None
    price: Money | None = None
    weight: Weight | None = None
    url: Url | None = None
    sku: Sku | None = None
    is_active: bool | None = None


class ProductCart(BaseModel):
    """The cart a product is routed to (FR-CAT-1): owner, title, open cart if any."""

    owner: UserRef
    title: str
    open_cart_id: int | None


class ProductOut(BaseModel):
    id: int
    name: str
    price: Decimal
    weight: Decimal | None
    url: str | None
    sku: str | None
    is_active: bool
    vendor: VendorRef
    cart: ProductCart | None = None  # where it goes when added; None = unowned


class ImportRow(ProductFields):
    """One CSV row; blank cells arrive as None."""

    vendor: text_field(100)


class ImportError_(BaseModel):
    row: int
    message: str


class ImportResult(BaseModel):
    created: int
    updated: int
    errors: list[ImportError_]
