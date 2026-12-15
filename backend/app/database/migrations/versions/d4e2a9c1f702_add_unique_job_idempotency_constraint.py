"""add_unique_job_idempotency_constraint

Revision ID: d4e2a9c1f702
Revises: c3a1f8e2b910
Create Date: 2026-12-14 15:22:00.000000

Adds nullable auto_signup_idempotency_key and a database-level unique constraint
on (project_id, auto_signup_idempotency_key) so concurrent/sequential Auto Signup
requests cannot create duplicate jobs, while preserving existing non-auto_signup jobs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e2a9c1f702"
down_revision: Union[str, Sequence[str], None] = "c3a1f8e2b910"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "background_jobs",
        sa.Column("auto_signup_idempotency_key", sa.String(length=128), nullable=True),
    )
    op.create_unique_constraint(
        "uq_background_jobs_project_auto_signup_idem",
        "background_jobs",
        ["project_id", "auto_signup_idempotency_key"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    count = bind.execute(
        sa.text("SELECT COUNT(*) FROM background_jobs WHERE auto_signup_idempotency_key IS NOT NULL")
    ).scalar()
    if count and int(count) > 0:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} Auto Signup idempotency record(s) exist in background_jobs. "
            "Archive or clear them explicitly before dropping the unique constraint."
        )
    op.drop_constraint(
        "uq_background_jobs_project_auto_signup_idem",
        "background_jobs",
        type_="unique",
    )
    op.drop_column("background_jobs", "auto_signup_idempotency_key")
