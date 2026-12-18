"""Crawl batches: the pages of one crawl, and the frontend test cases generated from them."""
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.discovery import CrawlBatch, DiscoveredPage
from app.models.test_case import TestCase


def newest_batch_id(db: Session, project_id: int) -> int | None:
    """Batch of the project's newest pages. None also covers pages saved before batches existed."""
    return (
        db.query(DiscoveredPage.crawl_batch_id)
        .filter(DiscoveredPage.project_id == project_id)
        .order_by(DiscoveredPage.id.desc())
        .limit(1)
        .scalar()
    )


def pages_of_batch(db: Session, project_id: int, crawl_batch_id: int | None = None) -> list[DiscoveredPage]:
    """Pages of exactly one crawl: the given batch, or the project's newest one. Never a mix."""
    batch_id = crawl_batch_id if crawl_batch_id is not None else newest_batch_id(db, project_id)
    return (
        db.query(DiscoveredPage)
        .filter(DiscoveredPage.project_id == project_id, DiscoveredPage.crawl_batch_id == batch_id)
        .order_by(DiscoveredPage.id.asc())
        .all()
    )


def batch_belongs_to_project(db: Session, project_id: int, crawl_batch_id: int) -> bool:
    return (
        db.query(CrawlBatch.id).filter(CrawlBatch.id == crawl_batch_id, CrawlBatch.project_id == project_id).first()
        is not None
    )


def list_batches(db: Session, project_id: int) -> list[dict[str, Any]]:
    """Newest first. `number` counts the project's own crawls, starting at 1."""
    batches = db.query(CrawlBatch).filter(CrawlBatch.project_id == project_id).order_by(CrawlBatch.id.asc()).all()
    case_counts = dict(
        db.query(TestCase.crawl_batch_id, func.count(TestCase.id))
        .filter(TestCase.project_id == project_id, TestCase.crawl_batch_id.isnot(None))
        .group_by(TestCase.crawl_batch_id)
        .all()
    )
    page_categories: dict[int, dict[str, int]] = {}
    for batch_id, category, count in (
        db.query(DiscoveredPage.crawl_batch_id, DiscoveredPage.category, func.count(DiscoveredPage.id))
        .filter(DiscoveredPage.project_id == project_id, DiscoveredPage.crawl_batch_id.isnot(None))
        .group_by(DiscoveredPage.crawl_batch_id, DiscoveredPage.category)
        .all()
    ):
        page_categories.setdefault(batch_id, {})[category] = count
    rows = [
        {
            "id": batch.id,
            "number": number,
            "start_url": batch.start_url,
            "page_count": batch.page_count,
            "test_case_count": case_counts.get(batch.id, 0),
            "page_categories": page_categories.get(batch.id, {}),
            "created_at": batch.created_at,
        }
        for number, batch in enumerate(batches, start=1)
    ]
    return rows[::-1]
