"""add_seo_reports

Revision ID: e4b7d920a6c1
Revises: d1a8bc24f659
Create Date: 2026-12-17 10:00:00.000000

Adds the seo_reports table, and 'seo_check' to background_jobs.job_type.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e4b7d920a6c1"
down_revision: Union[str, Sequence[str], None] = "d1a8bc24f659"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BEFORE = (
    "website_crawl", "frontend_test_generation", "backend_test_generation",
    "frontend_execution", "backend_execution", "auto_signup", "api_capture",
)
_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")


def _change(old: tuple[str, ...], new: tuple[str, ...]) -> None:
    op.alter_column(
        "background_jobs",
        "job_type",
        existing_type=sa.Enum(*old, name="background_job_type_enum"),
        type_=sa.Enum(*new, name="background_job_type_enum"),
        existing_nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "seo_reports",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("crawl_batch_id", _ID, nullable=True),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("pages_checked", sa.Integer(), nullable=False),
        sa.Column("high_count", sa.Integer(), nullable=False),
        sa.Column("medium_count", sa.Integer(), nullable=False),
        sa.Column("low_count", sa.Integer(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["crawl_batch_id"], ["crawl_batches.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_seo_reports_project_id", "seo_reports", ["project_id"])
    op.create_index("ix_seo_reports_crawl_batch_id", "seo_reports", ["crawl_batch_id"])
    _change(_BEFORE, (*_BEFORE, "seo_check"))


def downgrade() -> None:
    bind = op.get_bind()
    jobs = bind.execute(sa.text("SELECT COUNT(*) FROM background_jobs WHERE job_type = 'seo_check'")).scalar()
    reports = bind.execute(sa.text("SELECT COUNT(*) FROM seo_reports")).scalar()
    if jobs or reports:
        raise RuntimeError(
            f"Refusing to downgrade: {int(jobs or 0)} 'seo_check' job(s) and {int(reports or 0)} SEO report(s) exist. "
            "Archive or delete them first."
        )
    _change((*_BEFORE, "seo_check"), _BEFORE)
    op.drop_table("seo_reports")
