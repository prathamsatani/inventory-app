"""Cart domain logic (design 6.5, 6.6): views, ownership, requests, checkout, summary."""

from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException, Request, status

from src.audit.service import log
from src.auth.models import User
from src.auth.permissions import has_permission
from src.carts import schemas as s
from src.carts.models import (
    Cart,
    CartItem,
    CartStatus,
    ItemStatus,
    TriageRequest,
    TriageStatus,
)
from src.db import Conflict, Session, now
from src.notifications.service import notify, user_ids_with_permission
from src.products import ownership as own
from src.products.models import Product, Vendor
from src.products.router import create_product, create_vendor
from src.products.schemas import ProductIn, VendorRef
from src.schemas import user_ref

CENT = Decimal("0.01")
REQ_OPTIONAL = (
    "req_description",
    "req_brand",
    "req_url",
    "req_estimated_price",
    "req_notes",
)


def money(d: Decimal | None) -> Decimal:
    return (d or Decimal(0)).quantize(CENT)


def err(code: int, name: str, message: str) -> HTTPException:
    return HTTPException(code, {"code": name, "message": message})


def label(cart: Cart) -> str:
    return cart.title or f"Cart #{cart.id}"


def can_run(user: User, cart: Cart) -> bool:
    """FR-OWN-12: cart-scoped Admin actions need the cart's owner or cart:manage_all."""
    return cart.owner_id == user.id or has_permission(user, "cart:manage_all")


def require_run(user: User, cart: Cart) -> None:
    if not can_run(user, cart):
        raise err(403, "not_cart_owner", "Only this cart's owner can do that.")


def cart_ref(db: Session, cart: Cart) -> s.CartRef:
    return s.CartRef(
        id=cart.id, title=cart.title, owner=user_ref(db.get(User, cart.owner_id))
    )


def get_cart(db: Session, cart_id: int) -> Cart:
    cart = db.get(Cart, cart_id)
    if cart is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cart not found.")
    return cart


def open_cart(db: Session, cart_id: int) -> Cart:
    """The cart, or 409 cart_closed. Line writes re-check it on commit (races)."""
    cart = get_cart(db, cart_id)
    if cart.status != CartStatus.open:
        raise err(409, "cart_closed", "This cart is no longer open for changes.")
    return cart


def get_line(db: Session, cart_id: int, item_id: int, pending: bool) -> CartItem:
    """A catalog line (pending=False) or a pending request (pending=True), else 404."""
    item = db.get(CartItem, item_id, cart_id)
    if item is None or (not pending and item.status == ItemStatus.pending):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found.")
    return item


# --- read models ---------------------------------------------------------------------


def catalog(db: Session) -> tuple[dict[int, Product], dict[int, Vendor]]:
    """Every product and vendor by id: two Queries instead of one get per line."""
    return {p.id: p for p in db.all(Product)}, {v.id: v for v in db.all(Vendor)}


def _rows(db: Session, cart_id: int, item_id: int | None = None):
    """(line, live product, its vendor, owner), ordered by name then id."""
    products, vendors = catalog(db)
    users = {u.id: u for u in db.all(User)}
    rows = []
    for ci in db.all(CartItem, cart_id):
        if item_id is not None and ci.id != item_id:
            continue
        p = products.get(ci.product_id)
        rows.append((ci, p, vendors.get(p.vendor_id) if p else None, users[ci.user_id]))
    return sorted(
        rows,
        key=lambda r: (
            (
                r[0].snap_product_name or (r[1].name if r[1] else None) or r[0].req_name
            ).lower(),
            r[0].id,
        ),
    )


def _details(ci: CartItem | TriageRequest) -> dict:
    return {
        "req_name": ci.req_name,
        "req_vendor_id": getattr(ci, "req_vendor_id", None),
        **{f: getattr(ci, f) for f in REQ_OPTIONAL},
    }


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


def _request(ci: CartItem | TriageRequest, owner: User, can_edit: bool) -> s.Request:
    return s.Request(
        id=ci.id,
        quantity=ci.quantity,
        owner=user_ref(owner),
        can_edit=can_edit,
        added_at=getattr(ci, "added_at", None) or ci.created_at,
        detail_score=sum(getattr(ci, f) not in (None, "") for f in REQ_OPTIONAL),
        **_details(ci),
    )


