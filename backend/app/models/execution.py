from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Enum, ForeignKey, Integer, JSON, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now
from app.models.project import Project


def _environment_of_project(context: Any) -> str | None:
    """The name of the environment the run is started on, which may be another one later."""
    project_id = context.get_current_parameters()["project_id"]
    return context.connection.scalar(select(Project.environment_name).where(Project.id == project_id))


class TestRun(Base):
    """Execution job for approved frontend, backend, or combined tests."""

    __tablename__ = "test_runs"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    module_type: Mapped[str] = mapped_column(
        Enum("frontend", "backend", "combined", name="testrun_module_enum"), nullable=False
    )
    auth_profile_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("auth_profiles.id"), nullable=True
    )
    browser: Mapped[Optional[str]] = mapped_column(
        Enum("chromium", "firefox", "webkit", name="browser_enum"), nullable=True
    )
    viewport_width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    viewport_height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    environment_name: Mapped[Optional[str]] = mapped_column(String(60), default=_environment_of_project, nullable=True)
    status: Mapped[str] = mapped_column(
        Enum("queued", "running", "completed", "failed", "cancelled", name="run_status_enum"),
        default="queued",
        nullable=False,
    )
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    total_tests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed_tests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_tests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_tests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)
    created_by: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    project = relationship("Project", back_populates="test_runs")
    results = relationship("TestResult", back_populates="test_run", cascade="all, delete-orphan")


class TestResult(Base):
    """Per-test-case execution outcome."""

    __tablename__ = "test_results"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    test_run_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("test_runs.id", ondelete="CASCADE"), nullable=False
    )
    test_case_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        Enum("passed", "failed", "error", "skipped", name="result_status_enum"),
        nullable=False,
    )
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actual_result: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    http_status_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    console_errors: Mapped[Optional[list[Any]]] = mapped_column(JSON, nullable=True)
    network_errors: Mapped[Optional[list[Any]]] = mapped_column(JSON, nullable=True)
    redacted_request: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    response_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    test_run = relationship("TestRun", back_populates="results")
    artifacts = relationship(
        "EvidenceArtifact", back_populates="test_result", cascade="all, delete-orphan"
    )
    bug_report = relationship(
        "BugReport", back_populates="test_result", uselist=False, cascade="all, delete-orphan"
    )
