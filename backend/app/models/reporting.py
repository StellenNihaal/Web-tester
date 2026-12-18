from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Enum, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now


class EvidenceArtifact(Base):
    """File artifact (screenshot, video, Playwright trace, log) stored under storage/."""

    __tablename__ = "evidence_artifacts"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    test_result_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("test_results.id", ondelete="CASCADE"), nullable=False
    )
    artifact_type: Mapped[str] = mapped_column(
        Enum("screenshot", "video", "trace", "log", name="artifact_type_enum"),
        nullable=False,
    )
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(UnsignedBigInt, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    test_result = relationship("TestResult", back_populates="artifacts")


class BugReport(Base):
    """Structured bug report generated for failed tests."""

    __tablename__ = "bug_reports"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    test_result_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("test_results.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    module_type: Mapped[str] = mapped_column(
        Enum("frontend", "backend", name="bug_module_enum"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    severity: Mapped[str] = mapped_column(
        Enum("critical", "high", "medium", "low", name="bug_severity_enum"),
        nullable=False,
    )
    route_or_endpoint: Mapped[str] = mapped_column(String(512), nullable=False)
    expected_result: Mapped[str] = mapped_column(Text, nullable=False)
    actual_result: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(
        Enum("open", "acknowledged", "resolved", name="bug_status_enum"),
        default="open",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    project = relationship("Project", back_populates="bug_reports")
    test_result = relationship("TestResult", back_populates="bug_report")

    @property
    def confirmation(self) -> str | None:
        """Why this is a confirmed bug; None while it is only a possible one."""
        from app.services.bug_evidence import confirmation_of

        return confirmation_of(self)


class AuditLog(Base):
    """Security and compliance audit log (no secrets stored)."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id"), nullable=True
    )
    project_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[Optional[int]] = mapped_column(UnsignedBigInt, nullable=True)
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )
