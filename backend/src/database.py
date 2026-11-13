from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Numeric, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from src.config import settings


class Base(DeclarativeBase):
    # All timestamps are timestamptz; all money is numeric(10,2) (SRS 2.5, design G4).
    type_annotation_map = {  # noqa: RUF012 - read once by SQLAlchemy
        datetime: DateTime(timezone=True),
        Decimal: Numeric(10, 2),
    }


# UTC sessions: analytics date_trunc/date casts must not depend on the server timezone.
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"options": "-c timezone=UTC"},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False)
