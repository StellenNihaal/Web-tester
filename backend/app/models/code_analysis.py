from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now


class CodeAnalysis(Base):
    """Result of one analysis of a project's source code. The masked code itself is in storage/code/."""

    __tablename__ = "code_analyses"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # The user allowed parts of this code to be sent to the AI.
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    files_checked: Mapped[int] = mapped_column(Integer, nullable=False)
    endpoint_count: Mapped[int] = mapped_column(Integer, nullable=False)
    critical_count: Mapped[int] = mapped_column(Integer, nullable=False)
    high_count: Mapped[int] = mapped_column(Integer, nullable=False)
    medium_count: Mapped[int] = mapped_column(Integer, nullable=False)
    low_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # languages, frameworks, findings, routes and notes
    results: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)
