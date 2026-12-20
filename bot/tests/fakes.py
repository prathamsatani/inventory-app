"""Fakes so tests never call Meta or the real backend.

FakeWhatsApp records every outbound message. FakeBackend models just enough of the
backend (accounts by phone, join, approve/deny with first-decision-wins, the
notification outbox) to run whole flows.
"""

import copy
import itertools
import re
from dataclasses import dataclass, field
from typing import Any

from src.agent.llm import Call, Reply
from src.backend import ApiError, BackendUnavailable, Identity
from src.whatsapp.client import Button, Row, WhatsAppError

_ids = itertools.count(1)


@dataclass
class Sent:
    phone: str
    body: str
    buttons: list[Button] | None = None
    id: str = ""
    rows: list[Row] | None = None
    document: tuple[str, bytes] | None = None
    template: tuple[str, list[str], list[str]] | None = None
    flow: tuple[str, dict] | None = None  # (form name, data it shows)

    @property
    def payloads(self) -> list[str]:
        return [b.id for b in self.buttons or []]


class FakeWhatsApp:
    def __init__(self):
        self.sent: list[Sent] = []
        self.read: list[str] = []
        self.fail_next: WhatsAppError | None = None
        self.approved: set[str] = set()  # template names Meta would accept

    def _record(self, s: Sent) -> str:
        if self.fail_next:
            e, self.fail_next = self.fail_next, None
            raise e
        s.id = f"wamid.fake.{next(_ids)}"
        self.sent.append(s)
        return s.id

    async def send_text(self, phone: str, body: str) -> str:
        return self._record(Sent(phone, body))

    async def send_buttons(self, phone: str, body: str, buttons: list[Button]) -> str:
        return self._record(Sent(phone, body, list(buttons)))

    async def mark_read(self, wa_message_id: str) -> None:
        self.read.append(wa_message_id)

    async def send_list(self, phone, body, button, rows):
        return self._record(Sent(phone, body, rows=list(rows)))

    async def send_document(self, phone, data, filename, mime, caption=""):
        return self._record(Sent(phone, caption, document=(filename, data)))

    async def send_template(self, phone, name, params, payloads):
        if name not in self.approved:
            raise WhatsAppError(404, "template not approved")
        return self._record(
            Sent(phone, f"[template {name}]", template=(name, params, payloads))
        )

    async def send_flow(self, phone, body, cta, name, screen, data):
        return self._record(Sent(phone, body, flow=(name, data)))

    async def download_media(self, media_id):
        if media_id == "broken":
            raise WhatsAppError(404, "gone")
        return b"\x89PNG fake", "image/png"

    def to(self, phone: str) -> list[Sent]:
        return [s for s in self.sent if s.phone == phone]

    def clear(self) -> None:
        self.sent.clear()


MEMBER_PERMS = frozenset(
    {
        "user:edit_own",
        "catalog:read",
        "cart:read",
        "cart:edit_own",
        "request:create",
        "history:read",
    }
)
ADMIN_PERMS = MEMBER_PERMS | {
    "catalog:manage",
    "cart:manage_any",
    "request:resolve",
    "cart:create",
    "cart:checkout",
    "order:export",
    "analytics:view",
    "user:approve",
}

FAKE_REPLY = "Hi! (fake model reply)"


def text(t: str) -> Reply:
    return Reply({"role": "model", "parts": [{"text": t}]}, text=t)


def calls(*pairs: tuple[str, dict]) -> Reply:
    cs = [Call(f"c{i}", n, a) for i, (n, a) in enumerate(pairs)]
    return Reply(
        {
            "role": "model",
            "parts": [
                {"function_call": {"id": c.id, "name": c.name, "args": c.args}}
                for c in cs
            ],
        },
        calls=cs,
    )


