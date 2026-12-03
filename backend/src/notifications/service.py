from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.auth.models import User
from src.auth.permissions import has_permission
from src.notifications.models import Notification

# Household-wide types a member may mute on WhatsApp (FR-NOT-8). Everything else
# (their own items and requests, join requests for Admins) always goes out.
BROADCAST_TYPES = frozenset({"cart.created", "cart.checked_out"})


def notify(
    db: Session,
    user_ids: Iterable[int],
    type: str,
    message: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Fan out one row per recipient in the caller's transaction.

    A notification exists only if the action that caused it committed. Each row is
    also queued for WhatsApp (channel_status 'pending'); `data` carries the template
    parameters the bot needs (design 7.10).
    """
    db.add_all(
        Notification(
            user_id=uid,
            type=type,
            message=message,
            entity_type=entity_type,
            entity_id=entity_id,
            data=data,
        )
        for uid in set(user_ids)
    )


def active_user_ids(db: Session) -> list[int]:
    return list(db.scalars(select(User.id).where(User.is_active)))


def user_ids_with_permission(db: Session, permission: str) -> list[int]:
    """Active users whose effective permissions include `permission` (e.g. admins)."""
    users = db.scalars(select(User).where(User.is_active))
    return [u.id for u in users if has_permission(u, permission)]
