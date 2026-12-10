from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from src.auth.dependencies import current_user, get_db
from src.auth.models import User
from src.db import MAX_TRANSACTION, Conflict, Session, now
from src.notifications.models import Notification
from src.notifications.schemas import NotificationOut, UnreadCount
from src.schemas import Page

router = APIRouter(tags=["notifications"])


def _unread(db: Session, user: User) -> list[Notification]:
    return [
        n for n in db.all(Notification, user.id, newest_first=True) if not n.read_at
    ]


@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    unread: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    # Newest first: ids grow with created_at.
    items = (
        _unread(db, user)
        if unread
        else db.all(Notification, user.id, newest_first=True)
    )
    return {"items": items[offset : offset + limit], "total": len(items)}


@router.get("/notifications/unread-count", response_model=UnreadCount)
def unread_count(
    response: Response,
    if_none_match: str | None = Header(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    count = len(_unread(db, user))
    # The body is just the count, so the count is the version.
    headers = {"ETag": f'"unread-{count}"', "Cache-Control": "no-cache"}
    if if_none_match and headers["ETag"] in if_none_match:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return {"count": count}


def _mark_read(db: Session, user: User, notification_id: int | None) -> int:
    """Mark one (or every unread) notification read; returns how many matched.
    The bot may update the same rows' delivery state meanwhile: retry once."""
    for attempt in range(2):
        rows = (
            [n for n in [db.get(Notification, notification_id, user.id)] if n]
            if notification_id is not None
            else _unread(db, user)
        )
        try:
            for i, n in enumerate(rows, 1):
                n.read_at = n.read_at or now()
                if i % MAX_TRANSACTION == 0:
                    db.commit()
            db.commit()
            return len(rows)
        except Conflict:
            if attempt:
                raise
    return 0


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _mark_read(db, user, None)


@router.post(
    "/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT
)
def read_one(
    notification_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not _mark_read(db, user, notification_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found.")