class FakeLLM:
    """Scripted model: each generate() pops the next Reply (or raises it if it's an
    exception); with nothing scripted it answers FAKE_REPLY. Records every request."""

    def __init__(self):
        self.script: list[Any] = []
        self.requests: list[dict] = []

    def then(self, *replies) -> "FakeLLM":
        self.script.extend(replies)
        return self

    async def generate(self, model, system, contents, tools):
        self.requests.append(
            {
                "model": model,
                "contents": copy.deepcopy(contents),
                "tools": [t["name"] for t in tools],
            }
        )
        if not self.script:
            return text(FAKE_REPLY)
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def last_text(self) -> str:
        """Everything sent to the model in the last request, as one string."""
        return str(self.requests[-1]["contents"])


@dataclass
class FakeUser:
    id: int
    phone: str
    fname: str
    lname: str
    status: str
    permissions: frozenset[str] = MEMBER_PERMS
    decided_by: int | None = None


@dataclass
class FakeBackend:
    users: dict[int, FakeUser] = field(default_factory=dict)
    outbox: list[dict[str, Any]] = field(default_factory=list)
    results: list[tuple] = field(default_factory=list)
    receipts: list[tuple[str, str]] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    down: bool = False
    # A tiny REST state for the agent's tools (`call`).
    products: dict[int, dict] = field(default_factory=dict)
    carts: list[dict] = field(default_factory=list)  # open carts, with "owner": uid
    lines: list[dict] = field(default_factory=list)  # with "cart_id" (default: first)
    requests: list[dict] = field(default_factory=list)  # pending, in carts
    triage: list[dict] = field(default_factory=list)
    rest: list[tuple[str, str, Any]] = field(default_factory=list)
    vendors: list[dict] = field(
        default_factory=lambda: [
            {"id": 1, "name": "Costco", "is_active": True, "owner_id": None}
        ]
    )
    expired_tokens: set[str] = field(default_factory=set)
    fail: dict[str, ApiError] = field(default_factory=dict)  # "POST /path" -> error

    def add(
        self, phone, fname="Ann", lname="Admin", status="active", perms=MEMBER_PERMS
    ):
        u = FakeUser(len(self.users) + 1, phone, fname, lname, status, perms)
        self.users[u.id] = u
        return u

    def _by_phone(self, phone):
        return next((u for u in self.users.values() if u.phone == phone), None)

    def _by_token(self, token):
        return self.users[int(token.removeprefix("tok-"))]

    def _check(self, name):
        self.calls.append(name)
        if self.down:
            raise BackendUnavailable("ConnectError")

    def _notify(self, user_ids, type_, message, data):
        for uid in user_ids:
            u = self.users[uid]
            self.outbox.append(
                {
                    "id": len(self.outbox) + 1,
                    "type": type_,
                    "message": message,
                    "data": data,
                    "entity": {"type": "user", "id": data.get("user_id")},
                    "recipient": {
                        "user_id": u.id,
                        "phone": u.phone,
                        "fname": u.fname,
                        "status": u.status,
                    },
                    "claimed": False,
                }
            )

    async def identify(self, phone):
        self._check("identify")
        u = self._by_phone(phone)
        if u is None:
            return Identity(state="unknown")
        if u.status != "active":
            return Identity(state=u.status)
        return Identity("active", u.id, u.fname, "Role", u.permissions, f"tok-{u.id}")

    async def join(self, phone, fname, lname):
        self._check("join")
        if self._by_phone(phone):
            raise ApiError(409, {"code": "phone_taken", "message": "taken"})
        u = self.add(phone, fname, lname, status="pending")
        approvers = [
            x.id
            for x in self.users.values()
            if "user:approve" in x.permissions and x.status == "active"
        ]
        name = f"{fname} {lname}"
        self._notify(
            approvers,
            "member.join_requested",
            f"{name} ({phone}) asked to join.",
            {"name": name, "phone": phone, "user_id": u.id},
        )
        return u.id

    async def decide_join(self, token, user_id, approve):
        self._check("decide_join")
        actor = self._by_token(token)
        if "user:approve" not in actor.permissions:
            raise ApiError(403, {"code": None, "message": "Forbidden"})
        u = self.users.get(user_id)
        if u is None:
            raise ApiError(404, {"code": None, "message": "User not found."})
        if u.status != "pending":
            d = self.users.get(u.decided_by)
            verb = "approved" if u.status == "active" else "denied"
            raise ApiError(
                409,
                {
                    "code": "not_pending",
                    "message": f"{d.fname} {d.lname} already {verb} this request.",
                    "status": u.status,
                    "decided_by": {"id": d.id, "name": f"{d.fname} {d.lname}"},
                },
            )
        u.status, u.decided_by = ("active" if approve else "denied"), actor.id
        kind = "approved" if approve else "denied"
        self._notify([u.id], f"member.{kind}", f"member {kind}", {"fname": u.fname})
        return {"id": u.id, "fname": u.fname, "lname": u.lname, "status": u.status}

    async def join_requests(self, token, limit=10):
        self._check("join_requests")
        return [
            {
                "id": u.id,
                "fname": u.fname,
                "lname": u.lname,
                "phone_number": u.phone,
                "status": "pending",
            }
            for u in self.users.values()
            if u.status == "pending"
        ][:limit]

    async def outbox_claim(self, limit):
        self._check("outbox_claim")
        out = [n for n in self.outbox if not n["claimed"]][:limit]
        for n in out:
            n["claimed"] = True
        return [{k: v for k, v in n.items() if k != "claimed"} for n in out]

    async def outbox_result(
        self, notification_id, status, wa_message_id=None, error=None
    ):
        self._check("outbox_result")
        self.results.append((notification_id, status, wa_message_id, error))

    async def outbox_status(self, wa_message_id, status):
        self._check("outbox_status")
        self.receipts.append((wa_message_id, status))

    # --- REST for the agent's tools ----------------------------------------------------

    def product(self, name, price="3.49", vendor="Costco", active=True, vendor_id=1):
        pid = len(self.products) + 1
        self.products[pid] = {
            "id": pid,
            "name": name,
            "price": price,
            "is_active": active,
            "vendor": {"id": vendor_id, "name": vendor},
        }
        return pid

    def vendor(self, name, owner=None):
        vid = len(self.vendors) + 1
        self.vendors.append(
            {"id": vid, "name": name, "is_active": True, "owner_id": owner}
        )
        return vid

    def open_cart(self, title="Weekly groceries", owner=None, target_date=None):
        """An open cart. Without an owner, an Admin "Pooja" owns it and every
        vendor nobody owns yet."""
        if owner is None:
            owner = self.add("+15550009999", "Pooja", "Admin", perms=ADMIN_PERMS).id
        for v in self.vendors:
            if v["owner_id"] is None:
                v["owner_id"] = owner
        cid = 7 + len(self.carts)
        self.carts.append(
            {
                "id": cid,
                "title": title,
                "target_date": target_date,
                "status": "open",
                "owner": owner,
            }
        )
        return cid

    def _ref(self, uid):
        u = self.users[uid]
        return {"id": u.id, "name": f"{u.fname} {u.lname}"}

    def _cart_of(self, uid):
        return next((c for c in self.carts if c["owner"] == uid), None)

    def _vendor_out(self, v):
        return {
            **{k: x for k, x in v.items() if k != "owner_id"},
            "owner": self._ref(v["owner_id"]) if v["owner_id"] else None,
        }

    def _product_out(self, p):
        v = next(x for x in self.vendors if x["id"] == p["vendor"]["id"])
        cart = None
        if v["owner_id"]:
            c = self._cart_of(v["owner_id"])
            cart = {
                "owner": self._ref(v["owner_id"]),
                "title": c["title"]
                if c
                else f"{self.users[v['owner_id']].fname}'s cart",
                "open_cart_id": c["id"] if c else None,
            }
        return {**p, "cart": cart}

    def _route(self, vendor_id):
        """The open cart for a vendor, or the backend's errors."""
        v = next(x for x in self.vendors if x["id"] == vendor_id)
        if v["owner_id"] is None:
            raise ApiError(422, {"code": "vendor_unowned", "message": "unowned"})
        c = self._cart_of(v["owner_id"])
        if c is None:
            raise ApiError(
                409,
                {
                    "code": "cart_not_open",
                    "message": "not open",
                    "owner": self._ref(v["owner_id"]),
                    "title": "x",
                },
            )
        return c

    def _expect(self, cart, body):
        if body.get("expect_cart_id") not in (None, cart["id"]):
            raise ApiError(
                409,
                {
                    "code": "cart_changed",
                    "message": "changed",
                    "cart_id": cart["id"],
                    "title": cart["title"],
                },
            )

    def _req_out(self, r, me):
        return {
            **r,
            "owner": self._ref(r["owner"]),
            "can_edit": r["owner"] == me.id,
            "added_at": "2026-12-10T10:00:00Z",
            "detail_score": 1,
        }

    def _view(self, me, cart):
        cid = cart["id"]
        mine = [
            ln for ln in self.lines if ln.get("cart_id", self.carts[0]["id"]) == cid
        ]
        groups: dict[str, list] = {}
        for ln in mine:
            p = self.products[ln["product_id"]]
            groups.setdefault(p["vendor"]["name"], []).append(
                {
                    "id": ln["id"],
                    "product": {"id": p["id"], "name": p["name"], "price": p["price"]},
                    "quantity": ln["quantity"],
                    "subtotal": f"{float(p['price']) * ln['quantity']:.2f}",
                    "owner": self._ref(ln["owner"]),
                    "can_edit": ln["owner"] == me.id
                    or "cart:manage_any" in me.permissions,
                    "added_at": "2026-12-10T10:00:00Z",
                    "request": None,
                }
            )
        total = sum(
            float(self.products[ln["product_id"]]["price"]) * ln["quantity"]
            for ln in mine
        )
        return {
            **cart,
            "owner": self._ref(cart["owner"]),
            "created_by": self._ref(cart["owner"]),
            "created_at": "2026-12-10T09:00:00Z",
            "ordered_by": None,
            "ordered_at": None,
            "vendors": [
                {"vendor": {"id": 1, "name": v}, "subtotal": "0", "items": items}
                for v, items in groups.items()
            ],
            "pending_requests": [
                self._req_out(r, me)
                for r in self.requests
                if r.get("cart_id", self.carts[0]["id"]) == cid
            ],
            "totals": {"items": len(mine), "estimated_cost": f"{total:.2f}"},
        }

    def _new_request(self, body, me):
        r = {
            "id": 500 + len(self.requests) + len(self.triage),
            "owner": me.id,
            **{
                k: v
                for k, v in body.items()
                if k not in ("vendor_id", "expect_cart_id")
            },
            "req_vendor_id": body.get("vendor_id"),
        }
        for k in ("req_description", "req_brand", "req_url", "req_notes"):
            r.setdefault(k, None)
        r.setdefault("req_estimated_price", None)
        return r

    async def call(self, method, path, *, token=None, **kw):
        self._check(f"{method} {path}")
        if token in self.expired_tokens:
            self.expired_tokens.discard(token)  # identify hands out a fresh one
            raise ApiError(401, {"code": None, "message": "expired"})
        if f"{method} {path}" in self.fail:
            raise self.fail[f"{method} {path}"]
        me = self._by_token(token)
        body = kw.get("json")
        self.rest.append((method, path, body))
        if method == "GET" and path == "/carts/open":
            own = sorted(self.carts, key=lambda c: c["owner"] != me.id)
            return [self._view(me, c) for c in own]
        if method == "GET" and path == "/vendors":
            items = [self._vendor_out(v) for v in self.vendors]
            return {"items": items, "total": len(items)}
        if method == "POST" and path == "/products":
            if body["vendor_id"] not in [v["id"] for v in self.vendors]:
                raise ApiError(404, {"code": None, "message": "Vendor not found."})
            pid = len(self.products) + 1
            self.products[pid] = {"id": pid, **body}
            return self.products[pid]
        if method == "GET" and path == "/products":
            q = (kw.get("params") or {}).get("q", "").casefold()
            items = [
                self._product_out(p)
                for p in self.products.values()
                if q in p["name"].casefold()
            ]
            return {"items": items, "total": len(items)}
        if m := re.fullmatch(r"/products/(\d+)", path):
            p = self.products.get(int(m[1]))
            if p is None:
                raise ApiError(404, {"code": None, "message": "Not found."})
            return self._product_out(p)
        if method == "POST" and path == "/items":
            if np := body.get("new_product"):  # made on the fly (no approval)
                v = next(x for x in self.vendors if x["id"] == np["vendor_id"])
                pid = self.product(
                    np["name"], np["price"], v["name"], vendor_id=v["id"]
                )
                body = {**body, "product_id": pid}
            p = self.products[body["product_id"]]
            cart = self._route(p["vendor"]["id"])
            self._expect(cart, body)
            for ln in self.lines:
                if (
                    ln["product_id"] == body["product_id"]
                    and ln["owner"] == me.id
                    and ln.get("cart_id", self.carts[0]["id"]) == cart["id"]
                ):
                    ln["quantity"] += body["quantity"]
                    return {"cart": cart, "item": ln}
            ln = {
                "id": len(self.lines) + 100,
                "owner": me.id,
                "cart_id": cart["id"],
                "product_id": body["product_id"],
                "quantity": body["quantity"],
            }
            self.lines.append(ln)
            return {"cart": cart, "item": ln}
        if m := re.fullmatch(r"/carts/\d+/items/(\d+)", path):
            ln = next(x for x in self.lines if x["id"] == int(m[1]))
            if method == "DELETE":
                self.lines.remove(ln)
                return None
            ln.update(body)
            return ln
        if method == "POST" and path == "/requests":
            r = self._new_request(body, me)
            if body["vendor_id"] is None:
                self.triage.append(r)
                return {"cart": None, "request": r}
            cart = self._route(body["vendor_id"])
            self._expect(cart, body)
            r["cart_id"] = cart["id"]
            self.requests.append(r)
            return {"cart": cart, "request": r}
        if method == "GET" and path == "/requests/triage":
            seen = self.triage
            if "request:resolve" not in me.permissions:
                seen = [r for r in seen if r["owner"] == me.id]
            return [self._req_out(r, me) for r in seen]
        if m := re.fullmatch(r"/requests/triage/(\d+)/route", path):
            r = next(x for x in self.triage if x["id"] == int(m[1]))
            cart = self._route(body["vendor_id"])
            self.triage.remove(r)
            self.requests.append(
                {**r, "cart_id": cart["id"], "req_vendor_id": body["vendor_id"]}
            )
            return {"cart": cart, "request": r}
        if m := re.fullmatch(r"/carts/\d+/requests/(\d+)/route", path):
            r = next(x for x in self.requests if x["id"] == int(m[1]))
            self.requests.remove(r)
            if body["vendor_id"] is None:
                self.triage.append({**r, "req_vendor_id": None})
                return {"cart": None, "request": r}
            cart = self._route(body["vendor_id"])
            self.requests.append(
                {**r, "cart_id": cart["id"], "req_vendor_id": body["vendor_id"]}
            )
            return {"cart": cart, "request": r}
        if method == "GET" and (m := re.fullmatch(r"/carts/(\d+)/summary", path)):
            cart = next(c for c in self.carts if c["id"] == int(m[1]))
            view = self._view(me, cart)
            return {
                "cart_id": view["id"],
                "status": view["status"],
                "ordered_at": None,
                "vendors": [
                    {
                        "vendor": g["vendor"],
                        "subtotal": f"{sum(float(i['subtotal']) for i in g['items']):.2f}",
                        "lines": [],
                    }
                    for g in view["vendors"]
                ],
                "grand_total": view["totals"]["estimated_cost"],
            }
        if path == "/auth/console-setup/link":
            return {
                "url": "https://console.example/setup?token=SECRET",
                "expires_in_minutes": 30,
            }
        return {}
