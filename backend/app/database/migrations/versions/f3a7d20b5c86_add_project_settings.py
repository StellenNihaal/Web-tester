"""add_project_settings

Revision ID: f3a7d20b5c86
Revises: e6b1c93a7d42
Create Date: 2026-12-31 20:00:00.000000

Settings of a project: extra instructions, how often to log in, the browser size, notes on test files, and further
environments. The project itself keeps the addresses of its default environment, so nothing that exists changes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "f3a7d20b5c86"
down_revision: Union[str, Sequence[str], None] = "e6b1c93a7d42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
_TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.add_column("projects", sa.Column("extra_instructions", sa.Text(), nullable=True))
    op.add_column("projects", sa.Column("login_once_per_run", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column("projects", sa.Column("device", sa.String(20), server_default="full_hd", nullable=False))
    op.add_column("projects", sa.Column("environment_name", sa.String(60), server_default="default", nullable=False))
    op.add_column("projects", sa.Column("test_file_notes", sa.JSON(), nullable=True))
    op.add_column("test_runs", sa.Column("environment_name", sa.String(60), nullable=True))
    op.create_table(
        "project_environments",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("api_base_url", sa.String(512), nullable=True),
        sa.Column("swagger_url", sa.String(512), nullable=True),
        sa.Column("allowed_domains", sa.JSON(), nullable=False),
        sa.Column("environment_type", sa.Enum("staging", "qa", "sandbox", "production", name="project_env_enum"), nullable=False),
        sa.Column("login_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_project_environments_project_name"),
    )


def downgrade() -> None:
    op.drop_table("project_environments")
    op.drop_column("test_runs", "environment_name")
    for column in ("test_file_notes", "environment_name", "device", "login_once_per_run", "extra_instructions"):
        op.drop_column("projects", column)
