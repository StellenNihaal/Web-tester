"""add_crawl_batches

Revision ID: a7d5e9f1c326
Revises: f6c4d8e0b215
Create Date: 2026-12-16 18:00:00.000000

Adds crawl_batches (one row per crawl that found pages) and links discovered pages and
frontend test cases to it. Existing rows are linked only where the job history shows which
crawl they belong to; the rest stay NULL.
"""
import json
from typing import Any, Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "a7d5e9f1c326"
down_revision: Union[str, Sequence[str], None] = "f6c4d8e0b215"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BigId = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
DateTime6 = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.create_table(
        "crawl_batches",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("project_id", BigId, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("start_url", sa.String(length=1024), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("created_at", DateTime6, nullable=False),
    )
    op.create_index("ix_crawl_batches_project_id", "crawl_batches", ["project_id"])

    op.add_column("discovered_pages", sa.Column("crawl_batch_id", BigId, nullable=True))
    op.create_foreign_key(
        "fk_discovered_pages_crawl_batch", "discovered_pages", "crawl_batches",
        ["crawl_batch_id"], ["id"], ondelete="CASCADE",
    )
    op.add_column("test_cases", sa.Column("crawl_batch_id", BigId, nullable=True))
    op.create_foreign_key(
        "fk_test_cases_crawl_batch", "test_cases", "crawl_batches",
        ["crawl_batch_id"], ["id"], ondelete="SET NULL",
    )
    _link_existing_rows(op.get_bind())


def downgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM crawl_batches")).scalar()
    if count:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} crawl batch(es) exist, and a later upgrade cannot fully "
            "restore which pages and tests belong to them. Archive or clear crawl_batches first."
        )
    op.drop_constraint("fk_test_cases_crawl_batch", "test_cases", type_="foreignkey")
    op.drop_column("test_cases", "crawl_batch_id")
    op.drop_constraint("fk_discovered_pages_crawl_batch", "discovered_pages", type_="foreignkey")
    op.drop_column("discovered_pages", "crawl_batch_id")
    op.drop_table("crawl_batches")


def _as_dict(value: Any) -> dict[str, Any]:
    parsed = json.loads(value) if isinstance(value, (str, bytes)) else value
    return parsed if isinstance(parsed, dict) else {}


def _link_existing_rows(conn: sa.engine.Connection) -> None:
    """Until now every crawl replaced the pages of the one before it, so a test generated between
    two crawls can only come from the pages of the first of them."""
    crawls = conn.execute(
        sa.text(
            "SELECT j.project_id, j.status, j.completed_at, j.request_payload, j.result_reference, p.base_url"
            " FROM background_jobs j JOIN projects p ON p.id = j.project_id"
            " WHERE j.job_type = 'website_crawl' AND j.started_at IS NOT NULL AND j.completed_at IS NOT NULL"
            " ORDER BY j.project_id, j.completed_at"
        )
    ).mappings().all()

    for index, crawl in enumerate(crawls):
        page_ids = _as_dict(crawl["result_reference"]).get("page_ids") or []
        if crawl["status"] != "completed" or not page_ids:
            continue  # it may have replaced the pages, so tests after it stay unlinked
        project_id, finished = crawl["project_id"], crawl["completed_at"]
        following = crawls[index + 1] if index + 1 < len(crawls) else None
        until = following["completed_at"] if following and following["project_id"] == project_id else None

        batch_id = conn.execute(
            sa.text(
                "INSERT INTO crawl_batches (project_id, start_url, page_count, created_at)"
                " VALUES (:project_id, :start_url, :page_count, :created_at)"
            ),
            {
                "project_id": project_id,
                "start_url": _as_dict(crawl["request_payload"]).get("start_url") or crawl["base_url"],
                "page_count": len(page_ids),
                "created_at": finished,
            },
        ).lastrowid
        conn.execute(
            sa.text(
                "UPDATE discovered_pages SET crawl_batch_id = :batch WHERE project_id = :project_id AND id IN :ids"
            ).bindparams(sa.bindparam("ids", expanding=True)),
            {"batch": batch_id, "project_id": project_id, "ids": page_ids},
        )
        # Tests from a functional plan or an Auto Signup batch do not come from crawled pages.
        conn.execute(
            sa.text(
                "UPDATE test_cases SET crawl_batch_id = :batch"
                " WHERE project_id = :project_id AND module_type = 'frontend' AND created_at >= :since"
                " AND (:until IS NULL OR created_at < :until)"
                " AND JSON_EXTRACT(structured_definition, '$.plan_id') IS NULL"
                " AND JSON_EXTRACT(structured_definition, '$.auto_signup_batch_id') IS NULL"
            ),
            {"batch": batch_id, "project_id": project_id, "since": finished, "until": until},
        )
