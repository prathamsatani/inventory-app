from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.auth.models import User
from src.auth.permissions import has_permission
from src.notifications.models import Notification


def notify(
    db: Session,
    user_ids: Iterable[int],
    type: str,
    message: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
) -> None:
    """Fan out one row per recipient in the caller's transaction.

    A notification exists only if the action that caused it committed.
    """
    db.add_all(
        Notification(
            user_id=uid,
            type=type,
            message=message,
            entity_type=entity_type,
            entity_id=entity_id,
        )
        for uid in set(user_ids)
    )


def active_user_ids(db: Session) -> list[int]:
    return list(db.scalars(select(User.id).where(User.is_active)))


def user_ids_with_permission(db: Session, permission: str) -> list[int]:
    """Active users whose effective permissions include `permission` (e.g. admins)."""
    users = db.scalars(select(User).where(User.is_active))
    return [u.id for u in users if has_permission(u, permission)]
