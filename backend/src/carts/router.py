import csv
import hashlib
import io
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)

from src.audit.service import log
from src.auth.dependencies import get_db, require
from src.auth.models import User
from src.auth.permissions import has_permission
from src.carts import schemas as s
from src.carts import service
from src.carts.models import Cart, CartItem, CartStatus, CartVendorNote, ItemStatus
from src.carts.service import err, get_cart, get_line, label, money, open_cart
from src.db import Conflict, Session, UniqueViolation, now
from src.notifications.service import active_user_ids, notify, user_ids_with_permission
from src.products.models import Product, Vendor
from src.products.router import paginate
from src.schemas import Page, csv_cell, user_ref

router = APIRouter(tags=["carts"])

cart_read = require("cart:read")
cart_create = require("cart:create")
history_read = require("history:read")
cart_delete = require("cart:delete")
cart_edit_own = require("cart:edit_own")
request_create = require("request:create")
request_resolve = require("request:resolve")
cart_checkout = require("cart:checkout")
order_export = require("order:export")

Limit = Query(50, ge=1, le=200)
Offset = Query(0, ge=0)


# --- carts ---------------------------------------------------------------------------


@router.get("/carts/current", response_model=s.CartView)
def current_cart(
    response: Response,
    if_none_match: str | None = Header(None),
    user: User = Depends(cart_read),
    db: Session = Depends(get_db),
):
    cart = next((c for c in db.all(Cart) if c.status == CartStatus.open), None)
    if cart is None:
        raise err(404, "no_open_cart", "There is no open cart.")
    view = service.cart_view(db, cart, user)
    # Hash of the exact body (live prices, names and can_edit included), salted with
    # the viewer since can_edit is per user.
    digest = hashlib.sha256(f"{user.id}:{view.model_dump_json()}".encode()).hexdigest()
    headers = {"ETag": f'"cart-{cart.id}-{digest[:16]}"', "Cache-Control": "no-cache"}
    if if_none_match and headers["ETag"] in if_none_match:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return view


@router.post("/carts", response_model=s.CartView, status_code=status.HTTP_201_CREATED)
def create_cart(
    data: s.CartCreate,
    request: Request,
    user: User = Depends(cart_create),
    db: Session = Depends(get_db),
):
    taken = err(409, "open_cart_exists", "Another cart is already open.")
    if any(c.status == CartStatus.open for c in db.all(Cart)):
        raise taken
    cart = db.add(
        Cart(title=data.title, target_date=data.target_date, created_by=user.id)
    )
    log(db, user.id, "cart.created", "cart", cart.id, request=request)
    notify(
        db,
        active_user_ids(db),
        "cart.created",
        f"{user.fname} {user.lname} opened {label(cart)}. Add your items.",
        "cart",
        cart.id,
        data={"cart": label(cart), "by": f"{user.fname} {user.lname}"},
    )
    try:
        db.commit()
    except UniqueViolation:  # marker one_open_cart: a concurrent create won
        raise taken from None
    return service.cart_view(db, cart, user)


