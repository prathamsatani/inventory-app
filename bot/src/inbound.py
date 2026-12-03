"""Inbound worker and routing by account state (design 7.1, 7.2).

The webhook only stores messages. This worker processes them: one phone's messages
strictly in order (a Postgres advisory lock per phone, so a second bot process can't
interleave them), different phones concurrently.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src import onboarding, texts
from src.backend import ApiError, Backend, BackendUnavailable, Identity
from src.config import Settings
from src.logutil import mask
from src.models import Contact, InboundMessage
from src.whatsapp.client import Button, WhatsApp, WhatsAppError
from src.whatsapp.webhook import BUTTON, IGNORE, IMAGE, TEXT, VOICE, classify

log = logging.getLogger("bot.inbound")

BACKOFF = timedelta(seconds=15)
JOIN_REQUESTS_SHOWN = 5


@dataclass
class Deps:
    settings: Settings
    engine: AsyncEngine
    sessions: async_sessionmaker
    wa: WhatsApp
    backend: Backend


class InboundWorker:
    def __init__(self, deps: Deps):
        self.deps = deps
        self.wake = asyncio.Event()
        self._active: dict[str, asyncio.Task] = {}
        self._sem = asyncio.Semaphore(deps.settings.worker_concurrency)
        self._paused_until: float = 0.0  # loop time; set while the backend is down

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception:
                log.exception("inbound poll failed")
            try:
                await asyncio.wait_for(
                    self.wake.wait(), self.deps.settings.worker_poll_seconds
                )
            except TimeoutError:
                pass
            self.wake.clear()

    async def run_once(self, wait: bool = False) -> None:
        """Start a drain task for each phone with unprocessed messages."""
        loop = asyncio.get_running_loop()
        if loop.time() < self._paused_until:
            return
        async with self.deps.sessions() as db:
            phones = (
                await db.scalars(
                    select(InboundMessage.phone)
                    .where(InboundMessage.processed_at.is_(None))
                    .group_by(InboundMessage.phone)
                    .order_by(func.min(InboundMessage.received_at))
                    .limit(100)
                )
            ).all()
        for phone in phones:
            if phone not in self._active:
                task = asyncio.create_task(self._drain(phone))
                self._active[phone] = task
                task.add_done_callback(lambda _t, p=phone: self._active.pop(p, None))
        if wait and self._active:
            await asyncio.gather(*self._active.values(), return_exceptions=True)

    async def _drain(self, phone: str) -> None:
        async with self._sem, self.deps.engine.connect() as lock_conn:
            key = {"k": f"bot.inbound:{phone}"}
            got = await lock_conn.scalar(
                text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"), key
            )
            await lock_conn.commit()
            if not got:
                return  # another process has this phone
            try:
                while await self._process_next(phone):
                    pass
            except Exception:
                log.exception("inbound drain for %s stopped", mask(phone))
            finally:
                await lock_conn.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), key
                )
                await lock_conn.commit()

    async def _process_next(self, phone: str) -> bool:
        async with self.deps.sessions() as db:
            msg = await db.scalar(
                select(InboundMessage)
                .where(
                    InboundMessage.phone == phone, InboundMessage.processed_at.is_(None)
                )
                .order_by(InboundMessage.received_at, InboundMessage.wa_message_id)
                .limit(1)
            )
            if msg is None:
                return False
            mid = msg.wa_message_id  # attributes expire on rollback
            try:
                await process(db, self.deps, msg)
            except BackendUnavailable as e:
                # Nothing decided: keep the message for later (NFR-REL-4).
                await db.rollback()
                log.warning("backend unavailable (%s); pausing inbound", e)
                self._paused_until = (
                    asyncio.get_running_loop().time() + BACKOFF.total_seconds()
                )
                return False
            except Exception:
                await db.rollback()
                log.exception("failed to process message %s", mid)
                await _safe_send(self.deps.wa, phone, texts.APOLOGY)
                msg = await db.get(InboundMessage, mid)
            msg.processed_at = func.now()
            await db.commit()
            return True


async def _safe_send(wa: WhatsApp, phone: str, body: str) -> None:
    try:
        await wa.send_text(phone, body)
    except WhatsAppError as e:
        log.warning("reply to %s failed: %s", mask(phone), e)


async def within_rate_limit(db: AsyncSession, deps: Deps, phone: str) -> bool | None:
    """True: go ahead. None: the first message over the limit (warn once). False:
    ignore (NFR-SEC-11: 20 messages / 5 minutes)."""
    s = deps.settings
    contact = await db.get(Contact, phone, with_for_update=True)
    now = await db.scalar(select(func.now()))
    if contact is None:  # stored by the webhook; only missing in odd cases
        contact = Contact(phone=phone, last_inbound_at=now, rate_count=0)
        db.add(contact)
    window = timedelta(seconds=s.rate_limit_window_seconds)
    if contact.rate_window_start is None or now - contact.rate_window_start >= window:
        contact.rate_window_start, contact.rate_count = now, 1
        return True
    contact.rate_count += 1
    if contact.rate_count <= s.rate_limit_count:
        return True
    return None if contact.rate_count == s.rate_limit_count + 1 else False


async def process(db: AsyncSession, deps: Deps, msg: InboundMessage) -> None:
    kind, value = classify(msg.payload.get("message") or {})
    if kind == IGNORE:
        return
    allowed = await within_rate_limit(db, deps, msg.phone)
    if allowed is False:
        return
    wa = deps.wa
    try:
        await wa.mark_read(msg.wa_message_id)
    except WhatsAppError as e:
        log.info("mark_read failed: %s", e)
    if allowed is None:
        await wa.send_text(msg.phone, texts.SLOW_DOWN)
        return

    who = await deps.backend.identify(msg.phone)
    if who.state == "unknown":
        await onboarding.handle(
            db,
            wa,
            deps.backend,
            msg.phone,
            kind,
            value,
            msg.payload.get("profile_name"),
        )
    elif who.state == "pending":
        await wa.send_text(msg.phone, texts.PENDING)
    elif who.state == "denied":
        await wa.send_text(msg.phone, texts.DENIED)
    elif who.state == "deactivated":
        await wa.send_text(msg.phone, texts.DEACTIVATED)
    else:
        await _active(deps, msg.phone, who, kind, value)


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
