from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from src.audit.models import AuditLog
from src.auth.dependencies import get_db, require
from src.auth.models import User
from src.config import day_start
from src.db import Session, now
from src.schemas import Page, UserRef, user_ref

router = APIRouter(tags=["audit"])


class AuditEntry(BaseModel):
    id: int
    actor: UserRef | None
    action: str
    entity_type: str | None
    entity_id: int | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip: str | None
    created_at: datetime


@router.get(
    "/audit",
    response_model=Page[AuditEntry],
    dependencies=[Depends(require("audit:read"))],
)
def list_audit(
    actor_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,  # inclusive
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    users = {u.id: u for u in db.all(User)}
    lo = day_start(from_) if from_ else None
    hi = day_start(to + timedelta(days=1)) if to else None
    rows = [
        a
        for month in _months(
            lo or min(u.created_at for u in users.values()), hi or now()
        )
        for a in db.all(AuditLog, month, newest_first=True)
        if (actor_id is None or a.actor_id == actor_id)
        and (not action or a.action == action)
        and (not entity_type or a.entity_type == entity_type)
        and (not lo or a.created_at >= lo)
        and (not hi or a.created_at < hi)
    ]
    rows.sort(key=lambda a: (a.created_at, a.id), reverse=True)
    return Page(
        items=[
            AuditEntry(
                id=a.id,
                actor=user_ref(users[a.actor_id]) if a.actor_id in users else None,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                before=a.before,
                after=a.after,
                ip=a.ip,
                created_at=a.created_at,
            )
            for a in rows[offset : offset + limit]
        ],
        total=len(rows),
    )


def _months(start: datetime, end: datetime) -> list[str]:
    """Audit partitions ("YYYY-MM") from start to end inclusive. With no `from`,
    the first user's creation is the start of the log.
    ponytail: one Query per month; fine for years of household activity."""
    start, end = start.astimezone(UTC), end.astimezone(UTC)  # partitions are UTC
    y, m, out = start.year, start.month, []
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out