def _can_edit(cart: Cart, ci: CartItem, viewer: User, manage_any: bool) -> bool:
    if cart.status != CartStatus.open:
        return False
    if ci.status == ItemStatus.pending:  # requests: owner only (FR-REQ-6)
        return ci.user_id == viewer.id
    return ci.user_id == viewer.id or manage_any


def _manages(viewer: User, cart: Cart) -> bool:
    """May change others' lines in this cart (FR-CART-7)."""
    return has_permission(viewer, "cart:manage_any") and can_run(viewer, cart)


def cart_view(db: Session, cart: Cart, viewer: User) -> s.CartView:
    manage_any = _manages(viewer, cart)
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
        owner=user_ref(db.get(User, cart.owner_id)),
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
    manage_any = _manages(viewer, cart)
    return _item(cart, ci, p, v, owner, _can_edit(cart, ci, viewer, manage_any))[0]


def request_out(db: Session, cart: Cart, item_id: int, viewer: User) -> s.Request:
    ((ci, _, _, owner),) = _rows(db, cart.id, item_id)
    return _request(ci, owner, _can_edit(cart, ci, viewer, False))


def summary(db: Session, cart: Cart) -> s.Summary:
    """Per vendor, quantities summed across users. Snapshot columns are only set on
    ordered carts, so coalesce(snapshot, live) gives snapshots there and live prices
    on the open cart."""
    products, vendors_by_id = catalog(db)
    sums: dict[tuple, int] = {}
    for ci in db.all(CartItem, cart.id):
        if ci.status != ItemStatus.active:
            continue
        p = products[ci.product_id]
        v = vendors_by_id[p.vendor_id]
        key = (
            ci.product_id,
            ci.snap_product_name or p.name,
            ci.snap_unit_price if ci.snap_unit_price is not None else p.price,
            ci.snap_vendor_id or v.id,
            ci.snap_vendor_name or v.name,
        )
        sums[key] = sums.get(key, 0) + ci.quantity
    rows = sorted(((*k, q) for k, q in sums.items()), key=lambda r: r[1].lower())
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


def check_owner_or_manager(item: CartItem, user: User, cart: Cart) -> bool:
    """403 unless the line's owner, or cart:manage_any in a cart the user runs.
    Returns True when acting on someone else's."""
    if item.user_id == user.id:
        return False
    if _manages(user, cart):
        return True
    raise HTTPException(
        status.HTTP_403_FORBIDDEN, "You can only change your own items."
    )


def _product_name(db: Session, item: CartItem) -> str:
    return db.get(Product, item.product_id).name


def change_quantity(
    db: Session, cart: Cart, item: CartItem, qty: int, user: User, request: Request
) -> None:
    by_admin = check_owner_or_manager(item, user, cart)
    before = item.quantity
    item.quantity = qty  # one UPDATE statement; concurrent edits: last wins (NFR-REL-3)
    if by_admin and before != qty:  # silent for the member; audited only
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


def remove_item(
    db: Session, cart: Cart, item: CartItem, user: User, request: Request
) -> None:
    by_admin = check_owner_or_manager(item, user, cart)
    if by_admin:  # silent for the member; audited only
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
    db.delete(item)


