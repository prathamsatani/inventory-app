"""Inbound processing and routing by account state (design 7.1, 7.2).

The webhook only stores each message and queues it on SQS FIFO with the phone as
the message group, so one phone's messages are handled strictly in order and
different phones in parallel (this replaces the Postgres worker and its advisory
locks). Without INBOUND_QUEUE_URL (local development) the webhook handles them in
the background instead.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any

from src import onboarding, texts
from src.backend import ApiError, Backend, BackendUnavailable, Identity
from src.config import Settings
from src.logutil import mask
from src.store import Store
from src.whatsapp.client import Button, WhatsApp, WhatsAppError
from src.whatsapp.webhook import BUTTON, IGNORE, IMAGE, TEXT, VOICE, classify

log = logging.getLogger("bot.inbound")

JOIN_REQUESTS_SHOWN = 5


@dataclass
class Deps:
    settings: Settings
    store: Store
    wa: WhatsApp
    backend: Backend


async def handle(deps: Deps, msg: dict[str, Any]) -> None:
    """One queued message: {"wa_message_id", "phone", "type", "payload"}.

    BackendUnavailable propagates, so SQS delivers the message again later and
    nothing is lost (NFR-REL-4); after a few tries it lands in the dead-letter
    queue. Any other error gets an apology and the message is done.
    """
    try:
        await process(deps, msg)
    except BackendUnavailable:
        raise
    except Exception:
        log.exception("failed to process message %s", msg.get("wa_message_id"))
        await _safe_send(deps.wa, msg["phone"], texts.APOLOGY)


async def _safe_send(wa: WhatsApp, phone: str, body: str) -> None:
    try:
        await wa.send_text(phone, body)
    except WhatsAppError as e:
        log.warning("reply to %s failed: %s", mask(phone), e)


def within_rate_limit(deps: Deps, phone: str) -> bool | None:
    """True: go ahead. None: the first message over the limit (warn once). False:
    ignore (NFR-SEC-11: 20 messages / 5 minutes)."""
    s = deps.settings
    contact = deps.store.contact(phone) or {}
    now = int(time.time())
    start, count = contact.get("rate_window_start"), contact.get("rate_count", 0)
    if start is None or now - start >= s.rate_limit_window_seconds:
        deps.store.save_rate(phone, now, 1)
        return True
    count += 1
    deps.store.save_rate(phone, start, count)
    if count <= s.rate_limit_count:
        return True
    return None if count == s.rate_limit_count + 1 else False


async def process(deps: Deps, msg: dict[str, Any]) -> None:
    kind, value = classify(msg["payload"].get("message") or {})
    if kind == IGNORE:
        return
    allowed = within_rate_limit(deps, msg["phone"])
    if allowed is False:
        return
    wa = deps.wa
    try:
        await wa.mark_read(msg["wa_message_id"])
    except WhatsAppError as e:
        log.info("mark_read failed: %s", e)
    if allowed is None:
        await wa.send_text(msg["phone"], texts.SLOW_DOWN)
        return

    who = await deps.backend.identify(msg["phone"])
    if who.state == "unknown":
        await onboarding.handle(
            deps.store,
            wa,
            deps.backend,
            msg["phone"],
            kind,
            value,
            msg["payload"].get("profile_name"),
        )
    elif who.state == "pending":
        await wa.send_text(msg["phone"], texts.PENDING)
    elif who.state == "denied":
        await wa.send_text(msg["phone"], texts.DENIED)
    elif who.state == "deactivated":
        await wa.send_text(msg["phone"], texts.DEACTIVATED)
    else:
        await _active(deps, msg["phone"], who, kind, value)


async def _active(deps: Deps, phone: str, who: Identity, kind: str, value: str) -> None:
    wa = deps.wa
    if kind == BUTTON:
        action, _, arg = value.partition(":")
        if action in ("approve", "deny") and arg.isdigit():
            await decide(deps, phone, who, int(arg), action == "approve")
        else:
            await wa.send_text(phone, texts.COMING_SOON)  # confirm/pick: M10
    elif kind == VOICE:
        await wa.send_text(phone, texts.VOICE_NOT_SUPPORTED)
    elif kind in (TEXT, IMAGE):
        if who.can("user:approve"):
            await send_join_requests(deps, phone, who)
        await wa.send_text(phone, texts.COMING_SOON)
    else:
        await wa.send_text(phone, texts.UNSUPPORTED)


def join_request_message(
    name: str, phone: str, user_id: int
) -> tuple[str, list[Button]]:
    return (
        texts.JOIN_REQUEST.format(name=name, phone=phone),
        [
            Button(f"approve:{user_id}", texts.BTN_APPROVE),
            Button(f"deny:{user_id}", texts.BTN_DENY),
        ],
    )


async def send_join_requests(deps: Deps, phone: str, who: Identity) -> None:
    """Fallback for an Admin whose 24-hour window had closed when the request came
    (no templates before M11): show what's waiting whenever they write."""
    items = await deps.backend.join_requests(who.token, limit=JOIN_REQUESTS_SHOWN)
    if not items:
        return
    total = len(items)
    await deps.wa.send_text(
        phone,
        texts.JOIN_REQUESTS_WAITING_ONE
        if total == 1
        else texts.JOIN_REQUESTS_WAITING.format(n=total),
    )
    for r in items:
        body, buttons = join_request_message(
            f"{r['fname']} {r['lname']}", r["phone_number"], r["id"]
        )
        await deps.wa.send_buttons(phone, body, buttons)


async def decide(
    deps: Deps, phone: str, who: Identity, user_id: int, approve: bool
) -> None:
    """An Approve/Deny tap, run with the Admin's own token (FR-ONB-6/7)."""
    wa = deps.wa
    if not who.can("user:approve"):
        await wa.send_text(phone, texts.NO_PERMISSION)
        return
    try:
        user = await deps.backend.decide_join(who.token, user_id, approve)
    except ApiError as e:
        if e.status == 409 and e.code == "not_pending":
            by = e.error.get("decided_by") or {}
            if by.get("id") == who.user_id:
                verb = {"active": "approved", "denied": "denied"}.get(
                    e.error.get("status"), "decided"
                )
                await wa.send_text(phone, texts.DECIDED_BY_YOU.format(verb=verb))
            else:
                await wa.send_text(phone, e.message)  # "Priya Shah already approved …"
        elif e.status == 404:
            await wa.send_text(phone, texts.DECISION_GONE)
        elif e.status == 403:
            await wa.send_text(phone, texts.NO_PERMISSION)
        else:
            raise
        return
    name = f"{user.get('fname', '')} {user.get('lname', '')}".strip()
    template = texts.APPROVED_DONE if approve else texts.DENIED_DONE
    await wa.send_text(phone, template.format(name=name))
