"""add_code_analyses

Revision ID: b2f4c6a81d53
Revises: a7c2e9f41b30
Create Date: 2026-12-31 12:00:00.000000

Adds the code_analyses table, 'code_analysis' to background_jobs.job_type and 'codebase' to discovered_endpoints.source.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "b2f4c6a81d53"
down_revision: Union[str, Sequence[str], None] = "a7c2e9f41b30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JOBS = (
    "website_crawl", "frontend_test_generation", "backend_test_generation",
    "frontend_execution", "backend_execution", "auto_signup", "api_capture", "seo_check",
)
_SOURCES = ("openapi", "browser_network", "postman", "manual")
_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")


def _change(table: str, column: str, name: str, old: tuple[str, ...], new: tuple[str, ...]) -> None:
    op.alter_column(
        table, column, existing_type=sa.Enum(*old, name=name), type_=sa.Enum(*new, name=name), existing_nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "code_analyses",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("source_name", sa.String(200), nullable=False),
        sa.Column("ai_used", sa.Boolean(), nullable=False),
        sa.Column("files_checked", sa.Integer(), nullable=False),
        sa.Column("endpoint_count", sa.Integer(), nullable=False),
        sa.Column("critical_count", sa.Integer(), nullable=False),
        sa.Column("high_count", sa.Integer(), nullable=False),
        sa.Column("medium_count", sa.Integer(), nullable=False),
        sa.Column("low_count", sa.Integer(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_code_analyses_project_id", "code_analyses", ["project_id"])
    _change("background_jobs", "job_type", "background_job_type_enum", _JOBS, (*_JOBS, "code_analysis"))
    _change("discovered_endpoints", "source", "endpoint_source_enum", _SOURCES, (*_SOURCES, "codebase"))


def downgrade() -> None:
    bind = op.get_bind()
    counts = [
        int(bind.execute(sa.text(query)).scalar() or 0)
        for query in (
            "SELECT COUNT(*) FROM background_jobs WHERE job_type = 'code_analysis'",
            "SELECT COUNT(*) FROM discovered_endpoints WHERE source = 'codebase'",
            "SELECT COUNT(*) FROM code_analyses",
        )
    ]
    if any(counts):
        raise RuntimeError(
            f"Refusing to downgrade: {counts[0]} 'code_analysis' job(s), {counts[1]} endpoint(s) from code and "
            f"{counts[2]} code analysis result(s) exist. Archive or delete them first."
        )
    _change("discovered_endpoints", "source", "endpoint_source_enum", (*_SOURCES, "codebase"), _SOURCES)
    _change("background_jobs", "job_type", "background_job_type_enum", (*_JOBS, "code_analysis"), _JOBS)
    op.drop_table("code_analyses")
