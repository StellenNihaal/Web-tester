from datetime import datetime, timezone

from sqlalchemy.dialects.mysql import BIGINT, DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


DateTime6 = DATETIME(fsp=6)
UnsignedBigInt = BIGINT(unsigned=True)


class Base(DeclarativeBase):
    """Base SQLAlchemy declarative class."""

    pass


class TimestampMixin:
    """UTC timestamp columns for created_at and updated_at."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, onupdate=utc_now, nullable=False
    )
