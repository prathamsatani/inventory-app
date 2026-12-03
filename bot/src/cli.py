"""Bot command line (nightly cron, design 7.11 / 13.3).

    uv run python -m src.cli maintenance

Deletes processed inbound messages older than 7 days and sign-ups idle for 24 hours.
"""

import argparse
import asyncio
from datetime import timedelta

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import DatabaseSettings
from src.db import make_engine, make_sessionmaker
from src.models import InboundMessage, Onboarding

INBOUND_KEEP = timedelta(days=7)
ONBOARDING_IDLE = timedelta(hours=24)


async def maintenance(db: AsyncSession) -> dict[str, int]:
    inbound = await db.execute(
        delete(InboundMessage).where(
            InboundMessage.processed_at.is_not(None),
            InboundMessage.received_at < func.now() - INBOUND_KEEP,
        )
    )
    onboarding = await db.execute(
        delete(Onboarding).where(Onboarding.updated_at < func.now() - ONBOARDING_IDLE)
    )
    await db.commit()
    return {"inbound_messages": inbound.rowcount, "onboarding": onboarding.rowcount}


async def _run() -> None:
    engine = make_engine(DatabaseSettings().bot_database_url)
    try:
        async with make_sessionmaker(engine)() as db:
            counts = await maintenance(db)
        print(", ".join(f"{k}: {v} deleted" for k, v in counts.items()))
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m src.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("maintenance", help="nightly retention clean-up")
    parser.parse_args()
    asyncio.run(_run())


if __name__ == "__main__":
    main()
