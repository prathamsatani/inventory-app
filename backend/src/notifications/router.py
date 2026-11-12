from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from src.auth.dependencies import current_user, get_db
from src.auth.models import User
from src.notifications.models import Notification
from src.notifications.schemas import NotificationOut, UnreadCount
from src.schemas import Page

router = APIRouter(tags=["notifications"])


@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    unread: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    q = select(Notification).where(Notification.user_id == user.id)
    if unread:
        q = q.where(Notification.read_at.is_(None))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    items = db.scalars(
        q.order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"items": items, "total": total}


@router.get("/notifications/unread-count", response_model=UnreadCount)
def unread_count(
    response: Response,
    if_none_match: str | None = Header(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    count = db.scalar(
        select(func.count()).where(
            Notification.user_id == user.id, Notification.read_at.is_(None)
        )
    )
    # The body is just the count, so the count is the version.
    headers = {"ETag": f'"unread-{count}"', "Cache-Control": "no-cache"}
    if if_none_match and headers["ETag"] in if_none_match:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return {"count": count}


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=func.now())
    )
    db.commit()


@router.post(
    "/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT
)
def read_one(
    notification_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    result = db.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
        .values(read_at=func.coalesce(Notification.read_at, func.now()))
    )
    if result.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found.")
    db.commit()
