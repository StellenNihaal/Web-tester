"""add_project_signup_email

Revision ID: f6c4d8e0b215
Revises: e5b3c7d9a104
Create Date: 2026-12-16 14:00:00.000000

Adds nullable projects.signup_email: the test inbox the crawler may use to create
one test account on the project's website. NULL means "never sign up".
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6c4d8e0b215"
down_revision: Union[str, Sequence[str], None] = "e5b3c7d9a104"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("signup_email", sa.String(length=254), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "signup_email")
