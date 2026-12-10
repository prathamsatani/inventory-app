"""Minimal notification dispatcher for M9 (design 7.10; decision of 2026-12-03).

Claims notifications from /internal/outbox and, while the recipient's 24-hour window
is open, sends them as free-form messages: Approve/Deny buttons for join requests,
the welcome text for approvals, plain text for everything else. With the window
closed it reports failed (outside_window_no_template); M11 sends approved utility
templates there instead.
"""

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from src import texts
from src.backend import ApiError, BackendUnavailable
from src.inbound import Deps, join_request_message
from src.logutil import mask
from src.whatsapp.client import Button, WhatsAppError

log = logging.getLogger("bot.outbound")

# Meta's window is 24 h from the user's last message; keep a margin for clock skew
# and the time a send takes.
WINDOW = timedelta(hours=24) - timedelta(minutes=5)
OUTSIDE_WINDOW = "outside_window_no_template"


def render(item: dict[str, Any]) -> tuple[str, list[Button] | None]:
    data = item.get("data") or {}
    kind = item.get("type")
    if kind == "member.join_requested" and isinstance(data.get("user_id"), int):
        return join_request_message(
            str(data.get("name", "Someone")),
            str(data.get("phone", "")),
            data["user_id"],
        )
    if kind == "member.approved":
        fname = data.get("fname") or item["recipient"].get("fname") or "there"
        return texts.WELCOME.format(fname=fname), None
    if kind == "member.denied":
        return texts.DENIED, None
    return item["message"], None


class Dispatcher:
    def __init__(self, deps: Deps):
        self.deps = deps

    async def drain(self) -> int:
        """Claim and send until the outbox is empty (one Lambda invocation, woken by
        a new notification or the 1-minute schedule)."""
        total = 0
        while (n := await self.run_once()) > 0:
            total += n
            if n < self.deps.settings.outbox_batch:
                break
        return total

    async def run(self) -> None:
        """Local development only: poll forever."""
        delay = self.deps.settings.outbox_poll_seconds
        while True:
            try:
                await self.run_once()
                delay = self.deps.settings.outbox_poll_seconds
            except BackendUnavailable as e:
                log.warning("backend unavailable (%s); outbox paused", e)
                delay = min(delay * 2, 60)
            except Exception:
                log.exception("outbox poll failed")
            await asyncio.sleep(delay)

    async def run_once(self) -> int:
        items = await self.deps.backend.outbox_claim(self.deps.settings.outbox_batch)
        for item in items:
            await self.deliver(item)
        return len(items)

    async def window_open(self, phone: str) -> bool:
        last = (self.deps.store.contact(phone) or {}).get("last_inbound_at")
        return last is not None and last > time.time() - WINDOW.total_seconds()

    async def deliver(self, item: dict[str, Any]) -> None:
        phone = item["recipient"]["phone"]
        if not await self.window_open(phone):
            await self._report(item["id"], "failed", error=OUTSIDE_WINDOW)
            return
        body, buttons = render(item)
        try:
            if buttons:
                wa_id = await self.deps.wa.send_buttons(phone, body, buttons)
            else:
                wa_id = await self.deps.wa.send_text(phone, body)
        except WhatsAppError as e:
            log.warning("notification %s to %s failed: %s", item["id"], mask(phone), e)
            await self._report(item["id"], "failed", error=e.detail or str(e.status))
            return
        await self._report(item["id"], "sent", wa_message_id=wa_id)

    async def _report(self, notification_id: int, status: str, **kw) -> None:
        try:
            await self.deps.backend.outbox_result(notification_id, status, **kw)
        except ApiError as e:
            # 409 not_sending: the lease ran out and the row was re-claimed. Rare;
            # at worst the member gets the message twice.
            log.warning(
                "outbox result %s for %s rejected: %s", status, notification_id, e
            )
