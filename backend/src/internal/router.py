"""Bot-only API (v0.2 design 6.4), mounted at /api/v1/internal.

Every route needs the X-Service-Key header to match BOT_SERVICE_KEY. CloudFront
answers 404 for this path; the bot calls the API's Function URL directly.
Not in the public OpenAPI schema.
"""

import hmac
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from src.audit import service as audit
from src.auth import security
from src.auth.dependencies import get_db
from src.auth.models import AccountStatus, User
from src.auth.permissions import BASE_ROLE, effective_permissions, role_by_name
from src.config import settings
from src.db import Conflict, Session, UniqueViolation, now
from src.internal import schemas as s
from src.notifications.models import ChannelStatus, Notification
from src.notifications.service import (
    BROADCAST_TYPES,
    notify,
    user_ids_with_permission,
)

log = logging.getLogger("api.internal")

LEASE = timedelta(minutes=2)
MAX_AGE = timedelta(hours=24)  # older notifications are not worth a WhatsApp message
MAX_ATTEMPTS = 3
# Sent to pending/denied accounts too; every other type needs an active recipient.
MEMBER_TYPES = frozenset({"member.approved", "member.denied"})


def service_key(request: Request, x_service_key: str | None = Header(None)) -> None:
    if not settings.bot_service_key:
        raise HTTPException(
            503, {"code": "bot_disabled", "message": "BOT_SERVICE_KEY is not set."}
        )
    if not x_service_key or not hmac.compare_digest(
        x_service_key.encode(), settings.bot_service_key.encode()
    ):
        raise HTTPException(
            401, {"code": "invalid_service_key", "message": "Invalid service key."}
        )
    request.state.channel = "bot"  # for audit rows written here


router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    include_in_schema=False,
    dependencies=[Depends(service_key)],
)


def _phone_taken() -> HTTPException:
    return HTTPException(
        409, {"code": "phone_taken", "message": "That number already has an account."}
    )


def _by_phone(db: Session, phone: str) -> User | None:
    return next((u for u in db.all(User) if u.phone_number == phone), None)


@router.post("/identify", response_model=s.Identity)
def identify(body: s.PhoneIn, db: Session = Depends(get_db)):
    """Routes every inbound message. Issues a short-lived token only to active users.
    Not audited: one row per message would flood the log (design 6.7)."""
    user = _by_phone(db, body.phone)
    if user is None:
        return s.Identity(state="unknown")
    if user.status != AccountStatus.active:
        return s.Identity(state=user.status.value)
    return s.Identity(
        state="active",
        user=s.IdentifiedUser(
            id=user.id,
            fname=user.fname,
            role=user.role.name,
            permissions=sorted(effective_permissions(user)),
        ),
        token=security.channel_token(user),
    )


@router.post("/join", response_model=s.JoinOut, status_code=status.HTTP_201_CREATED)
def join(body: s.JoinIn, request: Request, db: Session = Depends(get_db)):
    """FR-ONB-4: create a pending account and ask every approver."""
    if _by_phone(db, body.phone):
        raise _phone_taken()
    user = db.add(
        User(
            phone_number=body.phone,
            fname=body.fname,
            lname=body.lname,
            status=AccountStatus.pending,
            role_id=role_by_name(db, BASE_ROLE).id,
        )
    )
    name = f"{body.fname} {body.lname}"
    audit.log(
        db,
        None,
        "member.join_requested",
        "user",
        user.id,
        after={"phone_number": body.phone, "fname": body.fname, "lname": body.lname},
        request=request,
    )
    notify(
        db,
        user_ids_with_permission(db, "user:approve"),
        "member.join_requested",
        # FR-ONB-11: remind approvers of the Gemini API terms (D-20).
        f"{name} ({body.phone}) asked to join. Approve only adults who live outside "
        "the EEA, the UK and Switzerland.",
        "user",
        user.id,
        data={"name": name, "phone": body.phone, "user_id": user.id},
    )
    try:
        db.commit()
    except UniqueViolation:  # the pre-check races with uq_users_phone_number
        raise _phone_taken() from None
    return s.JoinOut(user_id=user.id)


def _should_skip(n: Notification, u: User, db_now) -> bool:
    return (
        n.created_at < db_now - MAX_AGE
        or u.phone_number is None
        or (n.type not in MEMBER_TYPES and u.status != AccountStatus.active)
        or (n.type in BROADCAST_TYPES and u.mute_broadcasts)  # FR-NOT-8
    )


