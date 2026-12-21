import csv
import io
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

from src.audit.service import log
from src.auth.dependencies import current_user, get_db, require
from src.auth.models import User
from src.auth.permissions import has_permission
from src.carts.models import CartItem
from src.db import MAX_TRANSACTION, Session, UniqueViolation
from src.products import ownership as own
from src.products.models import Product, Vendor
from src.products.schemas import (
    ImportResult,
    ImportRow,
    ProductCart,
    ProductIn,
    ProductOut,
    ProductPatch,
    VendorIn,
    VendorOut,
    VendorPatch,
    VendorRef,
)
from src.schemas import Page, user_ref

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
catalog_read = require("catalog:read")
cart_create = require("cart:create")


def paginate(rows: list, limit: int, offset: int):
    """(page, total) for the `{items, total}` list convention."""
    return rows[offset : offset + limit], len(rows)


def commit_or_409(db: Session, message: str) -> None:
    """Commit; a unique-marker clash (a race the pre-check missed) becomes 409."""
    try:
        db.commit()
    except UniqueViolation:
        raise HTTPException(status.HTTP_409_CONFLICT, message) from None


def _vendor_taken(db: Session, name: str, vendor_id: int | None = None) -> bool:
    return any(
        v.name.lower() == name.lower() and v.id != vendor_id for v in db.all(Vendor)
    )


def _product_taken(db: Session, p: Product) -> bool:
    return any(
        o.vendor_id == p.vendor_id and o.name.lower() == p.name.lower() and o is not p
        for o in db.all(Product)
    )


def product_out(p: Product, v: Vendor, carts: dict | None = None) -> ProductOut:
    """`carts` (own.owner_carts) adds where the product goes; omitted in audit rows."""
    cart = (carts or {}).get(v.owner_id)
    return ProductOut(
        id=p.id,
        name=p.name,
        price=p.price,
        weight=p.weight,
        url=p.url,
        sku=p.sku,
        is_active=p.is_active,
        vendor=VendorRef(id=v.id, name=v.name),
        cart=ProductCart(**cart) if cart else None,
    )


def vendor_out(db: Session, v: Vendor) -> VendorOut:
    owner = db.get(User, v.owner_id) if v.owner_id else None
    out = VendorOut.model_validate(v)
    out.owner = user_ref(owner) if owner else None
    return out


def _sees_unowned(user: User) -> bool:
    """Members never see unowned vendors or their products (FR-OWN-7)."""
    return has_permission(user, "catalog:manage")


def _check_owner(db: Session, owner_id: int | None) -> None:
    if owner_id is None:
        return
    owner = db.get(User, owner_id)
    if owner is None or not own.can_own(owner):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"code": "invalid_owner", "message": "That user cannot own vendors."},
        )


def _vendor_json(v: Vendor) -> dict:
    return VendorOut.model_validate(v).model_dump(mode="json")


def _get_vendor(db: Session, vendor_id: int) -> Vendor:
    vendor = db.get(Vendor, vendor_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vendor not found.")
    return vendor


def create_vendor(
    db: Session, data: VendorIn, actor: User, request: Request, owner_id: int | None
) -> Vendor:
    """`owner_id` is decided by the caller (FR-OWN-5); unowned alerts Superadmins."""
    if _vendor_taken(db, data.name):
        raise HTTPException(status.HTTP_409_CONFLICT, VENDOR_TAKEN)
    vendor = db.add(Vendor(**data.model_dump(exclude={"owner_id"}), owner_id=owner_id))
    if owner_id is None:
        own.notify_unowned(db, vendor, "created without an owner")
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
    if _product_taken(db, product):
        raise HTTPException(status.HTTP_409_CONFLICT, PRODUCT_TAKEN)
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


@router.get("/vendors", response_model=Page[VendorOut])
def list_vendors(
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(catalog_read),
    db: Session = Depends(get_db),
):
    unowned = _sees_unowned(user)
    vendors = sorted(
        (
            v
            for v in db.all(Vendor)
            if (include_inactive or v.is_active) and (unowned or v.owner_id)
        ),
        key=lambda v: v.name.lower(),
    )
    items, total = paginate(vendors, limit, offset)
    return {"items": [vendor_out(db, v) for v in items], "total": total}


@router.post("/vendors", response_model=VendorOut, status_code=status.HTTP_201_CREATED)
def post_vendor(
    data: VendorIn,
    request: Request,
    user: User = Depends(catalog_manage_or_request_resolve),
    db: Session = Depends(get_db),
):
    if data.owner_id is not None and not has_permission(user, "vendor:assign"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Missing permission: vendor:assign"
        )
    _check_owner(db, data.owner_id)
    vendor = create_vendor(
        db, data, user, request, own.default_owner(user, data.owner_id)
    )
    commit_or_409(db, VENDOR_TAKEN)
    return vendor_out(db, vendor)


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
    changes = data.model_dump(exclude_unset=True)
    if "name" in changes and _vendor_taken(db, changes["name"], vendor.id):
        raise HTTPException(status.HTTP_409_CONFLICT, VENDOR_TAKEN)
    if "owner_id" in changes:  # FR-ADM-10
        if not has_permission(user, "vendor:assign"):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Missing permission: vendor:assign"
            )
        owner_id = changes.pop("owner_id")
        _check_owner(db, owner_id)
        own.set_owner(
            db,
            vendor,
            owner_id,
            user,
            request,
            "vendor.owner_changed",
            f"made unowned by {user.fname} {user.lname}",
        )
    for k, v in changes.items():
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
    commit_or_409(db, VENDOR_TAKEN)
    return vendor_out(db, vendor)


