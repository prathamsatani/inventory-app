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
from src.carts.models import (
    Cart,
    CartItem,
    CartStatus,
    CartVendorNote,
    ItemStatus,
    TriageRequest,
    TriageStatus,
)
from src.carts.service import err, get_cart, get_line, money, open_cart, require_run
from src.db import Conflict, Session, UniqueViolation, next_id, now
from src.notifications.service import notify
from src.products import ownership as own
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


@router.get("/carts/open", response_model=list[s.CartView])
def open_carts(
    response: Response,
    if_none_match: str | None = Header(None),
    user: User = Depends(cart_read),
    db: Session = Depends(get_db),
):
    """Every open cart, the viewer's own first (FR-CART-3)."""
    carts = sorted(
        (c for c in db.all(Cart) if c.status == CartStatus.open),
        key=lambda c: (c.owner_id != user.id, (c.title or "").lower(), c.id),
    )
    views = [service.cart_view(db, c, user) for c in carts]
    # Hash of the exact body (live prices, names and can_edit included), salted with
    # the viewer since can_edit is per user.
    body = ",".join(v.model_dump_json() for v in views)
    digest = hashlib.sha256(f"{user.id}:{body}".encode()).hexdigest()
    headers = {"ETag": f'"carts-{digest[:16]}"', "Cache-Control": "no-cache"}
    if if_none_match and headers["ETag"] in if_none_match:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return views


@router.post("/carts", response_model=s.CartView, status_code=status.HTTP_201_CREATED)
def create_cart(
    data: s.CartCreate,
    request: Request,
    user: User = Depends(cart_create),
    db: Session = Depends(get_db),
):
    taken = err(409, "open_cart_exists", "You already have an open cart.")
    if not any(v.owner_id == user.id and v.is_active for v in db.all(Vendor)):
        raise err(422, "no_vendors", "Claim at least one vendor before opening a cart.")
    if own.open_cart_of(db, user.id) is not None:
        raise taken
    cart = db.add(
        Cart(
            title=data.title or own.cart_label(user),
            target_date=data.target_date,
            owner_id=user.id,
            created_by=user.id,
        )
    )
    db.lock(user)  # a demotion committing meanwhile makes this fail (design 5.3)
    log(
        db,
        user.id,
        "cart.created",
        "cart",
        cart.id,
        after={"owner_id": user.id},
        request=request,
    )
    # FR-NOT-1 suspended in 0.3: no household-wide "cart opened" notification.
    try:
        db.commit()
    except UniqueViolation:  # marker one_open_cart_per_owner: a concurrent create won
        raise taken from None
    return service.cart_view(db, cart, user)


