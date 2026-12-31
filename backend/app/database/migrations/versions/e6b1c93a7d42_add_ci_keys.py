"""add_ci_keys

Revision ID: e6b1c93a7d42
Revises: d9a3f5c27e14
Create Date: 2026-12-31 19:00:00.000000

Adds ci_keys: keys with which a CI workflow starts the approved tests of one project. Only a hash of each key is kept.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e6b1c93a7d42"
down_revision: Union[str, Sequence[str], None] = "d9a3f5c27e14"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
_TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.create_table(
        "ci_keys",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("created_by", _ID, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("hint", sa.String(8), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.Column("last_used_at", _TIME, nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash", name="uq_ci_keys_key_hash"),
    )
    op.create_index("ix_ci_keys_project_id", "ci_keys", ["project_id"])


def downgrade() -> None:
    op.drop_table("ci_keys")
