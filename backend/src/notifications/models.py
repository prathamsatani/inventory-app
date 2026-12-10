import enum
from dataclasses import field
from datetime import datetime, timedelta
from typing import Any

from src.db import Model, entity, now

RETENTION = timedelta(days=180)  # DynamoDB TTL deletes older rows (was a cron job)


class ChannelStatus(str, enum.Enum):
    """WhatsApp delivery state of one notification (outbox, design 6.4)."""

    pending = "pending"
    sending = "sending"  # claimed by the bot; lease in channel_lease_until
    sent = "sent"
    delivered = "delivered"
    read = "read"
    failed = "failed"
    skipped = "skipped"  # muted broadcast, or too old to be worth sending


OUTBOX = (ChannelStatus.pending, ChannelStatus.sending)


@entity
class Notification(Model):
    """Partition per recipient, so a user's list is one Query, newest first by id."""

    pk = "NOTIF#{}"
    pk_field = "user_id"
    id: int | None = None
    user_id: int
    type: str
    message: str
    entity_type: str | None = None
    entity_id: int | None = None
    created_at: datetime = field(default_factory=now)
    read_at: datetime | None = None
    # Template parameters for the WhatsApp message (product name, quantity, ...).
    data: dict[str, Any] | None = None
    channel_status: ChannelStatus = ChannelStatus.pending
    channel_attempts: int = 0
    channel_lease_until: datetime | None = None
    channel_updated_at: datetime | None = None
    wa_message_id: str | None = None

    def extra(self) -> dict[str, Any]:
        return {
            # Sparse GSI "outbox": only rows the bot still has to send.
            "outbox_pk": "OUTBOX" if self.channel_status in OUTBOX else None,
            "expires_at": int((self.created_at + RETENTION).timestamp()),
        }
