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
from src.agent.pseudonyms import Names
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
    group: str | None = None  # the cart it goes to, to group several changes (6.2)
    line: str | None = None  # the summary without the cart, shown under its group


@dataclass
class Ctx:
    """Everything a tool may use while handling one message."""

    api: Callable[..., Awaitable[Any]]  # (method, path, **kw) with the member's token
    who: Identity
    currency: str
    send_document: Callable[[bytes, str, str], Awaitable[None]] | None = None
    send_console_link: Callable[[], Awaitable[None]] | None = None
    send_form: Callable[[str, Json], Awaitable[None]] | None = None  # None: forms off
    names: Names | None = None  # set when results go to the model (7.14)
    _carts: list[Json] | None = None

    def money(self, amount: Any) -> str:
        return money(amount, self.currency)

    def person(self, ref: Json | None) -> str:
        """A person in text the model reads: a token, never the name (7.14)."""
        if not ref:
            return "someone"
        if self.names is not None:
            return self.names.remember(ref["id"], ref.get("name", ""))
        return _fname(ref)

    def label(self, title: str | None, owner: Json) -> str:
        """A cart for text the model reads: "Groceries ([[M3]])". A default title
        ("Ravi's cart") holds the owner's first name, which becomes the token."""
        title, fname = title or "a cart", _fname(owner)
        if fname in title:
            return title.replace(fname, self.person(owner))
        return f"{title} ({self.person(owner)})"

    async def carts(self) -> list[Json]:
        """The open carts (one per owner, own first), read once per message."""
        if self._carts is None:
            self._carts = await self.api("GET", "/carts/open")
        return self._carts

    async def run_cart(self, cart_id: Any = None) -> Json:
        """The open cart the caller acts on: their own, or (cart:manage_all) the one
        with cart_id (FR-BOT-19)."""
        carts = await self.carts()
        if cart_id:
            cart = next((c for c in carts if c["id"] == int(cart_id)), None)
            if cart is None:
                raise ToolError("That cart isn't open.")
            self.check_runs(cart)
            return cart
        cart = next((c for c in carts if _owns(self, c)), None)
        if cart is None:
            raise ToolError(texts.ERRORS["no_own_cart"])
        return cart

    def check_runs(self, cart: Json) -> None:
        if not _owns(self, cart) and not self.who.can("cart:manage_all"):
            raise ToolError(
                texts.ERRORS["not_cart_owner"].format(owner=self.person(cart["owner"]))
            )


def _owns(ctx: Ctx, cart: Json) -> bool:
    return cart["owner"]["id"] == ctx.who.user_id


def _fname(ref: Json) -> str:
    return (ref.get("name") or "").split(" ")[0] or "someone"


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
        "vendor_id": r.get("req_vendor_id"),
        "owner": r["owner"],
        "mine": r["owner"]["id"] == ctx.who.user_id,
        "you_can_change": r["can_edit"],
    }


def _all_lines(cart: Json) -> list[tuple[Json, str]]:
    return [(i, g["vendor"]["name"]) for g in cart["vendors"] for i in g["items"]]


def _find_line(carts: list[Json], item_id: Any) -> tuple[Json, Json]:
    """(cart, line) across the open carts; ids are unique."""
    for cart in carts:
        for item, _ in _all_lines(cart):
            if item["id"] == int(item_id or 0):
                return cart, item
    raise ToolError(texts.ERRORS["item_gone"])


async def _find_request(ctx: Ctx, request_id: Any) -> tuple[Json | None, Json]:
    """(cart, request) across the open carts, else (None, request) on the triage
    list."""
    rid = int(request_id or 0)
    for cart in await ctx.carts():
        for r in cart["pending_requests"]:
            if r["id"] == rid:
                return cart, r
    if ctx.who.can("request:create"):
        for r in await ctx.api("GET", "/requests/triage"):
            if r["id"] == rid:
                return None, r
    raise ToolError(texts.ERRORS["item_gone"])


def _request_path(cart: Json | None, r: Json) -> str:
    return (
        f"/carts/{cart['id']}/requests/{r['id']}"
        if cart
        else f"/requests/triage/{r['id']}"
    )


def _cart_name(cart: Json) -> str:
    """The cart for the member (summaries): "Groceries (Pooja)"."""
    title, fname = cart.get("title") or "a cart", _fname(cart["owner"])
    return title if fname in title else f"{title} ({fname})"


