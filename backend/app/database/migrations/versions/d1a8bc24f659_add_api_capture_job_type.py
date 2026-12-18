"""add_api_capture_job_type

Revision ID: d1a8bc24f659
Revises: c9f7ab13e548
Create Date: 2026-12-16 21:00:00.000000

Adds 'api_capture' to background_jobs.job_type.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d1a8bc24f659"
down_revision: Union[str, Sequence[str], None] = "c9f7ab13e548"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BEFORE = (
    "website_crawl", "frontend_test_generation", "backend_test_generation",
    "frontend_execution", "backend_execution", "auto_signup",
)


def _change(old: tuple[str, ...], new: tuple[str, ...]) -> None:
    op.alter_column(
        "background_jobs",
        "job_type",
        existing_type=sa.Enum(*old, name="background_job_type_enum"),
        type_=sa.Enum(*new, name="background_job_type_enum"),
        existing_nullable=False,
    )


def upgrade() -> None:
    _change(_BEFORE, (*_BEFORE, "api_capture"))


def downgrade() -> None:
    count = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM background_jobs WHERE job_type = 'api_capture'")
    ).scalar()
    if count:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} 'api_capture' job record(s) exist in background_jobs. "
            "Archive or delete them first."
        )
    _change((*_BEFORE, "api_capture"), _BEFORE)