@router.get("/carts", response_model=Page[s.CartListItem])
def list_carts(
    status_: CartStatus | None = Query(None, alias="status"),
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    vendor_id: int | None = None,
    product_id: int | None = None,
    limit: int = Limit,
    offset: int = Offset,
    _: User = Depends(history_read),
    db: Session = Depends(get_db),
):
    # ponytail: one Query per cart; fine for years of household carts, keep
    # per-cart totals on the cart item if this list ever gets slow.
    products, _ = service.catalog(db)
    users = {u.id: u for u in db.all(User)}
    lo = datetime.combine(from_, time.min, UTC) if from_ else None
    hi = datetime.combine(to + timedelta(days=1), time.min, UTC) if to else None
    wanted = status_ or CartStatus.ordered  # FR-HIST-1
    rows = []
    for c in db.all(Cart):
        when = c.ordered_at or c.created_at
        if c.status != wanted or (lo and when < lo) or (hi and when >= hi):
            continue
        lines = [i for i in db.all(CartItem, c.id) if i.product_id]
        if vendor_id is not None and not any(
            (i.snap_vendor_id or products[i.product_id].vendor_id) == vendor_id
            for i in lines
        ):
            continue
        if product_id is not None and not any(
            i.product_id == product_id for i in lines
        ):
            continue
        active = [i for i in lines if i.status == ItemStatus.active]
        n = sum(i.quantity for i in active)
        cost = sum(
            (
                i.quantity
                * (
                    i.snap_unit_price
                    if i.snap_unit_price is not None
                    else products[i.product_id].price
                )
                for i in active
            ),
            Decimal(0),
        )
        rows.append((c, users.get(c.ordered_by), n if active else None, cost))
    rows.sort(key=lambda r: (r[0].ordered_at or r[0].created_at, r[0].id), reverse=True)
    rows, total = paginate(rows, limit, offset)
    items = [
        s.CartListItem(
            id=c.id,
            title=c.title,
            status=c.status,
            created_at=c.created_at,
            ordered_at=c.ordered_at,
            ordered_by=user_ref(u) if u else None,
            item_count=n or 0,
            total_cost=money(cost),
        )
        for c, u, n, cost in rows
    ]
    return {"items": items, "total": total}


