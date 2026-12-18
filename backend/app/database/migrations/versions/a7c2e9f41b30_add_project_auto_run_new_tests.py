"""add_project_auto_run_new_tests

Revision ID: a7c2e9f41b30
Revises: e4b7d920a6c1
Create Date: 2026-12-18 12:00:00.000000

Adds projects.auto_run_new_tests: when the user switches it on, new tests that are likely to find
a bug and do not change data are approved and run as soon as they are written.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7c2e9f41b30"
down_revision: Union[str, Sequence[str], None] = "e4b7d920a6c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("auto_run_new_tests", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("projects", "auto_run_new_tests")
