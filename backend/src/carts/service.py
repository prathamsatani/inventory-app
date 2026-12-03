"""Cart domain logic (design 6.5, 6.6): views, ownership, requests, checkout, summary."""

from decimal import Decimal

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.audit.service import log
from src.auth.models import User
from src.auth.permissions import has_permission
from src.carts import schemas as s
from src.carts.models import Cart, CartItem, CartStatus, ItemStatus
from src.notifications.service import active_user_ids, notify
from src.products.models import Product, Vendor
from src.products.router import create_product, create_vendor
from src.products.schemas import ProductIn, VendorRef
from src.schemas import user_ref

CENT = Decimal("0.01")
REQ_OPTIONAL = (
    "req_description",
    "req_brand",
    "req_url",
    "req_preferred_vendor",
    "req_estimated_price",
    "req_notes",
)


def money(d: Decimal | None) -> Decimal:
    return (d or Decimal(0)).quantize(CENT)


def err(code: int, name: str, message: str) -> HTTPException:
    return HTTPException(code, {"code": name, "message": message})


def label(cart: Cart) -> str:
    return cart.title or f"Cart #{cart.id}"


def get_cart(db: Session, cart_id: int, lock: bool = False) -> Cart:
    q = select(Cart).where(Cart.id == cart_id).execution_options(populate_existing=True)
    cart = db.scalar(q.with_for_update() if lock else q)
    if cart is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cart not found.")
    return cart


def open_cart(db: Session, cart_id: int) -> Cart:
    """The cart, or 409 cart_closed. The DB trigger re-checks under lock (races)."""
    cart = get_cart(db, cart_id)
    if cart.status != CartStatus.open:
        raise err(409, "cart_closed", "This cart is no longer open for changes.")
    return cart


def get_line(db: Session, cart_id: int, item_id: int, pending: bool) -> CartItem:
    """A catalog line (pending=False) or a pending request (pending=True), else 404."""
    item = db.scalar(
        select(CartItem)
        .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
        .execution_options(populate_existing=True)
    )
    if item is None or (not pending and item.status == ItemStatus.pending):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found.")
    return item


# --- read models ---------------------------------------------------------------------


def _rows(db: Session, cart_id: int, item_id: int | None = None):
    """Items + live product/vendor + owner in one query (no N+1)."""
    q = (
        select(CartItem, Product, Vendor, User)
        .join(User, User.id == CartItem.user_id)
        .outerjoin(Product, Product.id == CartItem.product_id)
        .outerjoin(Vendor, Vendor.id == Product.vendor_id)
        .where(CartItem.cart_id == cart_id)
        .order_by(
            func.lower(
                func.coalesce(
                    CartItem.snap_product_name, Product.name, CartItem.req_name
                )
            ),
            CartItem.id,
        )
        .execution_options(populate_existing=True)
    )
    if item_id is not None:
        q = q.where(CartItem.id == item_id)
    return db.execute(q).all()


def _details(ci: CartItem) -> dict:
    return {"req_name": ci.req_name, **{f: getattr(ci, f) for f in REQ_OPTIONAL}}


def _item(cart: Cart, ci, p, v, owner, can_edit: bool) -> tuple[s.Item, VendorRef]:
    if cart.status == CartStatus.ordered:  # snapshot, immune to later catalog edits
        prod = s.ProductRef(
            id=ci.product_id, name=ci.snap_product_name, price=ci.snap_unit_price
        )
        vendor = VendorRef(id=ci.snap_vendor_id, name=ci.snap_vendor_name)
    else:
        prod = s.ProductRef(id=p.id, name=p.name, price=p.price)
        vendor = VendorRef(id=v.id, name=v.name)
    item = s.Item(
        id=ci.id,
        product=prod,
        quantity=ci.quantity,
        subtotal=money(prod.price * ci.quantity),
        owner=user_ref(owner),
        can_edit=can_edit,
        added_at=ci.added_at,
        request=s.RequestDetails(**_details(ci)) if ci.req_name else None,
    )
    return item, vendor


