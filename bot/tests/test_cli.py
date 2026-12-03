from datetime import UTC, datetime, timedelta

from src.cli import maintenance
from src.models import InboundMessage, Onboarding


def _msg(mid, age, processed=True):
    at = datetime.now(UTC) - age
    return InboundMessage(
        wa_message_id=mid,
        phone="+15550000001",
        type="text",
        payload={},
        received_at=at,
        processed_at=at if processed else None,
    )


async def test_maintenance_deletes_only_old_processed_messages_and_idle_sign_ups(deps):
    async with deps.sessions() as db:
        db.add_all(
            [
                _msg("old", timedelta(days=8)),
                _msg("recent", timedelta(days=6)),
                _msg("old-unprocessed", timedelta(days=8), processed=False),
                Onboarding(
                    phone="+15550000002",
                    step="name",
                    updated_at=datetime.now(UTC) - timedelta(hours=25),
                ),
                Onboarding(phone="+15550000003", step="name"),
            ]
        )
        await db.commit()
        assert await maintenance(db) == {"inbound_messages": 1, "onboarding": 1}
        assert await db.get(InboundMessage, "old") is None
        assert await db.get(InboundMessage, "recent") is not None
        assert await db.get(InboundMessage, "old-unprocessed") is not None
        assert await db.get(Onboarding, "+15550000003") is not None
