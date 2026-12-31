from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Enum, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, TimestampMixin, UnsignedBigInt


class BackgroundJob(Base, TimestampMixin):
    """Persistent background job state for crawling, AI generation, and test execution."""

    __tablename__ = "background_jobs"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "auto_signup_idempotency_key",
            name="uq_background_jobs_project_auto_signup_idem",
        ),
    )

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id"), nullable=False, index=True
    )
    job_type: Mapped[str] = mapped_column(
        Enum(
            "website_crawl",
            "frontend_test_generation",
            "backend_test_generation",
            "frontend_execution",
            "backend_execution",
            "auto_signup",
            "api_capture",
            "seo_check",
            "code_analysis",
            name="background_job_type_enum",
        ),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        Enum(
            "queued",
            "running",
            "completed",
            "failed",
            "cancelled",
            name="background_job_status_enum",
        ),
        default="queued",
        nullable=False,
        index=True,
    )
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_step: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    auto_signup_idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    request_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    result_reference: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)

    project = relationship("Project")
    user = relationship("User")

    @property
    def test_case_ids(self) -> list[int]:
        """The tests a run job runs, so the screen can mark them as running. Only IDs."""
        if not (self.job_type or "").endswith("_execution"):
            return []
        ids = (self.request_payload or {}).get("test_case_ids") or []
        return [int(i) for i in ids if str(i).isdigit()]
