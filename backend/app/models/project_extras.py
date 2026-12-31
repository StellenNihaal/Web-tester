from datetime import datetime

from sqlalchemy import JSON, Boolean, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now


class ProjectDocument(Base):
    """What the test writer should know about a project: requirements of the user, or the brief the AI wrote."""

    __tablename__ = "project_documents"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(Enum("requirement", "brief", name="document_kind_enum"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Secrets are masked before the text is saved.
    text: Mapped[str] = mapped_column(Text().with_variant(mysql.MEDIUMTEXT(), "mysql"), nullable=False)
    is_cut: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # only the first part was kept
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)


class ProjectMember(Base):
    """A user the owner shares the project with. Members may do everything except delete or share it."""

    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),)

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)

    user = relationship("User")


class ProjectEnvironment(Base):
    """Another address of the same website. The default one is in the project itself, see services/environments.py."""

    __tablename__ = "project_environments"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_project_environments_project_name"),)

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    swagger_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    allowed_domains: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    environment_type: Mapped[str] = mapped_column(
        Enum("staging", "qa", "sandbox", "production", name="project_env_enum"), nullable=False
    )
    login_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)  # its logins, switched off until it is the default
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)


class CiKey(Base):
    """With this key a CI workflow starts the approved tests of one project. Only its hash is kept."""

    __tablename__ = "ci_keys"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[int] = mapped_column(UnsignedBigInt, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    hint: Mapped[str] = mapped_column(String(8), nullable=False)  # the last characters, to tell keys apart
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime6, nullable=True)