@router.post("/vendors/{vendor_id}/claim", response_model=VendorOut)
def claim_vendor(
    vendor_id: int,
    request: Request,
    user: User = Depends(cart_create),
    db: Session = Depends(get_db),
):
    """Take an unowned vendor (FR-OWN-3)."""
    vendor = _get_vendor(db, vendor_id)
    if vendor.owner_id == user.id:
        return vendor_out(db, vendor)
    if vendor.owner_id is not None or not vendor.is_active:
        raise own.err(
            409, "vendor_owned", "That vendor already has an owner or is inactive."
        )
    own.set_owner(db, vendor, user.id, user, request, "vendor.claimed", "")
    db.commit()  # conditional on the vendor's _v: a concurrent claim fails
    return vendor_out(db, vendor)


@router.post("/vendors/{vendor_id}/release", response_model=VendorOut)
def release_vendor(
    vendor_id: int,
    request: Request,
    user: User = Depends(cart_create),
    db: Session = Depends(get_db),
):
    """Give up one's own vendor (FR-OWN-3); refused while it is in one's open cart."""
    vendor = _get_vendor(db, vendor_id)
    if vendor.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not own this vendor.")
    own.set_owner(
        db,
        vendor,
        None,
        user,
        request,
        "vendor.released",
        f"released by {user.fname} {user.lname}",
    )
    db.commit()
    return vendor_out(db, vendor)


# --- products ------------------------------------------------------------------------


@router.get("/products", response_model=Page[ProductOut])
def list_products(
    q: str | None = None,
    vendor_id: int | None = None,
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(catalog_read),
    db: Session = Depends(get_db),
):
    unowned = _sees_unowned(user)
    vendors = {v.id: v for v in db.all(Vendor) if unowned or v.owner_id}
    needle = q.casefold() if q else None
    rows = sorted(
        (
            (p, vendors[p.vendor_id])
            for p in db.all(Product)
            if p.vendor_id in vendors
            and (not needle or needle in p.name.casefold())
            and (vendor_id is None or p.vendor_id == vendor_id)
            and (include_inactive or (p.is_active and vendors[p.vendor_id].is_active))
        ),
        key=lambda pv: (pv[0].name.lower(), pv[0].id),
    )
    page, total = paginate(rows, limit, offset)
    carts = own.owner_carts(db)
    return {"items": [product_out(p, v, carts) for p, v in page], "total": total}


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(
    product_id: int,
    user: User = Depends(catalog_read),
    db: Session = Depends(get_db),
):
    """One product, including inactive ones (is_active says so): the bot uses it for
    confirmation previews (FR-BOT-3). `cart` says where it goes (FR-CART-13)."""
    product = db.get(Product, product_id)
    vendor = product and _get_vendor(db, product.vendor_id)
    if product is None or (vendor.owner_id is None and not _sees_unowned(user)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
    return product_out(product, vendor, own.owner_carts(db))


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
    commit_or_409(db, PRODUCT_TAKEN)
    return product_out(product, vendor, own.owner_carts(db))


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
    if vendor.id != product.vendor_id:  # FR-OWN-9, as in own.set_owner
        old = _get_vendor(db, product.vendor_id)
        cart = own.open_cart_of(db, old.owner_id) if old.owner_id else None
        if cart and any(i.product_id == product.id for i in db.all(CartItem, cart.id)):
            raise own.err(
                409,
                "product_in_open_cart",
                f"{product.name} is in an open cart; move it once that cart is "
                "checked out.",
            )
        db.lock(old)  # an add routed by the old vendor fails, retries, re-routes
        if cart:
            db.lock(cart)  # an add committing first makes this commit fail
    for k, v in changes.items():
        setattr(product, k, v)
    if _product_taken(db, product):
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, PRODUCT_TAKEN)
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
    commit_or_409(db, PRODUCT_TAKEN)
    return product_out(product, vendor, own.owner_carts(db))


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
    Writes commit in batches (a transaction holds at most 100), so a failure part
    way leaves the earlier batches applied; importing the file again is safe.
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
    vendors = {v.name.lower(): v for v in db.all(Vendor)}
    products = {(p.vendor_id, p.name.lower()): p for p in db.all(Product)}
    pending = 0  # writes since the last commit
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
            owner_id = own.default_owner(user, None)  # FR-OWN-5
            vendor = vendors[row.vendor.lower()] = db.add(
                Vendor(name=row.vendor, owner_id=owner_id)
            )
            if owner_id is None:
                own.notify_unowned(db, vendor, "created by a CSV import")
                pending += 3  # ponytail: assumes <= 3 Superadmins to notify
            vendors_created += 1
            pending += 2  # item + unique marker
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
            pending += 2
        else:
            for k, v in fields.items():
                if v is not None:
                    setattr(product, k, v)
            updated += 1
            pending += 1
        # Worst row: 4 writes + 3 notifications; leave room for it and the audit row.
        if pending >= MAX_TRANSACTION - 10:
            db.commit()
            pending = 0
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
