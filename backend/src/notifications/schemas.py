from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from src.notifications.models import ChannelStatus


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    message: str
    entity_type: str | None
    entity_id: int | None
    created_at: datetime
    read_at: datetime | None
    channel_status: ChannelStatus  # WhatsApp delivery state (FR-NOT-10)
    data: dict[str, Any] | None = None  # the facts behind the message


class UnreadCount(BaseModel):
    count: int
