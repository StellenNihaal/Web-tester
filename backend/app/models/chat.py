from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, TimestampMixin, UnsignedBigInt, utc_now


class ChatSession(Base, TimestampMixin):
    """One conversation in which a website is set up, explored, planned and tested."""

    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # NULL until the user creates the project that the conversation proposes.
    project_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    # Where the conversation is: see app/services/chat_agent.py.
    state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    # Requirements the user attached: [{"name": ..., "text": ...}], secrets masked.
    documents: Mapped[list[Any]] = mapped_column(JSON, nullable=False)

    user = relationship("User")
    project = relationship("Project")
    messages = relationship(
        "ChatMessage", back_populates="session", cascade="all, delete-orphan", order_by="ChatMessage.id", passive_deletes=True
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(Enum("user", "assistant", name="chat_role_enum"), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # What is shown under the text: a job, a run or explained failures.
    card: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)

    session = relationship("ChatSession", back_populates="messages")


class TestSchedule(Base, TimestampMixin):
    """Runs the approved tests of a project again and again. New tests are approved by themselves."""

    __tablename__ = "test_schedules"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[int] = mapped_column(UnsignedBigInt, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    frequency: Mapped[str] = mapped_column(
        Enum("hourly", "daily", "weekly", "monthly", name="schedule_frequency_enum"), nullable=False
    )
    hour: Mapped[int] = mapped_column(Integer, default=9, nullable=False)
    minute: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    weekday: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # Monday is 0
    day: Mapped[int] = mapped_column(Integer, default=1, nullable=False)  # of the month
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(DateTime6, nullable=False, index=True)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime6, nullable=True)
    last_run_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    last_note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    project = relationship("Project")
