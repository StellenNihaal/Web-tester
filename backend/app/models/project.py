from typing import Any, Optional

from sqlalchemy import Boolean, Enum, ForeignKey, JSON, String, Text, false, true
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

    # Wishes and facts the AI keeps in mind; passwords in it are masked before it is saved.
    extra_instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Off: every test logs in for itself.
    login_once_per_run: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    device: Mapped[str] = mapped_column(String(20), default="full_hd", server_default="full_hd", nullable=False)
    # The addresses above are those of the default environment; the others are in project_environments.
    environment_name: Mapped[str] = mapped_column(String(60), default="default", server_default="default", nullable=False)
    ai_model: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)  # "openai:gpt-6.2-sol"; NULL: automatic
    test_file_notes: Mapped[Optional[dict[str, str]]] = mapped_column(JSON, nullable=True)  # what each test file is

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
