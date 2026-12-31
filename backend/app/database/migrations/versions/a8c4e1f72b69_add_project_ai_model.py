"""add_project_ai_model

Revision ID: a8c4e1f72b69
Revises: f3a7d20b5c86
Create Date: 2026-12-31 22:00:00.000000

The AI model that works for a project. NULL is "Automatic", which is how every project worked before.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a8c4e1f72b69"
down_revision: Union[str, Sequence[str], None] = "f3a7d20b5c86"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("ai_model", sa.String(150), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "ai_model")
