from dataclasses import field
from datetime import datetime
from typing import Any

from src.db import Model, entity, now


@entity
class AuditLog(Model):
    """Append-only: the audit table's IAM policy allows Put and Query only.
    Write via src.audit.service.log(). One partition per month of created_at."""

    table = "audit"
    pk = "AUDIT#{}"
    pk_field = "month"
    id: int | None = None
    actor_id: int | None = None
    action: str
    entity_type: str | None = None
    entity_id: int | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    ip: str | None = None
    request_id: str | None = None
    channel: str | None = None  # 'console' | 'bot'
    created_at: datetime = field(default_factory=now)

    @property
    def month(self) -> str:
        return self.created_at.strftime("%Y-%m")
