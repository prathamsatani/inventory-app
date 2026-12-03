"""Bot-only API (v0.2 design 6.4), mounted at /api/v1/internal.

Every route needs the X-Service-Key header to match BOT_SERVICE_KEY. Caddy also
answers 404 for this path, so it is reachable only from inside the deployment.
Not in the public OpenAPI schema.
"""

import hmac
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.audit import service as audit
from src.auth import security
from src.auth.dependencies import get_db
from src.auth.models import AccountStatus, Role, User
from src.auth.permissions import BASE_ROLE, effective_permissions
from src.config import settings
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


@router.post("/identify", response_model=s.Identity)
def identify(body: s.PhoneIn, db: Session = Depends(get_db)):
    """Routes every inbound message. Issues a short-lived token only to active users.
    Not audited: one row per message would flood the log (design 6.7)."""
    user = db.scalar(select(User).where(User.phone_number == body.phone))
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
    if db.scalar(select(User.id).where(User.phone_number == body.phone)):
        raise _phone_taken()
    user = User(
        phone_number=body.phone,
        fname=body.fname,
        lname=body.lname,
        status=AccountStatus.pending,
        role=db.scalar(select(Role).where(Role.name == BASE_ROLE)),
    )
    try:
        with db.begin_nested():  # the pre-check races with uq_users_phone_number
            db.add(user)
    except IntegrityError:
        raise _phone_taken() from None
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
    db.commit()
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

    SKIP LOCKED: two dispatchers never get the same row. A row whose lease expired
    (the bot died mid-send) is claimed again until it has used MAX_ATTEMPTS.
    """
    now = func.now()
    rows = db.execute(
        select(Notification, User)
        .join(User, User.id == Notification.user_id)
        .where(
            or_(
                Notification.channel_status == ChannelStatus.pending,
                (Notification.channel_status == ChannelStatus.sending)
                & (Notification.channel_lease_until < now),
            )
        )
        .order_by(Notification.id)
        .limit(body.limit)
        .with_for_update(of=Notification, skip_locked=True)
    ).all()
    db_now = db.scalar(select(now))
    claimed = []
    for n, u in rows:
        n.channel_updated_at = now
        if _should_skip(n, u, db_now):
            n.channel_status = ChannelStatus.skipped
            n.channel_lease_until = None
        elif n.channel_attempts >= MAX_ATTEMPTS:
            n.channel_status = ChannelStatus.failed  # lease ran out on the last try
            n.channel_lease_until = None
        else:
            n.channel_status = ChannelStatus.sending
            n.channel_attempts += 1
            n.channel_lease_until = now + LEASE
            claimed.append(
                s.OutboxItem(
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
            )
    db.commit()
    return claimed


@router.post("/outbox/{notification_id}/result", status_code=204)
def result(notification_id: int, body: s.ResultIn, db: Session = Depends(get_db)):
    n = db.get(Notification, notification_id, with_for_update=True)
    if n is None:
        raise HTTPException(404, "Notification not found.")
    if n.channel_status != ChannelStatus.sending:
        # A late report after the lease was re-claimed, or a retry of this call.
        raise HTTPException(
            409, {"code": "not_sending", "message": "This notification is not leased."}
        )
    n.channel_lease_until = None
    n.channel_updated_at = func.now()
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
    db.commit()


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
    db.execute(
        update(Notification)
        .where(
            Notification.wa_message_id == body.wa_message_id,
            Notification.channel_status.in_(_RECEIPT_FROM[body.status]),
        )
        .values(
            channel_status=ChannelStatus(body.status), channel_updated_at=func.now()
        )
    )
    db.commit()
