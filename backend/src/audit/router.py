from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.audit.models import AuditLog
from src.auth.dependencies import get_db, require
from src.auth.models import User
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


def _utc_midnight(d: date) -> datetime:
    return datetime.combine(d, time(), tzinfo=UTC)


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
    filters = []
    if actor_id is not None:
        filters.append(AuditLog.actor_id == actor_id)
    if action:
        filters.append(AuditLog.action == action)
    if entity_type:
        filters.append(AuditLog.entity_type == entity_type)
    if from_:
        filters.append(AuditLog.created_at >= _utc_midnight(from_))
    if to:
        filters.append(AuditLog.created_at < _utc_midnight(to + timedelta(days=1)))
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*filters))
    rows = db.execute(
        select(AuditLog, User)
        .outerjoin(User, User.id == AuditLog.actor_id)
        .where(*filters)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[
            AuditEntry(
                id=a.id,
                actor=user_ref(u) if u else None,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                before=a.before,
                after=a.after,
                ip=str(a.ip) if a.ip else None,
                created_at=a.created_at,
            )
            for a, u in rows
        ],
        total=total,
    )
