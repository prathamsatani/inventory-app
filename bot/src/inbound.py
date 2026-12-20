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
from src.agent.llm import LLM
from src.agent.loop import Run
from src.backend import ApiError, Backend, BackendUnavailable, Identity
from src.config import Settings
from src.logutil import mask
from src.store import Store
from src.whatsapp.client import Button, WhatsApp, WhatsAppError
from src.whatsapp.webhook import BUTTON, FORM, IGNORE, IMAGE, TEXT, VOICE, classify

log = logging.getLogger("bot.inbound")


@dataclass
class Deps:
    settings: Settings
    store: Store
    wa: WhatsApp
    backend: Backend
    llm: "LLM | None" = None  # None: no Gemini key configured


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
            deps.settings.wa_forms,
        )
    elif who.state == "pending":
        await wa.send_text(msg["phone"], texts.PENDING)
    elif who.state == "denied":
        await wa.send_text(msg["phone"], texts.DENIED)
    elif who.state == "deactivated":
        await wa.send_text(msg["phone"], texts.DEACTIVATED)
    else:
        await _active(deps, msg, who, kind, value)


# Template buttons (7.10) become ordinary requests to the agent.
BUTTON_PROMPTS = {
    "show_cart": "What's in the cart?",
    "review": "Show me the item requests waiting for a decision, in my cart and on "
    "the triage list.",
}
REVIEW_PROMPTS = {
    # The id is from when the notification was sent: that cart may be closed by now.
    "cart": "Show me the item requests waiting in my cart (cart_id {}). If that cart "
    "isn't open any more, show those in my open cart and on the triage list instead.",
    "triage": "Show me the item requests on the triage list.",
}


async def _active(
    deps: Deps, msg: dict[str, Any], who: Identity, kind: str, value: str
) -> None:
    """Buttons with a known payload are handled in code; everything else goes to
    the agent (design 7.2, 7.8)."""
    wa, phone = deps.wa, msg["phone"]
    run = Run(deps, phone, who)
    if kind == BUTTON:
        action, _, arg = value.partition(":")
        if action in ("approve", "deny") and arg.isdigit():
            await decide(deps, phone, who, int(arg), action == "approve")
        elif action in ("confirm", "cancel") and arg:
            await run.decide(arg, confirm=action == "confirm")
        elif action == "pick" and arg.isdigit() and (title := run.picked(int(arg))):
            await run.message(f"I pick {title}")
        elif action == "review" and (where := arg.partition(":"))[0] in REVIEW_PROMPTS:
            await run.message(REVIEW_PROMPTS[where[0]].format(where[2]))
        elif action in BUTTON_PROMPTS:  # older Review buttons carry only an item id
            await run.message(BUTTON_PROMPTS[action])
        else:
            await wa.send_text(phone, texts.EXPIRED)
    elif kind == FORM:
        await run.form(value)
    elif kind == VOICE:
        await wa.send_text(phone, texts.VOICE_NOT_SUPPORTED)
    elif kind == TEXT:
        await run.message(value)
    elif kind == IMAGE:
        media_id = ((msg["payload"].get("message") or {}).get("image") or {}).get("id")
        try:
            photo = await wa.download_media(str(media_id))
        except WhatsAppError as e:
            log.info("photo download failed: %s", e)
            await wa.send_text(phone, texts.PHOTO_FAILED)
            return
        await run.message(value, photo)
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
