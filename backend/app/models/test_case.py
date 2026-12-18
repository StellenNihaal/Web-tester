from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, Enum, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, TimestampMixin, UnsignedBigInt


class TestCase(Base, TimestampMixin):
    """Structured AI-generated or user-edited test case with approval state."""

    __tablename__ = "test_cases"
    __table_args__ = (
        Index("ix_test_cases_project_module_status", "project_id", "module_type", "approval_status"),
    )

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    # Frontend tests only: the crawl whose pages this test was generated from.
    crawl_batch_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("crawl_batches.id", ondelete="SET NULL"), nullable=True
    )
    # The job ("test batch") that generated this test. NULL for tests made in another way.
    generation_job_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("background_jobs.id", ondelete="SET NULL"), nullable=True
    )
    module_type: Mapped[str] = mapped_column(
        Enum("frontend", "backend", name="testcase_module_enum"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(
        Enum("critical", "high", "medium", "low", name="severity_enum"),
        default="medium",
        nullable=False,
    )
    target_identifier: Mapped[str] = mapped_column(String(512), nullable=False)
    is_destructive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    structured_definition: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    expected_result: Mapped[str] = mapped_column(Text, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        Enum("pending", "approved", "rejected", "invalidated", name="approval_status_enum"),
        default="pending",
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    approved_by: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id"), nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_ai: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    project = relationship("Project", back_populates="test_cases")
