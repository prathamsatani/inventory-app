"""The agent's tools (design 7.5) and the checks of the confirmation gate (7.6).

Three kinds:
- read:  runs at once with the member's own token; its result goes to the model.
- write: runs read-only checks, then returns a `Planned` change (exact API call,
  summary written by code). Nothing changes until the member taps Confirm.
- ui:    shapes the WhatsApp reply (ask_user_to_choose) and ends the turn.

A tool is offered only if the member holds its permission, so the model never sees
tools the member can't use; the backend enforces the same permissions again.
Results are trimmed to what the model needs. Ids are included for follow-up calls;
the prompt tells the model never to show them.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from src import texts
from src.backend import ApiError, Identity
from src.whatsapp.templates import money

Json = dict[str, Any]


class ToolError(Exception):
    """A failed check, in plain words for the model to pass on or recover from."""


@dataclass
class Planned:
    method: str
    path: str
    body: Json | None
    summary: str  # shown before Confirm
    done: str  # reported after a successful call


@dataclass
class Ctx:
    """Everything a tool may use while handling one message."""

    api: Callable[..., Awaitable[Any]]  # (method, path, **kw) with the member's token
    who: Identity
    currency: str
    send_document: Callable[[bytes, str, str], Awaitable[None]] | None = None
    send_console_link: Callable[[], Awaitable[None]] | None = None
    send_form: Callable[[str, Json], Awaitable[None]] | None = None  # None: forms off
    _cart: Json | None = None
    _cart_loaded: bool = False

    def money(self, amount: Any) -> str:
        return money(amount, self.currency)

    async def cart(self) -> Json | None:
        """The open cart, read once per message; None when there is none."""
        if not self._cart_loaded:
            try:
                self._cart = await self.api("GET", "/carts/current")
            except ApiError as e:
                if e.status != 404:
                    raise
                self._cart = None
            self._cart_loaded = True
        return self._cart

    async def open_cart(self) -> Json:
        cart = await self.cart()
        if cart is None:
            raise ToolError(texts.ERRORS["no_open_cart"])
        return cart


@dataclass
class Tool:
    name: str
    kind: str  # read | write | ui
    description: str
    parameters: Json
    fn: Callable[[Ctx, Json], Awaitable[Any]]
    allowed: Callable[[Identity], bool] = field(default=lambda who: True)

    def declaration(self) -> Json:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


TOOLS: dict[str, Tool] = {}


def obj(required: tuple[str, ...] = (), **props: Json) -> Json:
    return {"type": "object", "properties": props, "required": list(required)}


INT = {"type": "integer"}
STR = {"type": "string"}
QTY = {"type": "integer", "minimum": 1, "maximum": 999}
DATE = {"type": "string", "description": "YYYY-MM-DD"}
MONEY = {"type": "number", "minimum": 0}


def tool(name, kind, description, parameters=None, perm=None, allowed=None):
    def wrap(fn):
        check = allowed or ((lambda who: who.can(perm)) if perm else (lambda who: True))
        TOOLS[name] = Tool(name, kind, description, parameters or obj(), fn, check)
        return fn

    return wrap


def available(who: Identity) -> list[Tool]:
    return [t for t in TOOLS.values() if t.allowed(who)]


def admin_level(who: Identity) -> bool:
    return bool(who.permissions - MEMBER_PERMISSIONS)


MEMBER_PERMISSIONS = frozenset(
    {
        "user:edit_own",
        "catalog:read",
        "cart:read",
        "cart:edit_own",
        "request:create",
        "history:read",
    }
)


# --- shaping results -------------------------------------------------------------------


def _line(ctx: Ctx, item: Json, vendor: str) -> Json:
    return {
        "item_id": item["id"],
        "product_id": item["product"]["id"],
        "product": item["product"]["name"],
        "vendor": vendor,
        "quantity": item["quantity"],
        "unit_price": ctx.money(item["product"]["price"]),
        "subtotal": ctx.money(item["subtotal"]),
        "owner": item["owner"],
        "mine": item["owner"]["id"] == ctx.who.user_id,
        "you_can_change": item["can_edit"],
    }


def _request(ctx: Ctx, r: Json) -> Json:
    return {
        "request_id": r["id"],
        "name": r["req_name"],
        "quantity": r["quantity"],
        "brand": r.get("req_brand"),
        "description": r.get("req_description"),
        "preferred_vendor": r.get("req_preferred_vendor"),
        "owner": r["owner"],
        "mine": r["owner"]["id"] == ctx.who.user_id,
        "you_can_change": r["can_edit"],
    }


def _all_lines(cart: Json) -> list[tuple[Json, str]]:
    return [(i, g["vendor"]["name"]) for g in cart["vendors"] for i in g["items"]]


def _find_line(cart: Json, item_id: int) -> Json:
    for item, _ in _all_lines(cart):
        if item["id"] == item_id:
            return item
    raise ToolError(texts.ERRORS["item_gone"])


def _find_request(cart: Json, request_id: int) -> Json:
    for r in cart["pending_requests"]:
        if r["id"] == request_id:
            return r
    raise ToolError(texts.ERRORS["item_gone"])


def _cart_name(cart: Json) -> str:
    return cart.get("title") or "the shared cart"


# --- member tools (M10) ----------------------------------------------------------------


@tool(
    "get_cart",
    "read",
    "The open shared cart: its lines (with owner) and the item requests waiting for "
    "an Admin. scope=mine shows only the member's own.",
    obj(scope={"type": "string", "enum": ["all", "mine"]}),
    perm="cart:read",
)
async def get_cart(ctx: Ctx, a: Json) -> Json:
    cart = await ctx.cart()
    if cart is None:
        return {"open_cart": None, "note": texts.ERRORS["no_open_cart"]}
    lines = [_line(ctx, i, v) for i, v in _all_lines(cart)]
    reqs = [_request(ctx, r) for r in cart["pending_requests"]]
    if a.get("scope") == "mine":
        lines = [x for x in lines if x["mine"]]
        reqs = [x for x in reqs if x["mine"]]
    return {
        "cart": {
            "cart_id": cart["id"],
            "title": cart.get("title"),
            "target_date": cart.get("target_date"),
        },
        "lines": lines,
        "pending_requests": reqs,
        "estimated_total": ctx.money(cart["totals"]["estimated_cost"]),
    }


@tool(
    "search_products",
    "read",
    "Search the household catalog by words in the product name. Returns at most 10.",
    obj(("query",), query=STR, vendor={**STR, "description": "optional shop name"}),
    perm="catalog:read",
)
async def search_products(ctx: Ctx, a: Json) -> Json:
    query = str(a.get("query") or "").strip()
    if not query:
        raise ToolError("Say what to search for.")
    page = await ctx.api("GET", "/products", params={"q": query, "limit": 50})
    rows = page["items"]
    vendor = str(a.get("vendor") or "").casefold().strip()
    if vendor:
        rows = [p for p in rows if vendor in p["vendor"]["name"].casefold()]
    return {
        "products": [
            {
                "product_id": p["id"],
                "name": p["name"],
                "price": ctx.money(p["price"]),
                "vendor": p["vendor"]["name"],
            }
            for p in rows[:10]
        ]
    }


async def _active_product(ctx: Ctx, product_id: Any) -> Json:
    try:
        p = await ctx.api("GET", f"/products/{int(product_id)}")
    except (ApiError, TypeError, ValueError) as e:
        if isinstance(e, ApiError) and e.status != 404:
            raise
        raise ToolError("That product isn't in the catalog.") from None
    if not p.get("is_active", True):
        raise ToolError(f"{p['name']} is no longer available.")
    return p


def _qty(a: Json, key: str = "quantity") -> int:
    try:
        q = int(a.get(key))
    except (TypeError, ValueError):
        raise ToolError("Quantity must be a whole number.") from None
    if not 1 <= q <= 999:
        raise ToolError("Quantity must be between 1 and 999.")
    return q


@tool(
    "add_item",
    "write",
    "Add a catalog product to the open cart for the member (adds to their existing "
    "quantity if it's already there).",
    obj(("product_id", "quantity"), product_id=INT, quantity=QTY),
    perm="cart:edit_own",
)
async def add_item(ctx: Ctx, a: Json) -> Planned:
    p = await _active_product(ctx, a.get("product_id"))
    qty = _qty(a)
    cart = await ctx.open_cart()
    mine = [
        i
        for i, _ in _all_lines(cart)
        if i["product"]["id"] == p["id"] and i["owner"]["id"] == ctx.who.user_id
    ]
    total = f" (you'll have {qty + mine[0]['quantity']})" if mine else ""
    return Planned(
        "POST",
        f"/carts/{cart['id']}/items",
        {"product_id": p["id"], "quantity": qty},
        f"Add {qty} x {p['name']} ({ctx.money(p['price'])} each) to "
        f"{_cart_name(cart)}{total}",
        f"Added {qty} x {p['name']}",
    )


@tool(
    "change_item_quantity",
    "write",
    "Set the quantity of one line in the open cart (the member's own, or anyone's for "
    "Admins).",
    obj(("item_id", "quantity"), item_id=INT, quantity=QTY),
    perm="cart:edit_own",
)
async def change_item_quantity(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    item = _find_line(cart, int(a.get("item_id") or 0))
    if not item["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    qty = _qty(a)
    name = item["product"]["name"]
    if qty == item["quantity"]:
        raise ToolError(f"{name} is already at {qty}.")
    return Planned(
        "PATCH",
        f"/carts/{cart['id']}/items/{item['id']}",
        {"quantity": qty},
        f"Change {name} from {item['quantity']} to {qty}",
        f"Changed {name} to {qty}",
    )


@tool(
    "remove_item",
    "write",
    "Remove one line from the open cart (the member's own, or anyone's for Admins).",
    obj(("item_id",), item_id=INT),
    perm="cart:edit_own",
)
async def remove_item(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    item = _find_line(cart, int(a.get("item_id") or 0))
    if not item["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    name = f"{item['quantity']} x {item['product']['name']}"
    return Planned(
        "DELETE",
        f"/carts/{cart['id']}/items/{item['id']}",
        None,
        f"Remove {name} from {_cart_name(cart)}",
        f"Removed {name}",
    )


REQUEST_FIELDS = {
    "description": "req_description",
    "brand": "req_brand",
    "url": "req_url",
    "preferred_vendor": "req_preferred_vendor",
    "estimated_price": "req_estimated_price",
    "notes": "req_notes",
}
REQUEST_PROPS = {
    "description": STR,
    "brand": STR,
    "url": STR,
    "preferred_vendor": STR,
    "estimated_price": MONEY,
    "notes": STR,
}


def _request_body(a: Json) -> Json:
    body = {
        api: (str(a[k]) if k == "estimated_price" else str(a[k]).strip())
        for k, api in REQUEST_FIELDS.items()
        if a.get(k) not in (None, "")
    }
    return body


def _details(body: Json) -> str:
    bits = [
        f"{label} {body[api]}"
        for label, api in (
            ("brand", "req_brand"),
            ("from", "req_preferred_vendor"),
            ("about", "req_estimated_price"),
        )
        if body.get(api)
    ]
    return f" ({', '.join(bits)})" if bits else ""


@tool(
    "request_item",
    "write",
    "Ask an Admin to add something that isn't in the catalog. Optional details help "
    "the Admin find it.",
    obj(("name", "quantity"), name=STR, quantity=QTY, **REQUEST_PROPS),
    perm="request:create",
)
async def request_item(ctx: Ctx, a: Json) -> Planned:
    name = str(a.get("name") or "").strip()
    if not name:
        raise ToolError("The request needs a name.")
    qty = _qty(a)
    cart = await ctx.open_cart()
    body = {"req_name": name[:150], "quantity": qty, **_request_body(a)}
    return Planned(
        "POST",
        f"/carts/{cart['id']}/requests",
        body,
        f"Ask an Admin for {qty} x “{name}”{_details(body)}",
        f"Asked for {qty} x “{name}”. An Admin will add it or let you know",
    )


@tool(
    "edit_request",
    "write",
    "Change a pending item request of the member's.",
    obj(("request_id",), request_id=INT, name=STR, quantity=QTY, **REQUEST_PROPS),
    perm="request:create",
)
async def edit_request(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    r = _find_request(cart, int(a.get("request_id") or 0))
    if not r["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    body = _request_body(a)
    if a.get("name"):
        body["req_name"] = str(a["name"]).strip()[:150]
    if a.get("quantity") is not None:
        body["quantity"] = _qty(a)
    if not body:
        raise ToolError("Say what to change.")
    changes = ", ".join(
        f"{k.removeprefix('req_').replace('_', ' ')} → {v}" for k, v in body.items()
    )
    return Planned(
        "PATCH",
        f"/carts/{cart['id']}/requests/{r['id']}",
        body,
        f"Change your request “{r['req_name']}”: {changes}",
        f"Updated your request “{body.get('req_name', r['req_name'])}”",
    )


@tool(
    "withdraw_request",
    "write",
    "Withdraw a pending item request of the member's.",
    obj(("request_id",), request_id=INT),
    perm="request:create",
)
async def withdraw_request(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    r = _find_request(cart, int(a.get("request_id") or 0))
    if not r["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    return Planned(
        "DELETE",
        f"/carts/{cart['id']}/requests/{r['id']}",
        None,
        f"Withdraw your request “{r['req_name']}”",
        f"Withdrew your request “{r['req_name']}”",
    )


@tool(
    "list_past_orders",
    "read",
    "Carts that were ordered, newest first (at most 10).",
    obj(**{"from": DATE, "to": DATE}),
    perm="history:read",
)
async def list_past_orders(ctx: Ctx, a: Json) -> Json:
    params = {"status": "ordered", "limit": 10}
    params.update({k: a[k] for k in ("from", "to") if a.get(k)})
    page = await ctx.api("GET", "/carts", params=params)
    return {
        "orders": [
            {
                "cart_id": c["id"],
                "title": c.get("title"),
                "ordered_at": (c.get("ordered_at") or "")[:10],
                "ordered_by": c.get("ordered_by"),
                "items": c["item_count"],
                "total": ctx.money(c["total_cost"]),
            }
            for c in page["items"]
        ]
    }


@tool(
    "get_past_order",
    "read",
    "What one cart contained, by shop, with prices.",
    obj(("cart_id",), cart_id=INT),
    perm="history:read",
)
async def get_past_order(ctx: Ctx, a: Json) -> Json:
    s = await ctx.api("GET", f"/carts/{int(a.get('cart_id') or 0)}/summary")
    return {
        "cart_id": s["cart_id"],
        "status": s["status"],
        "ordered_at": (s.get("ordered_at") or "")[:10],
        "shops": [
            {
                "vendor": v["vendor"]["name"],
                "subtotal": ctx.money(v["subtotal"]),
                "lines": [
                    f"{x['quantity']} x {x['product_name']} ({ctx.money(x['unit_price'])})"
                    for x in v["lines"]
                ],
            }
            for v in s["vendors"]
        ],
        "total": ctx.money(s["grand_total"]),
    }


@tool(
    "my_order_history",
    "read",
    "What the member themselves had in past ordered carts (latest 20 lines).",
    perm="history:read",
)
async def my_order_history(ctx: Ctx, a: Json) -> Json:
    page = await ctx.api("GET", "/me/history", params={"limit": 20})
    return {
        "lines": [
            {
                "cart": r["cart"].get("title")
                or f"cart of {r['cart']['ordered_at'][:10]}",
                "ordered_at": r["cart"]["ordered_at"][:10],
                "product": r["product_name"],
                "vendor": r["vendor_name"],
                "quantity": r["quantity"],
                "subtotal": ctx.money(r["subtotal"]),
            }
            for r in page["items"]
        ]
    }


@tool(
    "unread_notifications",
    "read",
    "The member's unread notifications (latest 10).",
)
async def unread_notifications(ctx: Ctx, a: Json) -> Json:
    page = await ctx.api(
        "GET", "/notifications", params={"unread": "true", "limit": 10}
    )
    # ponytail: the message text names people, so only the type and the non-personal
    # data fields go to the model.
    keep = (
        "cart",
        "product",
        "request",
        "quantity",
        "change",
        "total",
        "price",
        "reason",
    )
    return {
        "notifications": [
            {
                "type": n["type"],
                "at": n["created_at"][:16],
                **{k: v for k, v in (n.get("data") or {}).items() if k in keep},
            }
            for n in page["items"]
        ]
    }


@tool(
    "update_my_name",
    "write",
    "Change the member's own first and/or last name.",
    obj(fname=STR, lname=STR),
    perm="user:edit_own",
)
async def update_my_name(ctx: Ctx, a: Json) -> Planned:
    body = {
        k: str(a[k]).strip()[:50]
        for k in ("fname", "lname")
        if str(a.get(k) or "").strip()
    }
    if not body:
        raise ToolError("Say the new first or last name.")
    new = " ".join(body.get(k, "…") for k in ("fname", "lname"))
    return Planned(
        "PATCH", "/users/me", body, f"Change your name to {new}", "Changed your name"
    )


@tool(
    "set_household_notifications",
    "write",
    "Turn household-wide notifications (a cart opened, a cart ordered) on or off for "
    "the member. Notifications about their own items always arrive.",
    obj(("enabled",), enabled={"type": "boolean"}),
)
async def set_household_notifications(ctx: Ctx, a: Json) -> Planned:
    on = bool(a.get("enabled"))
    return Planned(
        "PATCH",
        "/users/me/preferences",
        {"mute_broadcasts": not on},
        f"Turn household notifications {'on' if on else 'off'}",
        f"Household notifications are {'on' if on else 'off'}",
    )


@tool(
    "ask_user_to_choose",
    "ui",
    "Show the member a list of options to tap (at most 10), e.g. several matching "
    "products. Ends your turn; their pick comes back as a message.",
    obj(
        ("question", "options"),
        question=STR,
        options={
            "type": "array",
            "maxItems": 10,
            "items": obj(("title",), title=STR, description=STR),
        },
    ),
)
async def ask_user_to_choose(ctx: Ctx, a: Json) -> Json:
    return a  # handled by the loop


# --- admin tools (M11) -----------------------------------------------------------------


@tool(
    "open_cart",
    "write",
    "Open a new shared cart (only one can be open).",
    obj(title=STR, target_date=DATE),
    perm="cart:create",
)
async def open_cart(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.cart()
    if cart is not None:
        raise ToolError(f"There's already an open cart: {_cart_name(cart)}.")
    body = {k: str(a[k]).strip() for k in ("title", "target_date") if a.get(k)}
    label = body.get("title") or "a new cart"
    when = f" for {body['target_date']}" if body.get("target_date") else ""
    return Planned(
        "POST",
        "/carts",
        body,
        f"Open {label}{when}. Everyone gets a message",
        f"Opened {label}",
    )


async def _pending(ctx: Ctx, request_id: Any) -> tuple[Json, Json]:
    cart = await ctx.open_cart()
    return cart, _find_request(cart, int(request_id or 0))


@tool(
    "resolve_request",
    "write",
    "Approve an item request as an existing catalog product.",
    obj(("request_id", "product_id"), request_id=INT, product_id=INT),
    perm="request:resolve",
)
async def resolve_request(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _pending(ctx, a.get("request_id"))
    p = await _active_product(ctx, a.get("product_id"))
    return Planned(
        "POST",
        f"/carts/{cart['id']}/requests/{r['id']}/resolve",
        {"product_id": p["id"]},
        f"Add “{r['req_name']}” as {r['quantity']} x {p['name']} "
        f"({ctx.money(p['price'])} each)",
        f"Added “{r['req_name']}” as {p['name']}",
    )


def _product_fields(a: Json) -> tuple[Json, str, float]:
    """(body without the shop, name, price) for a new catalog product."""
    name = str(a.get("name") or "").strip()[:150]
    if not name:
        raise ToolError("The new product needs a name.")
    try:
        price = float(a.get("price"))
    except (TypeError, ValueError):
        raise ToolError("The new product needs a price.") from None
    product: Json = {"name": name, "price": f"{price:.2f}"}
    product.update({k: str(a[k]).strip() for k in ("url", "sku") if a.get(k)})
    return product, name, price


async def _vendors(ctx: Ctx) -> list[Json]:
    return (await ctx.api("GET", "/vendors", params={"limit": 200}))["items"]


async def _vendor(ctx: Ctx, vendor_id: Any) -> Json:
    try:
        vid = int(vendor_id)
    except (TypeError, ValueError):
        raise ToolError("Say which shop sells it.") from None
    v = next((v for v in await _vendors(ctx) if v["id"] == vid), None)
    if v is None:
        raise ToolError("That shop isn't in the catalog.")
    return v


@tool(
    "add_product",
    "write",
    "Add a new product to the catalog, at a shop already in the catalog.",
    obj(
        ("name", "price", "vendor_id"),
        name=STR,
        price=MONEY,
        vendor_id=INT,
        url=STR,
        sku=STR,
    ),
    perm="catalog:manage",
)
async def add_product(ctx: Ctx, a: Json) -> Planned:
    product, name, price = _product_fields(a)
    v = await _vendor(ctx, a.get("vendor_id"))
    return Planned(
        "POST",
        "/products",
        {**product, "vendor_id": v["id"]},
        f"Add {name} at {v['name']} for {ctx.money(price)} to the catalog",
        f"Added {name} to the catalog",
    )


# A form per tool of the same name (src/forms.py), with the permission it needs.
FORMS = {"request_item": "request:create", "add_product": "catalog:manage"}


async def form_data(ctx: Ctx, name: str) -> Json:
    """What a form shows that changes: the shop list for add_product."""
    if name != "add_product":
        return {}
    vendors = [v for v in await _vendors(ctx) if v.get("is_active", True)]
    if not vendors:
        raise ToolError("There are no shops in the catalog yet. Add one first.")
    return {"vendors": [{"id": str(v["id"]), "title": v["name"][:30]} for v in vendors]}


@tool(
    "open_form",
    "read",
    "Send a form to fill in, instead of asking for the details one by one. "
    "request_item: ask an Admin for something not in the catalog. add_product: add a "
    "product to the catalog. Then say in one short line that the form is below.",
    obj(("form",), form={"type": "string", "enum": list(FORMS)}),
    allowed=lambda who: any(who.can(p) for p in FORMS.values()),
)
async def open_form(ctx: Ctx, a: Json) -> Json:
    name = str(a.get("form") or "")
    if name not in FORMS or not ctx.who.can(FORMS[name]):
        raise ToolError("That form isn't available.")
    if ctx.send_form is None:
        raise ToolError("Forms aren't available. Ask for the details in the chat.")
    await ctx.send_form(name, await form_data(ctx, name))
    return {"status": "form_sent"}


@tool(
    "resolve_request_new_product",
    "write",
    "Approve an item request by creating a new catalog product (and, if needed, a "
    "new shop) for it.",
    obj(
        ("request_id", "name", "price"),
        request_id=INT,
        name=STR,
        price=MONEY,
        vendor_id=INT,
        new_vendor_name=STR,
        url=STR,
        sku=STR,
    ),
    allowed=lambda who: who.can("request:resolve") and who.can("catalog:manage"),
)
async def resolve_request_new_product(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _pending(ctx, a.get("request_id"))
    product, name, price = _product_fields(a)
    if a.get("vendor_id"):
        v = await _vendor(ctx, a["vendor_id"])
        product["vendor_id"], shop = v["id"], v["name"]
    elif str(a.get("new_vendor_name") or "").strip():
        shop = str(a["new_vendor_name"]).strip()[:100]
        product["new_vendor"] = {"name": shop}
        shop += " (new shop)"
    else:
        raise ToolError("Say which shop sells it.")
    return Planned(
        "POST",
        f"/carts/{cart['id']}/requests/{r['id']}/resolve",
        {"new_product": product},
        f"Create {name} at {shop} for {ctx.money(price)} and add “{r['req_name']}” "
        f"as {r['quantity']} of it",
        f"Created {name} and added “{r['req_name']}”",
    )


@tool(
    "reject_request",
    "write",
    "Reject an item request, with a short reason for the member.",
    obj(("request_id", "reason"), request_id=INT, reason=STR),
    perm="request:resolve",
)
async def reject_request(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _pending(ctx, a.get("request_id"))
    reason = str(a.get("reason") or "").strip()[:500]
    if not reason:
        raise ToolError("Give a short reason for the member.")
    return Planned(
        "POST",
        f"/carts/{cart['id']}/requests/{r['id']}/reject",
        {"reason": reason},
        f"Reject “{r['req_name']}” because: {reason}",
        f"Rejected “{r['req_name']}”",
    )


@tool(
    "list_vendors",
    "read",
    "Shops in the catalog.",
    obj(query=STR),
    perm="catalog:read",
)
async def list_vendors(ctx: Ctx, a: Json) -> Json:
    vendors = (await ctx.api("GET", "/vendors", params={"limit": 200}))["items"]
    q = str(a.get("query") or "").casefold()
    return {
        "vendors": [
            {"vendor_id": v["id"], "name": v["name"]}
            for v in vendors
            if q in v["name"].casefold()
        ][:20]
    }


@tool(
    "checkout",
    "write",
    "Check out (order) the open cart. All item requests must be decided first.",
    obj(("cart_id",), cart_id=INT),
    perm="cart:checkout",
)
async def checkout(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    if int(a.get("cart_id") or cart["id"]) != cart["id"]:
        raise ToolError("Only the open cart can be checked out.")
    if n := len(cart["pending_requests"]):
        raise ToolError(texts.ERRORS["requests_pending"].format(n=n))
    s = await ctx.api("GET", f"/carts/{cart['id']}/summary")
    if not s["vendors"]:
        raise ToolError(texts.ERRORS["cart_empty"])
    shops = "\n".join(
        f"- {v['vendor']['name']}: {ctx.money(v['subtotal'])}" for v in s["vendors"]
    )
    return Planned(
        "POST",
        f"/carts/{cart['id']}/checkout",
        None,
        f"Check out {_cart_name(cart)}:\n{shops}\nTotal {ctx.money(s['grand_total'])}. "
        "Everyone gets a message",
        f"Checked out {_cart_name(cart)}",
    )


@tool(
    "send_order_summary",
    "read",
    "Send the order list of a cart as a CSV file in this chat (one shop or all).",
    obj(("cart_id",), cart_id=INT, vendor_id=INT),
    perm="order:export",
)
async def send_order_summary(ctx: Ctx, a: Json) -> Json:
    cart_id = int(a.get("cart_id") or 0)
    params = {"vendor_id": int(a["vendor_id"])} if a.get("vendor_id") else None
    data = await ctx.api("GET", f"/carts/{cart_id}/summary.csv", params=params)
    if ctx.send_document is None:
        raise ToolError("I can't send files here.")
    await ctx.send_document(data, f"cart-{cart_id}.csv", "Order list")
    return {"status": "file sent to the chat"}


@tool(
    "add_vendor_note",
    "write",
    "Record a shop's order number and/or a note on an ordered cart.",
    obj(("cart_id", "vendor_id"), cart_id=INT, vendor_id=INT, order_ref=STR, note=STR),
    perm="cart:checkout",
)
async def add_vendor_note(ctx: Ctx, a: Json) -> Planned:
    body: Json = {"vendor_id": int(a.get("vendor_id") or 0)}
    if a.get("order_ref"):
        body["vendor_order_ref"] = str(a["order_ref"]).strip()[:100]
    if a.get("note"):
        body["note"] = str(a["note"]).strip()
    if len(body) == 1:
        raise ToolError("Say the order number or the note.")
    what = ", ".join(str(v) for k, v in body.items() if k != "vendor_id")
    return Planned(
        "POST",
        f"/carts/{int(a.get('cart_id') or 0)}/vendor-notes",
        body,
        f"Save on the order: {what}",
        "Saved the note",
    )


@tool(
    "list_join_requests",
    "read",
    "People waiting to join the household chat.",
    perm="user:approve",
)
async def list_join_requests(ctx: Ctx, a: Json) -> Json:
    page = await ctx.api("GET", "/users/join-requests", params={"status": "pending"})
    return {
        "waiting": [
            {
                "user": {"id": u["id"], "name": f"{u['fname']} {u['lname']}"},
                "asked_at": (u.get("requested_at") or "")[:10],
            }
            for u in page["items"]
        ]
    }


@tool(
    "decide_join_request",
    "write",
    "Approve or deny someone waiting to join.",
    obj(("user_id", "approve"), user_id=INT, approve={"type": "boolean"}),
    perm="user:approve",
)
async def decide_join_request(ctx: Ctx, a: Json) -> Planned:
    uid = int(a.get("user_id") or 0)
    page = await ctx.api("GET", "/users/join-requests", params={"status": "pending"})
    u = next((u for u in page["items"] if u["id"] == uid), None)
    if u is None:
        raise ToolError("That person isn't waiting any more.")
    name = f"{u['fname']} {u['lname']}"
    verb = "Approve" if a.get("approve") else "Deny"
    return Planned(
        "POST",
        f"/users/{uid}/{'approve' if a.get('approve') else 'deny'}",
        None,
        f"{verb} {name}"
        + (
            ". Approve only adults outside the EEA, UK and Switzerland"
            if a.get("approve")
            else ""
        ),
        f"{'Approved' if a.get('approve') else 'Denied'} {name}",
    )


@tool(
    "spending_summary",
    "read",
    "Spending over time, top products and spend per shop.",
    obj(**{"from": DATE, "to": DATE}),
    perm="analytics:view",
)
async def spending_summary(ctx: Ctx, a: Json) -> Json:
    params = {k: a[k] for k in ("from", "to") if a.get(k)}
    trends = await ctx.api("GET", "/analytics/trends", params=params)
    top = await ctx.api("GET", "/analytics/top-products", params={**params, "limit": 5})
    shops = await ctx.api("GET", "/analytics/vendors", params=params)
    return {
        "by_month": [
            {"month": t["label"], "spend": ctx.money(t["spend"])}
            for t in trends["items"]
        ][-6:],
        "top_products": [
            {
                "product": t["product_name"],
                "quantity": t["quantity"],
                "spend": ctx.money(t["spend"]),
            }
            for t in top["items"]
        ],
        "by_shop": [
            {"vendor": v["vendor_name"], "spend": ctx.money(v["spend"])}
            for v in shops["items"]
        ],
    }


@tool(
    "send_console_link",
    "read",
    "Send the Admin a one-time link to set up their web console login.",
    allowed=admin_level,
)
async def send_console_link(ctx: Ctx, a: Json) -> Json:
    if ctx.send_console_link is None:
        raise ToolError("I can't send the link here.")
    await ctx.send_console_link()  # the URL never enters the model's context
    return {"status": "link sent to the chat"}


@tool(
    "cancel_cart",
    "write",
    "Cancel the open cart without ordering it.",
    obj(("cart_id",), cart_id=INT),
    perm="cart:delete",
)
async def cancel_cart(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.open_cart()
    if int(a.get("cart_id") or cart["id"]) != cart["id"]:
        raise ToolError("Only the open cart can be cancelled.")
    return Planned(
        "POST",
        f"/carts/{cart['id']}/cancel",
        None,
        f"Cancel {_cart_name(cart)} without ordering it",
        f"Cancelled {_cart_name(cart)}",
    )


def explain(e: ApiError) -> str:
    """Backend errors in plain words (design 7.12)."""
    if e.code in texts.ERRORS:
        return texts.ERRORS[e.code]
    if e.status == 403:
        return texts.NO_PERMISSION
    if e.status == 404:
        return texts.ERRORS["item_gone"]
    if e.status == 422:
        fields = e.error.get("fields") or {}
        first = next(iter(fields.values()), None) if isinstance(fields, dict) else None
        return f"That didn't work: {first or e.message or 'some details are invalid'}."
    return e.message or texts.ERRORS["server"]
