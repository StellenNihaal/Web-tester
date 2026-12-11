from typing import Optional

from sqlalchemy import Boolean, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UnsignedBigInt


class AuthProfile(Base, TimestampMixin):
    """Encrypted authentication profile separated by frontend/backend module."""

    __tablename__ = "auth_profiles"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    module_type: Mapped[str] = mapped_column(
        Enum("frontend", "backend", name="auth_module_enum"), nullable=False
    )
    auth_type: Mapped[str] = mapped_column(
        Enum(
            "form_login",
            "bearer",
            "basic",
            "api_key",
            "oauth2",
            "cookie",
            "custom_headers",
            name="auth_type_enum",
        ),
        nullable=False,
    )
    login_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    encrypted_credentials: Mapped[str] = mapped_column(Text, nullable=False)
    storage_state_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    project = relationship("Project", back_populates="auth_profiles")
