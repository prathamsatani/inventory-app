"""Bot schema tables for M9 (design 7.11). Conversations, pending actions and LLM
usage arrive with the agent in M10."""

from datetime import datetime
from typing import Any

from sqlalchemy import Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db import Base


class InboundMessage(Base):
    """Every message Meta delivered, stored before the webhook answers 200.

    The unique WhatsApp id de-duplicates redeliveries (FR-BOT-14); unprocessed rows
    are picked up again after a restart (NFR-REL-4). Deleted after 7 days.
    """

    __tablename__ = "inbound_messages"
    __table_args__ = (
        Index(
            "ix_inbound_unprocessed",
            "phone",
            "received_at",
            postgresql_where=text("processed_at IS NULL"),
        ),
    )

    wa_message_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    phone: Mapped[str] = mapped_column(String(16))
    type: Mapped[str] = mapped_column(String(32))
    # {"message": <Meta message object>, "profile_name": str | None}
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime | None]


class Contact(Base):
    """Per phone: the 24-hour customer-service window and the rate limit."""

    __tablename__ = "contacts"

    phone: Mapped[str] = mapped_column(String(16), primary_key=True)
    last_inbound_at: Mapped[datetime]
    rate_window_start: Mapped[datetime | None]
    rate_count: Mapped[int] = mapped_column(server_default="0")


class Onboarding(Base):
    """Sign-up state for an unknown number (design 7.3). Deleted after joining or
    after 24 idle hours."""

    __tablename__ = "onboarding"

    phone: Mapped[str] = mapped_column(String(16), primary_key=True)
    step: Mapped[str] = mapped_column(String(16))
    fname: Mapped[str | None] = mapped_column(Text)
    lname: Mapped[str | None] = mapped_column(Text)
    profile_name: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
