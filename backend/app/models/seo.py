from datetime import datetime
from typing import Any, Optional

from sqlalchemy import ForeignKey, Integer, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now


class SeoReport(Base):
    """Result of one SEO check of the public pages of a crawl."""

    __tablename__ = "seo_reports"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    crawl_batch_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("crawl_batches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    pages_checked: Mapped[int] = mapped_column(Integer, nullable=False)
    high_count: Mapped[int] = mapped_column(Integer, nullable=False)
    medium_count: Mapped[int] = mapped_column(Integer, nullable=False)
    low_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # problems, pages, notes and suggestions, as described by schemas/seo.py
    results: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)