def _request(ci: CartItem, owner: User, can_edit: bool) -> s.Request:
    return s.Request(
        id=ci.id,
        quantity=ci.quantity,
        owner=user_ref(owner),
        can_edit=can_edit,
        added_at=ci.added_at,
        detail_score=sum(getattr(ci, f) not in (None, "") for f in REQ_OPTIONAL),
        **_details(ci),
    )


def _can_edit(cart: Cart, ci: CartItem, viewer: User, manage_any: bool) -> bool:
    if cart.status != CartStatus.open:
        return False
    if ci.status == ItemStatus.pending:  # requests: owner only (FR-REQ-6)
        return ci.user_id == viewer.id
    return ci.user_id == viewer.id or manage_any


def cart_view(db: Session, cart: Cart, viewer: User) -> s.CartView:
    manage_any = has_permission(viewer, "cart:manage_any")
    groups: dict[int, s.VendorGroup] = {}
    pending = []
    for ci, p, v, owner in _rows(db, cart.id):
        can_edit = _can_edit(cart, ci, viewer, manage_any)
        if ci.status == ItemStatus.pending:
            pending.append(_request(ci, owner, can_edit))
            continue
        item, vendor = _item(cart, ci, p, v, owner, can_edit)
        g = groups.setdefault(
            vendor.id, s.VendorGroup(vendor=vendor, subtotal=money(0), items=[])
        )
        g.items.append(item)
        g.subtotal += item.subtotal
    vendors = sorted(groups.values(), key=lambda g: g.vendor.name.lower())
    ordered_by = db.get(User, cart.ordered_by) if cart.ordered_by else None
    return s.CartView(
        id=cart.id,
        title=cart.title,
        target_date=cart.target_date,
        status=cart.status,
        created_by=user_ref(db.get(User, cart.created_by)),
        created_at=cart.created_at,
        ordered_by=user_ref(ordered_by) if ordered_by else None,
        ordered_at=cart.ordered_at,
        vendors=vendors,
        pending_requests=pending,
        totals=s.Totals(
            items=sum(i.quantity for g in vendors for i in g.items),
            estimated_cost=money(sum((g.subtotal for g in vendors), Decimal(0))),
        ),
    )


def item_out(db: Session, cart: Cart, item_id: int, viewer: User) -> s.Item:
    ((ci, p, v, owner),) = _rows(db, cart.id, item_id)
    manage_any = has_permission(viewer, "cart:manage_any")
    return _item(cart, ci, p, v, owner, _can_edit(cart, ci, viewer, manage_any))[0]


def request_out(db: Session, cart: Cart, item_id: int, viewer: User) -> s.Request:
    ((ci, _, _, owner),) = _rows(db, cart.id, item_id)
    return _request(ci, owner, _can_edit(cart, ci, viewer, False))


def summary(db: Session, cart: Cart) -> s.Summary:
    """Per vendor, quantities summed across users. Snapshot columns are only set on
    ordered carts, so coalesce(snapshot, live) gives snapshots there and live prices
    on the open cart."""
    pname = func.coalesce(CartItem.snap_product_name, Product.name)
    price = func.coalesce(CartItem.snap_unit_price, Product.price)
    vid = func.coalesce(CartItem.snap_vendor_id, Vendor.id)
    vname = func.coalesce(CartItem.snap_vendor_name, Vendor.name)
    rows = db.execute(
        select(
            CartItem.product_id, pname, price, vid, vname, func.sum(CartItem.quantity)
        )
        .join(Product, Product.id == CartItem.product_id)
        .join(Vendor, Vendor.id == Product.vendor_id)
        .where(CartItem.cart_id == cart.id, CartItem.status == ItemStatus.active)
        .group_by(CartItem.product_id, pname, price, vid, vname)
        .order_by(func.lower(pname))
    ).all()
    groups: dict[int, s.SummaryVendor] = {}
    for pid, name, unit, v_id, v_name, qty in rows:
        line = s.SummaryLine(
            product_id=pid,
            product_name=name,
            quantity=qty,
            unit_price=unit,
            subtotal=money(unit * qty),
        )
        g = groups.setdefault(
            v_id,
            s.SummaryVendor(
                vendor=VendorRef(id=v_id, name=v_name), subtotal=money(0), lines=[]
            ),
        )
        g.lines.append(line)
        g.subtotal += line.subtotal
    vendors = sorted(groups.values(), key=lambda g: g.vendor.name.lower())
    return s.Summary(
        cart_id=cart.id,
        status=cart.status,
        ordered_at=cart.ordered_at,
        vendors=vendors,
        grand_total=money(sum((g.subtotal for g in vendors), Decimal(0))),
    )


