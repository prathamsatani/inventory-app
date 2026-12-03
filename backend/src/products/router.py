import csv
import io
from contextlib import contextmanager
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.audit.service import log
from src.auth.dependencies import current_user, get_db, require
from src.auth.models import User
from src.auth.permissions import has_permission
from src.products.models import Product, Vendor
from src.products.schemas import (
    ImportResult,
    ImportRow,
    ProductIn,
    ProductOut,
    ProductPatch,
    VendorIn,
    VendorOut,
    VendorPatch,
    VendorRef,
)
from src.schemas import Page

router = APIRouter(tags=["products"])

VENDOR_TAKEN = "A vendor with this name already exists."
PRODUCT_TAKEN = "This vendor already has a product with this name."


# --- helpers shared with src.carts -------------------------------------------------


def require_any(*permissions: str):
    """Like require(), but any one of `permissions` is enough."""

    def dep(user: User = Depends(current_user)) -> User:
        if not any(has_permission(user, p) for p in permissions):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Missing permission: {' or '.join(permissions)}",
            )
        return user

    return dep


catalog_manage_or_request_resolve = require_any("catalog:manage", "request:resolve")
catalog_manage = require("catalog:manage")


def paginate(db: Session, q: Select, limit: int, offset: int):
    """(rows, total) for the `{items, total}` list convention."""
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    return db.execute(q.limit(limit).offset(offset)).all(), total


@contextmanager
def unique_or_409(db: Session, message: str):
    """Run writes in a savepoint; a unique-index violation becomes 409 `conflict`."""
    try:
        with db.begin_nested():
            yield
    except IntegrityError as e:
        if getattr(e.orig, "pgcode", None) != "23505":
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, message) from None


def product_out(p: Product, v: Vendor) -> ProductOut:
    return ProductOut(
        id=p.id,
        name=p.name,
        price=p.price,
        weight=p.weight,
        url=p.url,
        sku=p.sku,
        is_active=p.is_active,
        vendor=VendorRef(id=v.id, name=v.name),
    )


def _vendor_json(v: Vendor) -> dict:
    return VendorOut.model_validate(v).model_dump(mode="json")


def _get_vendor(db: Session, vendor_id: int) -> Vendor:
    vendor = db.get(Vendor, vendor_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vendor not found.")
    return vendor


def create_vendor(db: Session, data: VendorIn, actor: User, request: Request) -> Vendor:
    vendor = Vendor(**data.model_dump())
    with unique_or_409(db, VENDOR_TAKEN):
        db.add(vendor)
    log(
        db,
        actor.id,
        "catalog.vendor_created",
        "vendor",
        vendor.id,
        after=_vendor_json(vendor),
        request=request,
    )
    return vendor


def create_product(
    db: Session, data: ProductIn, actor: User, request: Request
) -> tuple[Product, Vendor]:
    vendor = _get_vendor(db, data.vendor_id)
    # Also covers resolve-with-new-product: an inactive vendor must not reach checkout.
    if not vendor.is_active:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"code": "vendor_inactive", "message": "That vendor is inactive."},
        )
    product = Product(**data.model_dump())
    with unique_or_409(db, PRODUCT_TAKEN):
        db.add(product)
    log(
        db,
        actor.id,
        "catalog.product_created",
        "product",
        product.id,
        after=product_out(product, vendor).model_dump(mode="json"),
        request=request,
    )
    return product, vendor


# --- vendors -------------------------------------------------------------------------


@router.get(
    "/vendors",
    response_model=Page[VendorOut],
    dependencies=[Depends(require("catalog:read"))],
)
def list_vendors(
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    q = select(Vendor).order_by(func.lower(Vendor.name))
    if not include_inactive:
        q = q.where(Vendor.is_active)
    rows, total = paginate(db, q, limit, offset)
    return {"items": [r[0] for r in rows], "total": total}


@router.post("/vendors", response_model=VendorOut, status_code=status.HTTP_201_CREATED)
def post_vendor(
    data: VendorIn,
    request: Request,
    user: User = Depends(catalog_manage_or_request_resolve),
    db: Session = Depends(get_db),
):
    vendor = create_vendor(db, data, user, request)
    db.commit()
    return vendor


@router.patch("/vendors/{vendor_id}", response_model=VendorOut)
def patch_vendor(
    vendor_id: int,
    data: VendorPatch,
    request: Request,
    user: User = Depends(catalog_manage),
    db: Session = Depends(get_db),
):
    vendor = _get_vendor(db, vendor_id)
    before = _vendor_json(vendor)
    with unique_or_409(db, VENDOR_TAKEN):
        for k, v in data.model_dump(exclude_unset=True).items():
            setattr(vendor, k, v)
    log(
        db,
        user.id,
        "catalog.vendor_updated",
        "vendor",
        vendor.id,
        before=before,
        after=_vendor_json(vendor),
        request=request,
    )
    db.commit()
    return vendor


# --- products ------------------------------------------------------------------------


@router.get(
    "/products",
    response_model=Page[ProductOut],
    dependencies=[Depends(require("catalog:read"))],
)
def list_products(
    q: str | None = None,
    vendor_id: int | None = None,
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Product, Vendor)
        .join(Vendor, Vendor.id == Product.vendor_id)
        .order_by(func.lower(Product.name), Product.id)
    )
    if q:
        stmt = stmt.where(Product.name.icontains(q, autoescape=True))
    if vendor_id is not None:
        stmt = stmt.where(Product.vendor_id == vendor_id)
    if not include_inactive:
        stmt = stmt.where(Product.is_active, Vendor.is_active)
    rows, total = paginate(db, stmt, limit, offset)
    return {"items": [product_out(p, v) for p, v in rows], "total": total}