def _cart_group(cart: Json) -> str:
    """The heading of a cart's lines in a confirmation (FR-CART-13)."""
    when = f", target {cart['target_date']}" if cart.get("target_date") else ""
    return f"{cart.get('title') or 'Cart'} ({_fname(cart['owner'])}{when})"


def _cart_head(ctx: Ctx, cart: Json) -> Json:
    return {
        "cart_id": cart["id"],
        "title": ctx.label(cart.get("title"), cart["owner"]),
        "yours": _owns(ctx, cart),
        "target_date": cart.get("target_date"),
    }


# --- member tools (M10) ----------------------------------------------------------------


@tool(
    "get_carts",
    "read",
    "The open carts. There is one per Admin, holding that Admin's shops. Without "
    "cart_id: each cart with the member's own lines and requests in it, plus their "
    "requests waiting on the triage list. With cart_id: that cart in full.",
    obj(cart_id=INT),
    perm="cart:read",
)
async def get_carts(ctx: Ctx, a: Json) -> Json:
    carts = await ctx.carts()
    if a.get("cart_id"):
        cart = next((c for c in carts if c["id"] == int(a["cart_id"])), None)
        if cart is None:
            raise ToolError("That cart isn't open.")
        return {
            "cart": _cart_head(ctx, cart),
            "lines": [_line(ctx, i, v) for i, v in _all_lines(cart)],
            "pending_requests": [_request(ctx, r) for r in cart["pending_requests"]],
            "estimated_total": ctx.money(cart["totals"]["estimated_cost"]),
        }
    out: Json = {
        "open_carts": [
            {
                **_cart_head(ctx, c),
                "item_count": c["totals"]["items"],
                "my_lines": [
                    x for x in (_line(ctx, i, v) for i, v in _all_lines(c)) if x["mine"]
                ],
                "my_requests": [
                    _request(ctx, r)
                    for r in c["pending_requests"]
                    if r["owner"]["id"] == ctx.who.user_id
                ],
            }
            for c in carts
        ]
    }
    if not carts:
        out["note"] = texts.ERRORS["no_open_cart"]
    if ctx.who.can("request:create"):
        out["my_requests_on_triage_list"] = [
            _request(ctx, r)
            for r in await ctx.api("GET", "/requests/triage")
            if r["owner"]["id"] == ctx.who.user_id
        ]
    return out


@tool(
    "search_products",
    "read",
    "Search the household catalog by words in the product name. Returns at most 10, "
    "each with the cart it goes to and whether that cart is open.",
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
                "cart": p["cart"]
                and {
                    "title": ctx.label(p["cart"]["title"], p["cart"]["owner"]),
                    "open": p["cart"]["open_cart_id"] is not None,
                },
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


def _not_open(ctx: Ctx, what: str, title: str | None, owner: Json) -> ToolError:
    return ToolError(
        texts.ERRORS["cart_not_open"].format(what=what, cart=ctx.label(title, owner))
    )


@tool(
    "add_item",
    "write",
    "Add a catalog product for the member. It goes to the cart of the Admin who owns "
    "its shop (adds to their existing quantity if it's already there).",
    obj(("product_id", "quantity"), product_id=INT, quantity=QTY),
    perm="cart:edit_own",
)
async def add_item(ctx: Ctx, a: Json) -> Planned:
    p = await _active_product(ctx, a.get("product_id"))
    qty = _qty(a)
    route = p.get("cart")
    if route is None:
        raise ToolError(texts.ERRORS["vendor_unowned"])
    cart = next(
        (c for c in await ctx.carts() if c["id"] == route["open_cart_id"]), None
    )
    if cart is None:
        raise _not_open(ctx, p["name"], route["title"], route["owner"])
    mine = [
        i
        for i, _ in _all_lines(cart)
        if i["product"]["id"] == p["id"] and i["owner"]["id"] == ctx.who.user_id
    ]
    total = f" (you'll have {qty + mine[0]['quantity']})" if mine else ""
    line = f"{qty} x {p['name']} ({ctx.money(p['price'])} each){total}"
    return Planned(
        "POST",
        "/items",
        {"product_id": p["id"], "quantity": qty, "expect_cart_id": cart["id"]},
        f"Add {line} to {_cart_group(cart)}",
        f"Added {qty} x {p['name']} to {cart.get('title') or 'the cart'}",
        group=_cart_group(cart),
        line=line,
    )


@tool(
    "change_item_quantity",
    "write",
    "Set the quantity of one line in an open cart (the member's own, or anyone's "
    "in their own cart for Admins).",
    obj(("item_id", "quantity"), item_id=INT, quantity=QTY),
    perm="cart:edit_own",
)
async def change_item_quantity(ctx: Ctx, a: Json) -> Planned:
    cart, item = _find_line(await ctx.carts(), a.get("item_id"))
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
        group=_cart_group(cart),
    )