@router.get("/carts", response_model=Page[s.CartListItem])
def list_carts(
    status_: CartStatus | None = Query(None, alias="status"),
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    vendor_id: int | None = None,
    product_id: int | None = None,
    owner_id: int | None = None,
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
        if owner_id is not None and c.owner_id != owner_id:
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
            owner=user_ref(users[c.owner_id]),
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


@router.post("/items", response_model=s.Added, status_code=status.HTTP_201_CREATED)
def add_item(
    data: s.ItemAdd,
    request: Request,
    user: User = Depends(cart_edit_own),
    db: Session = Depends(get_db),
):
    """Add a product to the open cart of its vendor's owner (FR-OWN-10): the client
    never names the cart. With new_product, a product not in the catalog is created
    first, no Admin approval needed. FR-CART-5: add to the user's existing line. A concurrent
    add of the same product fails on the line's unique marker (or _v), and a
    concurrent owner change on the vendor check; the retry merges or re-routes."""
    if data.new_product is not None and not has_permission(user, "request:create"):
        # Making a product is a request that needs no approval: same permission.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Missing permission: request:create"
        )
    for attempt in range(2):
        product = (
            db.get(Product, data.product_id)
            if data.new_product is None
            else service.find_or_create_product(db, data.new_product, user, request)
        )
        if product is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found.")
        vendor = db.get(Vendor, product.vendor_id)
        if not (product.is_active and vendor.is_active):
            raise err(422, "product_inactive", "This product is no longer available.")
        cart = service.route(db, vendor)
        service.expect(cart, data.expect_cart_id)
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
        db.check(vendor)
        try:
            db.commit()
            break
        except (Conflict, UniqueViolation):
            if attempt:
                raise
    return s.Added(
        cart=service.cart_ref(db, cart), item=service.item_out(db, cart, line.id, user)
    )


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
    "/requests", response_model=s.Requested, status_code=status.HTTP_201_CREATED
)
def create_request(
    data: s.RequestIn,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    """FR-REQ-1: to the open cart of the chosen vendor's owner, or (vendor_id null,
    "not sure") to the triage list."""
    fields = data.model_dump(exclude={"vendor_id", "expect_cart_id"})
    if data.vendor_id is None:
        t = db.add(TriageRequest(id=next_id("CartItem"), user_id=user.id, **fields))
        service.notify_submitted(db, service.resolvers(db), user, t, None)
        db.commit()
        return s.Requested(cart=None, request=service._request(t, user, True))
    vendor = service.request_vendor(db, data.vendor_id)
    cart = service.route(db, vendor)
    service.expect(cart, data.expect_cart_id)
    item = db.add(
        CartItem(
            cart_id=cart.id,
            user_id=user.id,
            status=ItemStatus.pending,
            req_vendor_id=vendor.id,
            **fields,
        )
    )
    db.check(vendor)
    service.notify_submitted(db, [cart.owner_id], user, item, cart)
    db.commit()
    return s.Requested(
        cart=service.cart_ref(db, cart),
        request=service.request_out(db, cart, item.id, user),
    )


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
        require_run(user, cart)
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
    require_run(user, cart)
    service.reject_request(db, cart, item, data.reason, user, request)
    db.commit()


@router.post("/carts/{cart_id}/requests/{item_id}/route", response_model=s.Requested)
def route_request(
    cart_id: int,
    item_id: int,
    data: s.Route,
    request: Request,
    user: User = Depends(request_resolve),
    db: Session = Depends(get_db),
):
    """FR-REQ-10: move a pending request out of one's cart to the cart of the right
    vendor's owner, or back to the triage list (vendor_id null)."""
    cart, item = _pending(db, cart_id, item_id)
    require_run(user, cart)
    requester = db.get(User, item.user_id)
    if data.vendor_id is None:
        t = service.to_triage(db, item)
        db.delete(item)
        service.log_move(db, user, item.id, cart.id, "triage", None, request)
        service.notify_submitted(db, service.resolvers(db), requester, t, None, user)
        db.commit()
        return s.Requested(cart=None, request=service._request(t, requester, False))
    vendor = service.request_vendor(db, data.vendor_id)
    target = service.route(db, vendor)
    if target.id == cart.id:  # another of this owner's vendors: just re-label
        item.req_vendor_id = vendor.id
        db.check(vendor)
    else:
        db.delete(item)
        service.to_cart(db, item, vendor, target)
        service.notify_submitted(db, [target.owner_id], requester, item, target, user)
    service.log_move(db, user, item.id, cart.id, target.id, vendor.id, request)
    db.commit()
    return s.Requested(
        cart=service.cart_ref(db, target),
        request=service.request_out(db, target, item.id, user),
    )


# --- triage list ---------------------------------------------------------------------


@router.get("/requests/triage", response_model=list[s.Request])
def list_triage(
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    """Open triage requests: all for request:resolve holders, else one's own."""
    everyone = has_permission(user, "request:resolve")
    users = {u.id: u for u in db.all(User)}
    return [
        service._request(t, users[t.user_id], t.user_id == user.id)
        for t in db.all(TriageRequest)
        if t.status == TriageStatus.open and (everyone or t.user_id == user.id)
    ]


def _triage_commit(db: Session, tid: int) -> None:
    """Commit a triage change; losing a race reports who acted first."""
    try:
        db.commit()
    except Conflict:
        db.expire()
        t = db.get(TriageRequest, tid)
        if t is not None and t.status != TriageStatus.open:
            raise service.handled(db, t) from None
        raise


@router.patch("/requests/triage/{tid}", response_model=s.Request)
def patch_triage(
    tid: int,
    data: s.RequestPatch,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    t = service.open_triage(db, tid, owner=user)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(t, k, v)
    _triage_commit(db, tid)
    return service._request(t, user, True)


@router.delete("/requests/triage/{tid}", status_code=status.HTTP_204_NO_CONTENT)
def withdraw_triage(
    tid: int,
    user: User = Depends(request_create),
    db: Session = Depends(get_db),
):
    t = service.open_triage(db, tid, owner=user)
    service.mark_handled(t, TriageStatus.withdrawn, user)
    _triage_commit(db, tid)


@router.post("/requests/triage/{tid}/route", response_model=s.Requested)
def route_triage(
    tid: int,
    data: s.RouteFromTriage,
    request: Request,
    user: User = Depends(request_resolve),
    db: Session = Depends(get_db),
):
    """FR-REQ-9/10: into the open cart of the chosen vendor's owner."""
    t = service.open_triage(db, tid)
    vendor = service.request_vendor(db, data.vendor_id)
    cart = service.route(db, vendor)
    service.mark_handled(t, TriageStatus.taken, user)
    t.cart_id = cart.id
    service.to_cart(db, t, vendor, cart)
    service.log_move(db, user, t.id, "triage", cart.id, vendor.id, request)
    requester = db.get(User, t.user_id)
    if cart.owner_id != user.id:
        service.notify_submitted(db, [cart.owner_id], requester, t, cart, user)
    _triage_commit(db, tid)
    return s.Requested(
        cart=service.cart_ref(db, cart),
        request=service.request_out(db, cart, t.id, user),
    )


@router.post("/requests/triage/{tid}/reject", status_code=status.HTTP_204_NO_CONTENT)
def reject_triage(
    tid: int,
    data: s.Reject,
    request: Request,
    user: User = Depends(request_resolve),
    db: Session = Depends(get_db),
):
    t = service.open_triage(db, tid)
    service.mark_handled(t, TriageStatus.rejected, user)
    t.reason = data.reason
    log(
        db,
        user.id,
        "request.triage_rejected",
        "cart_item",
        t.id,
        after={"reason": data.reason},
        request=request,
    )
    notify(
        db,
        [t.user_id],
        "request.rejected",
        f'Your request "{t.req_name}" was rejected: {data.reason}',
        "triage",
        t.id,
        data={"request": t.req_name, "reason": data.reason, "cart": service.TRIAGE},
    )
    _triage_commit(db, tid)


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
    cart = get_cart(db, cart_id)
    require_run(user, cart)
    if cart.status != CartStatus.ordered:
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