@router.get(
    "/products/{product_id}",
    response_model=ProductOut,
    dependencies=[Depends(require("catalog:read"))],
)
def get_product(product_id: int, db: Session = Depends(get_db)):
    """One product, including inactive ones (is_active says so): the bot uses it for
    confirmation previews (FR-BOT-3)."""
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
    return product_out(product, _get_vendor(db, product.vendor_id))


@router.post(
    "/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED
)
def post_product(
    data: ProductIn,
    request: Request,
    user: User = Depends(catalog_manage_or_request_resolve),
    db: Session = Depends(get_db),
):
    product, vendor = create_product(db, data, user, request)
    db.commit()
    return product_out(product, vendor)


@router.patch("/products/{product_id}", response_model=ProductOut)
def patch_product(
    product_id: int,
    data: ProductPatch,
    request: Request,
    user: User = Depends(catalog_manage),
    db: Session = Depends(get_db),
):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
    before = product_out(product, _get_vendor(db, product.vendor_id)).model_dump(
        mode="json"
    )
    changes = data.model_dump(exclude_unset=True)
    vendor = _get_vendor(db, changes.get("vendor_id", product.vendor_id))
    if "vendor_id" in changes and not vendor.is_active:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"code": "vendor_inactive", "message": "That vendor is inactive."},
        )
    with unique_or_409(db, PRODUCT_TAKEN):
        for k, v in changes.items():
            setattr(product, k, v)
    after = product_out(product, vendor)
    log(
        db,
        user.id,
        "catalog.product_updated",
        "product",
        product.id,
        before=before,
        after=after.model_dump(mode="json"),
        request=request,
    )
    db.commit()
    return after


IMPORT_FIELDS = ("name", "vendor", "price", "weight", "url", "sku")


@router.post("/products/import", response_model=ImportResult)
def import_products(
    request: Request,
    file: Annotated[UploadFile, File()],
    user: User = Depends(catalog_manage),
    db: Session = Depends(get_db),
):
    """Create unknown vendors; update products matched by (vendor, lower(name)).

    Valid rows are applied, invalid rows are reported (row = CSV line, header is 1).
    Blank optional cells leave an existing product's value unchanged.
    """
    try:
        text = file.file.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "File must be UTF-8 CSV."
        ) from None
    reader = csv.DictReader(io.StringIO(text))
    header = {(h or "").strip().lower() for h in reader.fieldnames or ()}
    if not {"name", "vendor", "price"} <= header:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "CSV header must include name, vendor, price (optional: weight, url, sku).",
        )
    reader.fieldnames = [(h or "").strip().lower() for h in reader.fieldnames]

    # ponytail: whole catalog in memory; fine for thousands of products.
    vendors = {v.name.lower(): v for v in db.scalars(select(Vendor))}
    products = {(p.vendor_id, p.name.lower()): p for p in db.scalars(select(Product))}
    created = updated = vendors_created = 0
    errors = []
    for line, raw in enumerate(reader, start=2):
        cells = {f: (raw.get(f) or "").strip() or None for f in IMPORT_FIELDS}
        try:
            row = ImportRow.model_validate(cells)
        except ValidationError as e:
            err = e.errors()[0]
            field = ".".join(map(str, err["loc"]))
            errors.append({"row": line, "message": f"{field}: {err['msg']}"})
            continue
        vendor = vendors.get(row.vendor.lower())
        if vendor is None:
            vendor = vendors[row.vendor.lower()] = Vendor(name=row.vendor)
            db.add(vendor)
            db.flush()
            vendors_created += 1
        elif not vendor.is_active:
            errors.append({"row": line, "message": "vendor: vendor is inactive"})
            continue
        fields = row.model_dump(exclude={"vendor"})
        product = products.get((vendor.id, row.name.lower()))
        if product is None:
            product = products[(vendor.id, row.name.lower())] = Product(
                vendor_id=vendor.id, **fields
            )
            db.add(product)
            created += 1
        else:
            for k, v in fields.items():
                if v is not None:
                    setattr(product, k, v)
            updated += 1
    summary = {"created": created, "updated": updated, "errors": errors}
    log(
        db,
        user.id,
        "catalog.import",
        "product",
        None,
        after={**summary, "errors": len(errors), "vendors_created": vendors_created},
        request=request,
    )
    db.commit()
    return summary