# --- writes (callers commit) ---------------------------------------------------------


def check_owner_or_manager(item: CartItem, user: User) -> bool:
    """403 unless owner or cart:manage_any. Returns True when acting on someone else's."""
    if item.user_id == user.id:
        return False
    if has_permission(user, "cart:manage_any"):
        return True
    raise HTTPException(
        status.HTTP_403_FORBIDDEN, "You can only change your own items."
    )


def _product_name(db: Session, item: CartItem) -> str:
    return db.get(Product, item.product_id).name


def change_quantity(
    db: Session, cart: Cart, item: CartItem, qty: int, user: User, request: Request
) -> None:
    by_admin = check_owner_or_manager(item, user)
    before = item.quantity
    item.quantity = qty  # one UPDATE statement; concurrent edits: last wins (NFR-REL-3)
    if by_admin and before != qty:
        name = _product_name(db, item)
        log(
            db,
            user.id,
            "item.changed_by_admin",
            "cart_item",
            item.id,
            before={"quantity": before},
            after={"quantity": qty},
            request=request,
        )
        notify(
            db,
            [item.user_id],
            "item.changed_by_admin",
            f"{user.fname} {user.lname} changed your {name} in {label(cart)} from {before} to {qty}.",
            "cart",
            cart.id,
            data={
                "by": f"{user.fname} {user.lname}",
                "product": name,
                "change": f"quantity {before} → {qty}",
                "cart": label(cart),
            },
        )


def remove_item(
    db: Session, cart: Cart, item: CartItem, user: User, request: Request
) -> None:
    by_admin = check_owner_or_manager(item, user)
    if by_admin:
        name = _product_name(db, item)
        log(
            db,
            user.id,
            "item.removed_by_admin",
            "cart_item",
            item.id,
            before={
                "product_id": item.product_id,
                "product_name": name,
                "quantity": item.quantity,
                "owner_id": item.user_id,
            },
            request=request,
        )
        notify(
            db,
            [item.user_id],
            "item.removed_by_admin",
            f"{user.fname} {user.lname} removed your {name} (x{item.quantity}) from {label(cart)}.",
            "cart",
            cart.id,
            data={
                "by": f"{user.fname} {user.lname}",
                "product": name,
                "change": "removed",
                "cart": label(cart),
            },
        )
    db.delete(item)


def _request_json(item: CartItem) -> dict:
    d = _details(item) | {
        "id": item.id,
        "cart_id": item.cart_id,
        "user_id": item.user_id,
        "quantity": item.quantity,
    }
    if d["req_estimated_price"] is not None:
        d["req_estimated_price"] = str(d["req_estimated_price"])
    return d


