"""add_page_category

Revision ID: b8e6fa02d437
Revises: a7d5e9f1c326
Create Date: 2026-12-16 19:00:00.000000

Adds discovered_pages.category: the classification each crawl batch stores for its own pages.
"""
import json
from types import SimpleNamespace
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8e6fa02d437"
down_revision: Union[str, Sequence[str], None] = "a7d5e9f1c326"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "discovered_pages", sa.Column("category", sa.String(length=40), nullable=False, server_default="other")
    )

    # Pages crawled before this column existed get the same rules as new ones.
    from app.services.page_classifier import classify_page

    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, route_path, http_status, interactive_elements FROM discovered_pages")
    ).mappings().all()
    for row in rows:
        elements = row["interactive_elements"]
        page = SimpleNamespace(
            route_path=row["route_path"],
            http_status=row["http_status"],
            interactive_elements=json.loads(elements) if isinstance(elements, (str, bytes)) else elements,
        )
        conn.execute(
            sa.text("UPDATE discovered_pages SET category = :category WHERE id = :id"),
            {"category": classify_page(page), "id": row["id"]},
        )


def downgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM crawl_batches")).scalar()
    if count:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} crawl batch(es) exist, and a later upgrade cannot fully "
            "restore which pages and tests belong to them. Archive or clear crawl_batches first."
        )
    op.drop_column("discovered_pages", "category")
