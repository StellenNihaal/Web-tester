from typing import Any, Optional

from sqlalchemy import Boolean, Enum, ForeignKey, JSON, String, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UnsignedBigInt


class Project(Base, TimestampMixin):
    """Target website/application project configuration."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_base_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    swagger_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    allowed_domains: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    environment_type: Mapped[str] = mapped_column(
        Enum("staging", "qa", "sandbox", "production", name="project_env_enum"),
        default="staging",
        nullable=False,
    )
    target_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verification_token: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    # Test inbox the crawler may use to create one account on the site; NULL means it never signs up.
    signup_email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)

    # Switched on by the user: new tests likely to find a bug, which change no data, run as soon as they are written.
    # Switching it on is the user's approval of those tests.
    auto_run_new_tests: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    owner = relationship("User", back_populates="projects")
    auth_profiles = relationship(
        "AuthProfile", back_populates="project", cascade="all, delete-orphan"
    )
    discovered_pages = relationship(
        "DiscoveredPage", back_populates="project", cascade="all, delete-orphan"
    )
    discovered_endpoints = relationship(
        "DiscoveredEndpoint", back_populates="project", cascade="all, delete-orphan"
    )
    test_cases = relationship(
        "TestCase", back_populates="project", cascade="all, delete-orphan"
    )
    test_runs = relationship(
        "TestRun", back_populates="project", cascade="all, delete-orphan"
    )
    bug_reports = relationship(
        "BugReport", back_populates="project", cascade="all, delete-orphan"
    )
