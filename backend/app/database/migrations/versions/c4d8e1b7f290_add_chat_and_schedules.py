"""add_chat_and_schedules

Revision ID: c4d8e1b7f290
Revises: b2f4c6a81d53
Create Date: 2026-12-31 14:00:00.000000

Adds chat_sessions, chat_messages and test_schedules. No existing table changes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "c4d8e1b7f290"
down_revision: Union[str, Sequence[str], None] = "b2f4c6a81d53"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
_TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.create_table(
        "chat_sessions",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("user_id", _ID, nullable=False),
        sa.Column("project_id", _ID, nullable=True),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("documents", sa.JSON(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("updated_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_sessions_user_id", "chat_sessions", ["user_id"])
    op.create_index("ix_chat_sessions_project_id", "chat_sessions", ["project_id"])
    op.create_table(
        "chat_messages",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("session_id", _ID, nullable=False),
        sa.Column("role", sa.Enum("user", "assistant", name="chat_role_enum"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("card", sa.JSON(), nullable=True),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["chat_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_messages_session_id", "chat_messages", ["session_id"])
    op.create_table(
        "test_schedules",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("created_by", _ID, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("frequency", sa.Enum("hourly", "daily", "weekly", "monthly", name="schedule_frequency_enum"), nullable=False),
        sa.Column("hour", sa.Integer(), nullable=False),
        sa.Column("minute", sa.Integer(), nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("day", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", _TIME, nullable=False),
        sa.Column("last_run_at", _TIME, nullable=True),
        sa.Column("last_run_ids", sa.JSON(), nullable=False),
        sa.Column("last_note", sa.String(255), nullable=True),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("updated_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_test_schedules_project_id", "test_schedules", ["project_id"])
    op.create_index("ix_test_schedules_next_run_at", "test_schedules", ["next_run_at"])


def downgrade() -> None:
    bind = op.get_bind()
    kept = {t: bind.execute(sa.text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0 for t in ("chat_sessions", "test_schedules")}
    if any(kept.values()):
        raise RuntimeError(
            f"Refusing to downgrade: {kept['chat_sessions']} conversation(s) and {kept['test_schedules']} schedule(s) exist. Delete them first."
        )
    op.drop_table("test_schedules")
    op.drop_table("chat_messages")
    op.drop_table("chat_sessions")