@router.post("/outbox/claim", response_model=list[s.OutboxItem])
def claim(body: s.ClaimIn, db: Session = Depends(get_db)):
    """Claim up to `limit` notifications to send, leased for 2 minutes.

    Candidates come from the sparse GSI "outbox"; each is re-read and claimed by its
    own conditional write, so two dispatchers never get the same row (a lost race
    is skipped, as SKIP LOCKED did). A row whose lease expired (the bot died
    mid-send) is claimed again until it has used MAX_ATTEMPTS.
    """
    t = now()
    claimed, seen = [], 0
    for cand in db.index(Notification, "outbox", "outbox_pk", "OUTBOX"):  # id order
        if seen >= body.limit:
            break
        n = db.get(Notification, cand.id, cand.user_id)  # consistent re-read
        due = n is not None and (
            n.channel_status == ChannelStatus.pending
            or (
                n.channel_status == ChannelStatus.sending
                and n.channel_lease_until is not None
                and n.channel_lease_until < t
            )
        )
        if not due:
            continue
        seen += 1
        u = db.get(User, n.user_id)
        n.channel_updated_at = t
        if u is None or _should_skip(n, u, t):
            n.channel_status = ChannelStatus.skipped
            n.channel_lease_until = None
            item = None
        elif n.channel_attempts >= MAX_ATTEMPTS:
            n.channel_status = ChannelStatus.failed  # lease ran out on the last try
            n.channel_lease_until = None
            item = None
        else:
            n.channel_status = ChannelStatus.sending
            n.channel_attempts += 1
            n.channel_lease_until = t + LEASE
            item = s.OutboxItem(
                id=n.id,
                type=n.type,
                message=n.message,
                data=n.data,
                entity=s.EntityRef(type=n.entity_type, id=n.entity_id),
                recipient=s.Recipient(
                    user_id=u.id,
                    phone=u.phone_number,
                    fname=u.fname,
                    status=u.status,
                ),
            )
        try:
            db.commit()
        except Conflict:
            continue  # another dispatcher (or a read mark) got there first
        if item:
            claimed.append(item)
    return claimed


def _notification(db: Session, notification_id: int) -> Notification | None:
    """By id alone: the bot doesn't know the recipient (the partition)."""
    cands = db.index(Notification, "outbox", "outbox_pk", "OUTBOX")
    cand = next((c for c in cands if c.id == notification_id), None)
    return db.get(Notification, cand.id, cand.user_id) if cand else None


@router.post("/outbox/{notification_id}/result", status_code=204)
def result(notification_id: int, body: s.ResultIn, db: Session = Depends(get_db)):
    n = _notification(db, notification_id)
    if n is None:
        # Not in the outbox any more: unknown, or already reported (not leased).
        raise HTTPException(
            409, {"code": "not_sending", "message": "This notification is not leased."}
        )
    if n.channel_status != ChannelStatus.sending:
        # A late report after the lease was re-claimed, or a retry of this call.
        raise HTTPException(
            409, {"code": "not_sending", "message": "This notification is not leased."}
        )
    n.channel_lease_until = None
    n.channel_updated_at = now()
    if body.status == "sent":
        n.channel_status = ChannelStatus.sent
        n.wa_message_id = body.wa_message_id
    else:
        retry = n.channel_attempts < MAX_ATTEMPTS
        n.channel_status = ChannelStatus.pending if retry else ChannelStatus.failed
        # The error text comes from Meta's API, not from users: safe to log.
        log.warning(
            "whatsapp send failed: notification=%s attempt=%s retry=%s error=%s",
            n.id,
            n.channel_attempts,
            retry,
            (body.error or "")[:300],
        )
    db.commit()  # Conflict (409) if the lease was re-claimed meanwhile


# Delivery receipts never move a row backwards (Meta may deliver them out of order).
_RECEIPT_FROM = {
    "delivered": (ChannelStatus.sent,),
    "read": (ChannelStatus.sent, ChannelStatus.delivered),
    "failed": (ChannelStatus.sent, ChannelStatus.delivered),
}


@router.post("/outbox/status", status_code=204)
def receipt(body: s.StatusIn, db: Session = Depends(get_db)):
    """Meta's status webhooks. Unknown ids are ignored (replies the bot sent
    directly are not in the outbox)."""
    for attempt in range(2):
        for cand in db.index(
            Notification, "by_wa_id", "wa_message_id", body.wa_message_id
        ):
            n = db.get(Notification, cand.id, cand.user_id)
            if n and n.channel_status in _RECEIPT_FROM[body.status]:
                n.channel_status = ChannelStatus(body.status)
                n.channel_updated_at = now()
        try:
            db.commit()
            return
        except Conflict:
            if attempt:
                raise