def find_or_create_product(
    db: Session, data: s.NewItem, user: User, request: Request
) -> Product:
    """The vendor's product of that name (case ignored), else a new one made for
    the member: their add needs no catalog:manage and no Admin approval."""
    name = data.product_name()
    found = next(
        (
            p
            for p in db.all(Product)
            if p.vendor_id == data.vendor_id and p.name.casefold() == name.casefold()
        ),
        None,
    )
    if found is not None:
        if not found.is_active:  # the name is taken, so no new product either
            raise err(
                422,
                "product_inactive",
                f"{found.name} is no longer available from this shop.",
            )
        return found
    vendor = db.get(Vendor, data.vendor_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vendor not found.")
    if vendor.is_active:
        route(db, vendor)  # before creating: _unowned commits the session
    fields = ProductIn(
        vendor_id=data.vendor_id, name=name, price=data.price, url=data.url
    )
    return create_product(db, fields, user, request)[0]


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
    """The user's line for this product (unique per cart, user, product)."""
    return next(
        (
            i
            for i in db.all(CartItem, cart_id)
            if i.user_id == user_id and i.product_id == product_id
        ),
        None,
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
    Returns the id of the resulting active line (may be a pre-existing one).
    If the requester adds the same product meanwhile, the commit fails on the line's
    unique marker; the router retries and this then merges."""
    if data.product_id is not None:
        product = db.get(Product, data.product_id)
        if product is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
        if not (product.is_active and db.get(Vendor, product.vendor_id).is_active):
            raise err(422, "product_inactive", "This product is no longer available.")
    else:
        np = data.new_product
        if np.vendor_id is not None:
            vendor_id = np.vendor_id
        else:  # FR-OWN-5: a vendor made while resolving belongs to the cart's owner
            vendor_id = create_vendor(
                db, np.new_vendor, user, request, owner_id=cart.owner_id
            ).id
        fields = np.model_dump(exclude={"vendor_id", "new_vendor"})
        product, _ = create_product(
            db, ProductIn(vendor_id=vendor_id, **fields), user, request
        )
    vendor = db.get(Vendor, product.vendor_id)
    if vendor.owner_id != cart.owner_id:  # FR-OWN-9 / FR-REQ-3
        db.rollback()
        raise err(
            422,
            "wrong_owner",
            f"{vendor.name} is not one of this cart's vendors. Move the request to "
            "its cart instead.",
        )
    db.check(vendor)
    before = _request_json(item)
    existing = requester_line(db, cart.id, item.user_id, product.id)
    if existing is None:
        item.product_id = product.id
        item.status = ItemStatus.active
        item.resolved_by = user.id
        item.resolved_at = now()
        line_id = item.id
    else:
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
    """Design 6.5. The commit is conditional on the cart's _v, which every line write
    bumps: a line added after we read the lines makes it fail, and the retry
    snapshots it too. A line write after the commit fails on status (cart_closed)."""
    try:
        return _checkout(db, cart_id, user, request)
    except Conflict:
        return _checkout(db, cart_id, user, request)


def _checkout(db: Session, cart_id: int, user: User, request: Request) -> s.Summary:
    cart = get_cart(db, cart_id)
    require_run(user, cart)
    if cart.status == CartStatus.ordered:
        return summary(db, cart)  # idempotent retry
    if cart.status == CartStatus.cancelled:
        raise err(409, "cart_closed", "This cart was cancelled.")
    lines = db.all(CartItem, cart.id)
    if any(i.status == ItemStatus.pending for i in lines):
        raise err(
            409,
            "requests_pending",
            "Resolve or reject every item request before checkout.",
        )
    if not lines:
        raise err(409, "cart_empty", "The cart has no items.")
    # ponytail: lines + cart + audit in one transaction (at most 100 writes); split
    # the snapshot into batches if a cart ever holds more than ~95 lines.
    products, vendors = catalog(db)
    for i in lines:
        p = products[i.product_id]
        v = vendors[p.vendor_id]
        i.snap_unit_price, i.snap_product_name = p.price, p.name
        i.snap_vendor_id, i.snap_vendor_name = v.id, v.name
    cart.status = CartStatus.ordered
    cart.ordered_by = user.id
    cart.ordered_at = now()
    log(db, user.id, "cart.checkout", "cart", cart.id, request=request)
    db.commit()
    # FR-NOT-1 suspended in 0.3: no household-wide "checked out" notification.
    return summary(db, cart)


# --- routing and triage (SRS 3.13, design 5.4-5.5; callers commit) -------------------

TRIAGE = "the triage list"


def _unowned(db: Session, vendor: Vendor) -> HTTPException:
    """422 vendor_unowned; Superadmins hear of it at most once a day (FR-OWN-8)."""
    last = vendor.unowned_alert_at
    if last is None or now() - last > timedelta(hours=24):
        vendor.unowned_alert_at = now()
        own.notify_unowned(db, vendor, "a member asked for one of its products")
        try:
            db.commit()
        except Conflict:  # another request just sent it
            db.rollback()
    return err(422, "vendor_unowned", f"{vendor.name} isn't available right now.")


def route(db: Session, vendor: Vendor) -> Cart:
    """The open cart a vendor's items go to (FR-OWN-10, FR-OWN-11)."""
    if vendor.owner_id is None:
        raise _unowned(db, vendor)
    cart = own.open_cart_of(db, vendor.owner_id)
    if cart is None:
        owner = db.get(User, vendor.owner_id)
        title = own.cart_label(owner)
        raise own.err(
            409,
            "cart_not_open",
            f"{vendor.name} goes in {title} ({owner.fname} {owner.lname}), which "
            "isn't open right now.",
            owner=user_ref(owner).model_dump(),
            title=title,
        )
    return cart


def expect(cart: Cart, expected: int | None) -> None:
    """AD-37: the cart the client showed must still be the one routing gives."""
    if expected is not None and expected != cart.id:
        raise own.err(
            409,
            "cart_changed",
            f"This now goes to {label(cart)}. Please check and try again.",
            cart_id=cart.id,
            title=cart.title,
        )


def request_vendor(db: Session, vendor_id: int) -> Vendor:
    vendor = db.get(Vendor, vendor_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vendor not found.")
    if not vendor.is_active:
        raise err(422, "vendor_inactive", "That vendor is inactive.")
    return vendor


def resolvers(db: Session) -> list[int]:
    return user_ids_with_permission(db, "request:resolve")


def notify_submitted(
    db: Session,
    recipients: list[int],
    by: User,
    req: CartItem | TriageRequest,
    cart: Cart | None,
    moved_by: User | None = None,
) -> None:
    """FR-NOT-3: request.submitted to the receiving owner, or resolvers for triage."""
    where, who = (label(cart) if cart else TRIAGE), f"{by.fname} {by.lname}"
    data = {
        "by": who,
        "request": req.req_name,
        "quantity": req.quantity,
        "item_id": req.id,
        "cart": where,
    }
    if moved_by is None:
        msg = f'{who} requested "{req.req_name}" (x{req.quantity}) in {where}.'
    else:
        mover = f"{moved_by.fname} {moved_by.lname}"
        data["moved_by"] = mover
        msg = (
            f'{mover} moved "{req.req_name}" (x{req.quantity}, from {who}) to {where}.'
        )
    notify(
        db,
        recipients,
        "request.submitted",
        msg,
        "cart" if cart else "triage",
        cart.id if cart else req.id,
        data=data,
    )


def _req_fields(src: CartItem | TriageRequest) -> dict:
    return {f: getattr(src, f) for f in ("req_name", "quantity", *REQ_OPTIONAL)}


def to_cart(
    db: Session, src: CartItem | TriageRequest, vendor: Vendor, cart: Cart
) -> CartItem:
    """A pending line in `cart` with the request's id (its source is removed or
    marked taken by the caller)."""
    item = CartItem(
        id=src.id,
        cart_id=cart.id,
        user_id=src.user_id,
        status=ItemStatus.pending,
        req_vendor_id=vendor.id,
        added_at=getattr(src, "added_at", None) or src.created_at,
        **_req_fields(src),
    )
    db.add(item)
    db.check(vendor)  # FR-OWN-9 under a concurrent owner change
    return item


def to_triage(db: Session, src: CartItem) -> TriageRequest:
    """Back to the triage list, reopening the request's old row if it came from there."""
    t = db.get(TriageRequest, src.id)
    if t is None:
        t = db.add(
            TriageRequest(
                id=src.id,
                user_id=src.user_id,
                created_at=src.added_at,
                **_req_fields(src),
            )
        )
    else:
        for k, v in _req_fields(src).items():
            setattr(t, k, v)
        t.status, t.handled_by, t.handled_at = TriageStatus.open, None, None
        t.cart_id = t.reason = None
    return t


def handled(db: Session, t: TriageRequest) -> HTTPException:
    """409 already_handled: who acted first, and how (FR-REQ-9)."""
    by = db.get(User, t.handled_by) if t.handled_by else None
    name = f" by {by.fname} {by.lname}" if by else ""
    return own.err(
        409,
        "already_handled",
        f"This request was already {t.status.value}{name}.",
        handled_by=user_ref(by).model_dump() if by else None,
        action=t.status.value,
    )


def open_triage(db: Session, tid: int, owner: User | None = None) -> TriageRequest:
    t = db.get(TriageRequest, tid)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found.")
    if owner is not None and t.user_id != owner.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can only change your own requests."
        )
    if t.status != TriageStatus.open:
        raise handled(db, t)
    return t


def mark_handled(t: TriageRequest, status_: TriageStatus, user: User) -> None:
    t.status, t.handled_by, t.handled_at = status_, user.id, now()


def log_move(
    db: Session, user: User, req_id: int, src, dst, vendor_id, request
) -> None:
    log(
        db,
        user.id,
        "request.moved",
        "cart_item",
        req_id,
        before={"from": src},
        after={"to": dst, "vendor_id": vendor_id},
        request=request,
    )