def requester_line(
    db: Session, cart_id: int, user_id: int, product_id: int
) -> CartItem | None:
    """The user's line for this product, locked so a merge can't lose an update."""
    return db.scalar(
        select(CartItem)
        .where(
            CartItem.cart_id == cart_id,
            CartItem.user_id == user_id,
            CartItem.product_id == product_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def resolve_request(
    db: Session,
    cart: Cart,
    item: CartItem,
    data: s.Resolve,
    user: User,
    request: Request,
) -> int:
    """Map a request to a catalog product (creating product/vendor if asked).
    Returns the id of the resulting active line (may be a pre-existing one)."""
    if data.product_id is not None:
        product = db.get(Product, data.product_id)
        if product is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
        if not (product.is_active and db.get(Vendor, product.vendor_id).is_active):
            raise err(422, "product_inactive", "This product is no longer available.")
    else:
        np = data.new_product
        vendor_id = np.vendor_id or create_vendor(db, np.new_vendor, user, request).id
        fields = np.model_dump(exclude={"vendor_id", "new_vendor"})
        product, _ = create_product(
            db, ProductIn(vendor_id=vendor_id, **fields), user, request
        )
    before = _request_json(item)
    existing = requester_line(db, cart.id, item.user_id, product.id)
    if existing is None:
        try:
            with db.begin_nested():
                item.product_id = product.id
                item.status = ItemStatus.active
                item.resolved_by = user.id
                item.resolved_at = func.now()
            line_id = item.id
        except IntegrityError as e:
            if getattr(e.orig, "pgcode", None) != "23505":
                raise
            # The requester added this product concurrently: merge into that line.
            existing = requester_line(db, cart.id, item.user_id, product.id)
    if existing is not None:
        existing.quantity += item.quantity
        db.delete(item)
        line_id = existing.id
    log(
        db,
        user.id,
        "request.resolved",
        "cart_item",
        line_id,
        before=before,
        after={
            "product_id": product.id,
            "product_name": product.name,
            "merged": existing is not None,
        },
        request=request,
    )
    notify(
        db,
        [item.user_id],
        "request.resolved",
        f'Your request "{item.req_name}" was added to {label(cart)} as {product.name}.',
        "cart",
        cart.id,
        data={
            "request": item.req_name,
            "product": product.name,
            "price": str(product.price),
            "cart": label(cart),
        },
    )
    return line_id


def reject_request(
    db: Session, cart: Cart, item: CartItem, reason: str, user: User, request: Request
) -> None:
    log(
        db,
        user.id,
        "request.rejected",
        "cart_item",
        item.id,
        before=_request_json(item),
        after={"reason": reason},
        request=request,
    )
    notify(
        db,
        [item.user_id],
        "request.rejected",
        f'Your request "{item.req_name}" in {label(cart)} was rejected: {reason}',
        "cart",
        cart.id,
        data={"request": item.req_name, "reason": reason, "cart": label(cart)},
    )
    db.delete(item)


def checkout(db: Session, cart_id: int, user: User, request: Request) -> s.Summary:
    """Design 6.5. The FOR UPDATE lock serialises with the cart_items trigger's FOR SHARE,
    so a concurrent item write is either in the snapshot or rejected with IA409."""
    cart = get_cart(db, cart_id, lock=True)
    if cart.status == CartStatus.ordered:
        return summary(db, cart)  # idempotent retry
    if cart.status == CartStatus.cancelled:
        raise err(409, "cart_closed", "This cart was cancelled.")
    counts = dict(
        db.execute(
            select(CartItem.status, func.count())
            .where(CartItem.cart_id == cart.id)
            .group_by(CartItem.status)
        ).all()
    )
    if counts.get(ItemStatus.pending):
        raise err(
            409,
            "requests_pending",
            "Resolve or reject every item request before checkout.",
        )
    if not counts.get(ItemStatus.active):
        raise err(409, "cart_empty", "The cart has no items.")
    # Snapshot in one statement while the cart is still open (the guard allows it).
    db.execute(
        update(CartItem)
        .where(
            CartItem.cart_id == cart.id,
            CartItem.product_id == Product.id,
            Product.vendor_id == Vendor.id,
        )
        .values(
            snap_unit_price=Product.price,
            snap_product_name=Product.name,
            snap_vendor_id=Vendor.id,
            snap_vendor_name=Vendor.name,
        )
        .execution_options(synchronize_session=False)
    )
    cart.status = CartStatus.ordered
    cart.ordered_by = user.id
    cart.ordered_at = func.now()
    log(db, user.id, "cart.checkout", "cart", cart.id, request=request)
    total = db.scalar(
        select(
            func.coalesce(func.sum(CartItem.quantity * CartItem.snap_unit_price), 0)
        ).where(CartItem.cart_id == cart.id, CartItem.status == ItemStatus.active)
    )
    notify(
        db,
        active_user_ids(db),
        "cart.checked_out",
        f"{label(cart)} was checked out by {user.fname} {user.lname}.",
        "cart",
        cart.id,
        data={
            "cart": label(cart),
            "by": f"{user.fname} {user.lname}",
            "total": str(total),
        },
    )
    db.commit()
    return summary(db, cart)