@tool(
    "remove_item",
    "write",
    "Remove one line from an open cart (the member's own, or anyone's in their own "
    "cart for Admins).",
    obj(("item_id",), item_id=INT),
    perm="cart:edit_own",
)
async def remove_item(ctx: Ctx, a: Json) -> Planned:
    cart, item = _find_line(await ctx.carts(), a.get("item_id"))
    if not item["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    name = f"{item['quantity']} x {item['product']['name']}"
    return Planned(
        "DELETE",
        f"/carts/{cart['id']}/items/{item['id']}",
        None,
        f"Remove {name} from {_cart_name(cart)}",
        f"Removed {name}",
        group=_cart_group(cart),
    )


REQUEST_FIELDS = {
    "description": "req_description",
    "brand": "req_brand",
    "url": "req_url",
    "estimated_price": "req_estimated_price",
    "notes": "req_notes",
}
REQUEST_PROPS = {
    "description": STR,
    "brand": STR,
    "url": STR,
    "estimated_price": MONEY,
    "notes": STR,
}
NOT_SURE = "not_sure"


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
        for label, api in (("brand", "req_brand"), ("about", "req_estimated_price"))
        if body.get(api)
    ]
    return f" ({', '.join(bits)})" if bits else ""


async def _vendor_cart(ctx: Ctx, vendor: Json, what: str) -> Json:
    """The open cart a vendor's requests go to, or a ToolError saying why not."""
    owner = vendor.get("owner")
    if owner is None:
        raise ToolError(texts.ERRORS["vendor_unowned"])
    cart = next((c for c in await ctx.carts() if c["owner"]["id"] == owner["id"]), None)
    if cart is None:
        raise _not_open(ctx, what, f"the cart for {vendor['name']}", owner)
    return cart


@tool(
    "request_item",
    "write",
    "Add something that isn't in the catalog. vendor: the vendor_id of the shop "
    "that sells it (suggest one from list_vendors): it goes straight into that "
    "shop's cart, no approval, and needs its price. Or not_sure to put it on the "
    "list for an Admin to place; then optional details help the Admin find it.",
    obj(
        ("name", "quantity", "vendor"),
        name=STR,
        quantity=QTY,
        vendor={**STR, "description": f"a vendor_id, or {NOT_SURE}"},
        price={**MONEY, "description": "unit price; required with a shop"},
        **REQUEST_PROPS,
    ),
    perm="request:create",
)
async def request_item(ctx: Ctx, a: Json) -> Planned:
    name = str(a.get("name") or "").strip()
    if not name:
        raise ToolError("The request needs a name.")
    qty = _qty(a)
    body = {"req_name": name[:150], "quantity": qty, **_request_body(a)}
    what = f"{qty} x “{name}”{_details(body)}"
    pick = str(a.get("vendor") or "").strip()
    if not pick and "preferred_vendor" in a:  # the form's free-text shop (design 6.4)
        shop = str(a["preferred_vendor"] or "").casefold().strip()
        v = next(
            (
                v
                for v in await _vendors(ctx)
                if v["name"].casefold() == shop and v.get("owner")
            ),
            None,
        )
        pick = str(v["id"]) if v else NOT_SURE
    if not pick:
        raise ToolError("Say which shop should sell it (list_vendors), or not_sure.")
    if pick.casefold().replace(" ", "_") == NOT_SURE:
        return Planned(
            "POST",
            "/requests",
            {**body, "vendor_id": None},
            f"Ask for {what}, on the list for an Admin to place",
            f"Asked for {qty} x “{name}”. An Admin will place it or let you know",
        )
    v = await _vendor(ctx, pick)
    cart = await _vendor_cart(ctx, v, f"“{name}”")
    # A product has no brand or description: they go in its name (as the API does).
    full = name
    brand, about = body.get("req_brand"), body.get("req_description")
    if brand and brand.casefold() not in full.casefold():
        full = f"{brand} {full}"
    if about:
        full = f"{full} ({about})"
    full = full[:150]
    page = await ctx.api("GET", "/products", params={"q": full, "limit": 50})
    known = next(
        (
            p
            for p in page["items"]
            if p["vendor"]["id"] == v["id"] and p["name"].casefold() == full.casefold()
        ),
        None,
    )
    if known:  # already in the catalog: added at the catalog's price
        add = {"product_id": known["id"]}
        price = known["price"]
    else:
        price = a.get("price")
        if price in (None, ""):
            price = a.get("estimated_price")  # the form sends the estimate
        if price in (None, ""):
            raise ToolError(f"What does “{name}” cost at {v['name']}?")
        item = {"vendor_id": v["id"], "name": full, "price": str(price)}
        if body.get("req_url"):
            item["url"] = body["req_url"]
        add = {"new_product": item}
    what = f"{qty} x “{full}” at {ctx.money(price)} each"
    return Planned(
        "POST",
        "/items",
        {**add, "quantity": qty, "expect_cart_id": cart["id"]},
        f"Add {what} — {v['name']}, to {_cart_group(cart)}",
        f"Added {qty} x “{full}” to {cart.get('title') or 'the cart'}",
        group=_cart_group(cart),
        line=f"Add: {what} — {v['name']}",
    )


