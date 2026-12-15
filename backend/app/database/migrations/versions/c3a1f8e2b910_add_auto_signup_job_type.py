"""add_auto_signup_job_type

Revision ID: c3a1f8e2b910
Revises: 8fe591df98d8
Create Date: 2026-12-10 13:06:00.000000

Upgrade adds 'auto_signup' to background_jobs.job_type enum without altering existing rows.
Downgrade removes 'auto_signup' rows (if any) and restores the original 5-value enum.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c3a1f8e2b910"
down_revision: Union[str, Sequence[str], None] = "8fe591df98d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "background_jobs",
        "job_type",
        existing_type=sa.Enum(
            "website_crawl",
            "frontend_test_generation",
            "backend_test_generation",
            "frontend_execution",
            "backend_execution",
            name="background_job_type_enum",
        ),
        type_=sa.Enum(
            "website_crawl",
            "frontend_test_generation",
            "backend_test_generation",
            "frontend_execution",
            "backend_execution",
            "auto_signup",
            name="background_job_type_enum",
        ),
        existing_nullable=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    count = bind.execute(
        sa.text("SELECT COUNT(*) FROM background_jobs WHERE job_type = 'auto_signup'")
    ).scalar()
    if count and int(count) > 0:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} 'auto_signup' job record(s) exist in background_jobs. "
            "Archive or remove them explicitly before downgrading."
        )
    op.alter_column(
        "background_jobs",
        "job_type",
        existing_type=sa.Enum(
            "website_crawl",
            "frontend_test_generation",
            "backend_test_generation",
            "frontend_execution",
            "backend_execution",
            "auto_signup",
            name="background_job_type_enum",
        ),
        type_=sa.Enum(
            "website_crawl",
            "frontend_test_generation",
            "backend_test_generation",
            "frontend_execution",
            "backend_execution",
            name="background_job_type_enum",
        ),
        existing_nullable=False,
    )
