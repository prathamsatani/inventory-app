import enum
from datetime import datetime
from typing import Any

from sqlalchemy import Enum, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base


class ChannelStatus(str, enum.Enum):
    """WhatsApp delivery state of one notification (outbox, design 6.4)."""

    pending = "pending"
    sending = "sending"  # claimed by the bot; lease in channel_lease_until
    sent = "sent"
    delivered = "delivered"
    read = "read"
    failed = "failed"
    skipped = "skipped"  # muted broadcast, or too old to be worth sending


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", text("created_at DESC")),
        Index(
            "ix_notifications_unread",
            "user_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        Index(
            "ix_notifications_outbox",
            "id",
            postgresql_where=text("channel_status IN ('pending', 'sending')"),
        ),
        Index("ix_notifications_wa_message_id", "wa_message_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    type: Mapped[str] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(String(500))
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    read_at: Mapped[datetime | None]
    # Template parameters for the WhatsApp message (product name, quantity, ...).
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    channel_status: Mapped[ChannelStatus] = mapped_column(
        Enum(ChannelStatus, name="channel_status"),
        default=ChannelStatus.pending,
        server_default=ChannelStatus.pending.value,
    )
    channel_attempts: Mapped[int] = mapped_column(server_default="0", default=0)
    channel_lease_until: Mapped[datetime | None]
    channel_updated_at: Mapped[datetime | None]
    wa_message_id: Mapped[str | None] = mapped_column(String(128))