@router.get("/carts/{cart_id}", response_model=s.CartView)
def get_cart_view(
    cart_id: int,
    user: User = Depends(history_read),
    db: Session = Depends(get_db),
):
    cart = get_cart(db, cart_id)
    # FR-HIST-1: history is ordered carts; open needs cart:read, cancelled is admin-only.
    if cart.status == CartStatus.cancelled and not has_permission(
        user, "cart:manage_any"
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cart not found.")
    if cart.status == CartStatus.open and not has_permission(user, "cart:read"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: cart:read")
    return service.cart_view(db, cart, user)


@router.post("/carts/{cart_id}/cancel", response_model=s.CartView)
def cancel_cart(
    cart_id: int,
    request: Request,
    user: User = Depends(cart_delete),
    db: Session = Depends(get_db),
):
    cart = get_cart(db, cart_id)
    if cart.status != CartStatus.open:
        raise err(409, "cart_closed", "Only an open cart can be cancelled.")
    cart.status = CartStatus.cancelled
    cart.cancelled_by = user.id
    cart.cancelled_at = now()
    log(db, user.id, "cart.cancelled", "cart", cart.id, request=request)
    db.commit()
    return service.cart_view(db, cart, user)


# --- catalog lines -------------------------------------------------------------------


@router.post(
    "/carts/{cart_id}/items", response_model=s.Item, status_code=status.HTTP_201_CREATED
)
def add_item(
    cart_id: int,
    data: s.ItemAdd,
    user: User = Depends(cart_edit_own),
    db: Session = Depends(get_db),
):
    cart = open_cart(db, cart_id)
    product = db.get(Product, data.product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
    if not (product.is_active and db.get(Vendor, product.vendor_id).is_active):
        raise err(422, "product_inactive", "This product is no longer available.")
    # FR-CART-5: add to the user's existing line. A concurrent add of the same
    # product fails on the line's unique marker (or _v); the retry then merges.
    for attempt in range(2):
        line = service.requester_line(db, cart.id, user.id, product.id)
        if line is None:
            line = db.add(
                CartItem(
                    cart_id=cart.id,
                    user_id=user.id,
                    product_id=product.id,
                    quantity=data.quantity,
                )
            )
        else:
            line.quantity += data.quantity
        try:
            db.commit()
            break
        except (Conflict, UniqueViolation):
            if attempt:
                raise
    return service.item_out(db, cart, line.id, user)


@router.patch("/carts/{cart_id}/items/{item_id}", response_model=s.Item)
def patch_item(
    cart_id: int,
    item_id: int,
    data: s.ItemPatch,
    request: Request,
    user: User = Depends(cart_edit_own),
    db: Session = Depends(get_db),
):
    cart = open_cart(db, cart_id)
    item = get_line(db, cart_id, item_id, pending=False)
    service.change_quantity(db, cart, item, data.quantity, user, request)
    db.commit()
    return service.item_out(db, cart, item_id, user)


@router.delete(
    "/carts/{cart_id}/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_item(
    cart_id: int,
    item_id: int,
    request: Request,
    user: User = Depends(cart_edit_own),
    db: Session = Depends(get_db),
):
    cart = open_cart(db, cart_id)
    service.remove_item(
        db, cart, get_line(db, cart_id, item_id, pending=False), user, request
    )
    db.commit()


# --- item requests -------------------------------------------------------------------


def _pending(db: Session, cart_id: int, item_id: int, owner: User | None = None):
    """(cart, pending request); with `owner`, only that user's own request."""
    cart = get_cart(db, cart_id)
    item = get_line(db, cart_id, item_id, pending=True)
    if owner is not None and item.user_id != owner.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can only change your own requests."
        )
    if cart.status != CartStatus.open:
        raise err(409, "cart_closed", "This cart is no longer open for changes.")
    if item.status != ItemStatus.pending:
        raise err(409, "not_pending", "This request has already been resolved.")
    return cart, item


@router.post(
    "/carts/{cart_id}/requests",
    response_model=s.Request,
    status_code=status.HTTP_201_CREATED,
)
def create_request(
    cart_id: int,
    data: s.RequestIn,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    cart = open_cart(db, cart_id)
    item = CartItem(
        cart_id=cart.id, user_id=user.id, status=ItemStatus.pending, **data.model_dump()
    )
    db.add(item)
    notify(
        db,
        user_ids_with_permission(db, "request:resolve"),
        "request.submitted",
        f'{user.fname} {user.lname} requested "{item.req_name}" (x{item.quantity}) in {label(cart)}.',
        "cart",
        cart.id,
        data={
            "by": f"{user.fname} {user.lname}",
            "request": item.req_name,
            "quantity": item.quantity,
            "item_id": item.id,
            "cart": label(cart),
        },
    )
    db.commit()
    return service.request_out(db, cart, item.id, user)


@router.patch("/carts/{cart_id}/requests/{item_id}", response_model=s.Request)
def patch_request(
    cart_id: int,
    item_id: int,
    data: s.RequestPatch,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    cart, item = _pending(db, cart_id, item_id, owner=user)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(item, k, v)
    db.commit()
    return service.request_out(db, cart, item_id, user)


@router.delete(
    "/carts/{cart_id}/requests/{item_id}", status_code=status.HTTP_204_NO_CONTENT
)
def withdraw_request(
    cart_id: int,
    item_id: int,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    _, item = _pending(db, cart_id, item_id, owner=user)
    db.delete(item)
    db.commit()


@router.post("/carts/{cart_id}/requests/{item_id}/resolve", response_model=s.Item)
def resolve_request(
    cart_id: int,
    item_id: int,
    data: s.Resolve,
    request: Request,
    user: User = Depends(request_resolve),
    db: Session = Depends(get_db),
):
    for attempt in range(2):
        cart, item = _pending(db, cart_id, item_id)
        line_id = service.resolve_request(db, cart, item, data, user, request)
        try:
            db.commit()
            break
        except (Conflict, UniqueViolation):
            # Usually the requester added the product meanwhile: the retry merges.
            if attempt:
                raise
    return service.item_out(db, cart, line_id, user)


@router.post(
    "/carts/{cart_id}/requests/{item_id}/reject", status_code=status.HTTP_204_NO_CONTENT
)
def reject_request(
    cart_id: int,
    item_id: int,
    data: s.Reject,
    request: Request,
    user: User = Depends(request_resolve),
    db: Session = Depends(get_db),
):
    cart, item = _pending(db, cart_id, item_id)
    service.reject_request(db, cart, item, data.reason, user, request)
    db.commit()


# --- checkout, summary, notes --------------------------------------------------------


@router.post("/carts/{cart_id}/checkout", response_model=s.Summary)
def checkout(
    cart_id: int,
    request: Request,
    user: User = Depends(cart_checkout),
    db: Session = Depends(get_db),
):
    return service.checkout(db, cart_id, user, request)


@router.get("/carts/{cart_id}/summary", response_model=s.Summary)
def get_summary(
    cart_id: int,
    _: User = Depends(order_export),
    db: Session = Depends(get_db),
):
    return service.summary(db, get_cart(db, cart_id))


@router.get("/carts/{cart_id}/summary.csv")
def get_summary_csv(
    cart_id: int,
    vendor_id: int | None = None,
    _: User = Depends(order_export),
    db: Session = Depends(get_db),
):
    summ = service.summary(db, get_cart(db, cart_id))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["vendor", "product", "quantity", "unit_price", "subtotal"])
    for g in summ.vendors:
        if vendor_id is None or g.vendor.id == vendor_id:
            for line in g.lines:
                w.writerow(
                    [
                        csv_cell(g.vendor.name),
                        csv_cell(line.product_name),
                        line.quantity,
                        line.unit_price,
                        line.subtotal,
                    ]
                )
    name = f"cart-{cart_id}" + (f"-vendor-{vendor_id}" if vendor_id is not None else "")
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


def _note_out(n: CartVendorNote, author: User) -> s.VendorNote:
    return s.VendorNote(
        id=n.id,
        vendor_id=n.vendor_id,
        vendor_order_ref=n.vendor_order_ref,
        note=n.note,
        created_by=user_ref(author),
        created_at=n.created_at,
    )


@router.get("/carts/{cart_id}/vendor-notes", response_model=list[s.VendorNote])
def list_vendor_notes(
    cart_id: int,
    _: User = Depends(history_read),
    db: Session = Depends(get_db),
):
    get_cart(db, cart_id)
    return [
        _note_out(n, db.get(User, n.created_by))
        for n in db.all(CartVendorNote, cart_id)  # id order = created order
    ]


@router.post(
    "/carts/{cart_id}/vendor-notes",
    response_model=s.VendorNote,
    status_code=status.HTTP_201_CREATED,
)
def add_vendor_note(
    cart_id: int,
    data: s.VendorNoteIn,
    user: User = Depends(cart_checkout),
    db: Session = Depends(get_db),
):
    if get_cart(db, cart_id).status != CartStatus.ordered:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Notes can only be added to ordered carts."
        )
    if db.get(Vendor, data.vendor_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vendor not found.")
    note = CartVendorNote(cart_id=cart_id, created_by=user.id, **data.model_dump())
    db.add(note)
    db.commit()
    return _note_out(note, user)


# --- my history ----------------------------------------------------------------------


@router.get("/me/history", response_model=Page[s.HistoryRow])
def my_history(
    limit: int = Limit,
    offset: int = Offset,
    user: User = Depends(history_read),
    db: Session = Depends(get_db),
):
    # ponytail: one Query per ordered cart (see list_carts).
    rows = [
        (ci, c)
        for c in db.all(Cart)
        if c.status == CartStatus.ordered
        for ci in db.all(CartItem, c.id)
        if ci.user_id == user.id and ci.status == ItemStatus.active
    ]
    rows.sort(key=lambda r: r[0].id)
    rows.sort(key=lambda r: r[1].ordered_at, reverse=True)
    rows, total = paginate(rows, limit, offset)
    items = [
        s.HistoryRow(
            cart=s.HistoryCart(id=c.id, title=c.title, ordered_at=c.ordered_at),
            product_name=ci.snap_product_name,
            vendor_name=ci.snap_vendor_name,
            quantity=ci.quantity,
            unit_price=ci.snap_unit_price,
            subtotal=money(ci.snap_unit_price * ci.quantity),
        )
        for ci, c in rows
    ]
    return {"items": items, "total": total}
