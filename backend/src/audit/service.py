from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from src.audit.models import AuditLog


def log(
    db: Session,
    actor_id: int | None,
    action: str,
    entity_type: str | None = None,
    entity_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request: Request | None = None,
) -> None:
    """Append one audit row in the caller's transaction (commits with the action)."""
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            ip=request.client.host if request and request.client else None,
            request_id=getattr(request.state, "request_id", None) if request else None,
            channel=getattr(request.state, "channel", None) if request else None,
        )
    )