async def _own_request(ctx: Ctx, request_id: Any) -> tuple[Json | None, Json]:
    cart, r = await _find_request(ctx, request_id)
    if not r["can_edit"]:
        raise ToolError(texts.ERRORS["not_yours"])
    return cart, r


@tool(
    "edit_request",
    "write",
    "Change a pending item request of the member's (not its shop).",
    obj(("request_id",), request_id=INT, name=STR, quantity=QTY, **REQUEST_PROPS),
    perm="request:create",
)
async def edit_request(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _own_request(ctx, a.get("request_id"))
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
        _request_path(cart, r),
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
    cart, r = await _own_request(ctx, a.get("request_id"))
    return Planned(
        "DELETE",
        _request_path(cart, r),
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
    "Open the Admin's own cart, for the shops they own (one open cart per Admin).",
    obj(title=STR, target_date=DATE),
    perm="cart:create",
)
async def open_cart(ctx: Ctx, a: Json) -> Planned:
    cart = next((c for c in await ctx.carts() if _owns(ctx, c)), None)
    if cart is not None:
        raise ToolError(f"Your cart {cart.get('title') or ''} is already open.")
    body = {k: str(a[k]).strip() for k in ("title", "target_date") if a.get(k)}
    label = body.get("title") or "your cart"
    when = f" for {body['target_date']}" if body.get("target_date") else ""
    return Planned("POST", "/carts", body, f"Open {label}{when}", f"Opened {label}")


async def _pending(ctx: Ctx, request_id: Any) -> tuple[Json, Json]:
    """A pending request in a cart the caller runs."""
    cart, r = await _find_request(ctx, request_id)
    if cart is None:
        raise ToolError(texts.ERRORS["in_triage"])
    ctx.check_runs(cart)
    return cart, r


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
        vid = int(str(vendor_id).strip())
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
    "Reject an item request (in your cart or on the triage list), with a short "
    "reason for the member.",
    obj(("request_id", "reason"), request_id=INT, reason=STR),
    perm="request:resolve",
)
async def reject_request(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _find_request(ctx, a.get("request_id"))
    if cart is not None:
        ctx.check_runs(cart)
    reason = str(a.get("reason") or "").strip()[:500]
    if not reason:
        raise ToolError("Give a short reason for the member.")
    return Planned(
        "POST",
        f"{_request_path(cart, r)}/reject",
        {"reason": reason},
        f"Reject “{r['req_name']}” because: {reason}",
        f"Rejected “{r['req_name']}”",
    )


@tool(
    "list_vendors",
    "read",
    "Shops in the catalog, each with the Admin who owns it (their cart gets its "
    "items) and whether that cart is open.",
    obj(query=STR),
    perm="catalog:read",
)
async def list_vendors(ctx: Ctx, a: Json) -> Json:
    open_owners = {c["owner"]["id"] for c in await ctx.carts()}
    q = str(a.get("query") or "").casefold()
    return {
        "vendors": [
            {
                "vendor_id": v["id"],
                "name": v["name"],
                "owner": v.get("owner"),
                "cart_open": bool(v.get("owner")) and v["owner"]["id"] in open_owners,
            }
            for v in await _vendors(ctx)
            if q in v["name"].casefold()
        ][:20]
    }


@tool(
    "list_triage",
    "read",
    "Item requests on the triage list: the member wasn't sure which shop, so an "
    "Admin places them with route_request (or rejects them).",
    perm="request:resolve",
)
async def list_triage(ctx: Ctx, a: Json) -> Json:
    return {
        "triage": [_request(ctx, r) for r in await ctx.api("GET", "/requests/triage")]
    }


@tool(
    "route_request",
    "write",
    "Move an item request from your cart or the triage list to the cart of the Admin "
    "who owns a shop (to: a vendor_id), or back to the triage list (to: triage).",
    obj(("request_id", "to"), request_id=INT, to=STR),
    perm="request:resolve",
)
async def route_request(ctx: Ctx, a: Json) -> Planned:
    cart, r = await _find_request(ctx, a.get("request_id"))
    if cart is not None:
        ctx.check_runs(cart)
    what = f"“{r['req_name']}” (x{r['quantity']})"
    to = str(a.get("to") or "").strip()
    if to.casefold() == "triage":
        if cart is None:
            raise ToolError("It's already on the triage list.")
        return Planned(
            "POST",
            f"{_request_path(cart, r)}/route",
            {"vendor_id": None},
            f"Move {what} back to the triage list",
            f"Moved “{r['req_name']}” to the triage list",
        )
    v = await _vendor(ctx, to)
    dest = await _vendor_cart(ctx, v, what)
    if cart is not None and dest["id"] == cart["id"]:
        raise ToolError(f"It's already in that cart ({v['name']}).")
    mine = " your" if _owns(ctx, dest) else ""
    return Planned(
        "POST",
        f"{_request_path(cart, r)}/route",
        {"vendor_id": v["id"]},
        f"Move {what} to{mine} {_cart_name(dest)} ({v['name']})",
        f"Moved “{r['req_name']}” to {_cart_name(dest)}"
        + (
            ". It's in your cart as a request; resolve it when you're ready"
            if mine
            else ""
        ),
    )


@tool(
    "checkout",
    "write",
    "Check out (order) your open cart. All item requests in it must be decided "
    "first. cart_id only for Superadmins checking out another Admin's cart.",
    obj(cart_id=INT),
    perm="cart:checkout",
)
async def checkout(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.run_cart(a.get("cart_id"))
    if n := len(cart["pending_requests"]):
        raise ToolError(texts.ERRORS["requests_pending"].format(n=n))
    s = await ctx.api("GET", f"/carts/{cart['id']}/summary")
    if not s["vendors"]:
        raise ToolError(texts.ERRORS["cart_empty"])
    shops = "\n".join(
        f"- {v['vendor']['name']}: {ctx.money(v['subtotal'])}" for v in s["vendors"]
    )
    whose = "" if _owns(ctx, cart) else " (not your cart)"
    return Planned(
        "POST",
        f"/carts/{cart['id']}/checkout",
        None,
        f"Check out {_cart_name(cart)}{whose}:\n{shops}\nTotal {ctx.money(s['grand_total'])}",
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
    "Cancel an open cart without ordering it (your own, or cart_id).",
    obj(cart_id=INT),
    perm="cart:delete",
)
async def cancel_cart(ctx: Ctx, a: Json) -> Planned:
    cart = await ctx.run_cart(a.get("cart_id"))
    whose = "" if _owns(ctx, cart) else " (not your cart)"
    return Planned(
        "POST",
        f"/carts/{cart['id']}/cancel",
        None,
        f"Cancel {_cart_name(cart)}{whose} without ordering it",
        f"Cancelled {_cart_name(cart)}",
    )


def explain(e: ApiError, person: Callable[[Json | None], str] | None = None) -> str:
    """Backend errors in plain words (design 7.12). `person` names people: tokens
    when the text goes to the model, first names when it goes to the member."""
    person = person or (lambda ref: _fname(ref) if ref else "someone")
    if e.code == "cart_not_open" and e.error.get("owner"):
        owner, title = e.error["owner"], e.error.get("title") or "a cart"
        fname = _fname(owner)
        cart = (
            title.replace(fname, person(owner))
            if fname in title
            else f"{title} ({person(owner)})"
        )
        return texts.ERRORS["cart_not_open"].format(what="That", cart=cart)
    if e.code == "cart_changed":
        return texts.ERRORS["cart_changed"].format(
            title=e.error.get("title") or "another cart"
        )
    if e.code == "already_handled":
        by = e.error.get("handled_by")
        return texts.ERRORS["already_handled"].format(
            action=e.error.get("action") or "handled",
            by=f" by {person(by)}" if by else "",
        )
    if e.code == "not_cart_owner":
        return texts.ERRORS["not_cart_owner"].format(owner="its owner")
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
