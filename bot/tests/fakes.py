"""Fakes so tests never call Meta or the real backend.

FakeWhatsApp records every outbound message. FakeBackend models just enough of the
backend (accounts by phone, join, approve/deny with first-decision-wins, the
notification outbox) to run whole flows.
"""

import itertools
from dataclasses import dataclass, field
from typing import Any

from src.backend import ApiError, BackendUnavailable, Identity
from src.whatsapp.client import Button, WhatsAppError

_ids = itertools.count(1)


@dataclass
class Sent:
    phone: str
    body: str
    buttons: list[Button] | None = None
    id: str = ""

    @property
    def payloads(self) -> list[str]:
        return [b.id for b in self.buttons or []]


class FakeWhatsApp:
    def __init__(self):
        self.sent: list[Sent] = []
        self.read: list[str] = []
        self.fail_next: WhatsAppError | None = None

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

    def to(self, phone: str) -> list[Sent]:
        return [s for s in self.sent if s.phone == phone]

    def clear(self) -> None:
        self.sent.clear()


ADMIN_PERMS = frozenset({"cart:read", "catalog:read", "user:approve", "cart:create"})
MEMBER_PERMS = frozenset({"cart:read", "catalog:read", "cart:edit_own"})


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
