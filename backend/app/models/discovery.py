from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, Enum, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, UnsignedBigInt, utc_now


class CrawlBatch(Base):
    """One crawl that found pages. Its pages, and the tests generated from them, belong together."""

    __tablename__ = "crawl_batches"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    start_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)


class DiscoveredPage(Base):
    """Route and DOM metadata discovered by the Frontend Discovery Engine."""

    __tablename__ = "discovered_pages"
    __table_args__ = (
        Index("ix_discovered_pages_project_route", "project_id", "route_path", mysql_length={"route_path": 255}),
    )

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    crawl_batch_id: Mapped[Optional[int]] = mapped_column(
        UnsignedBigInt, ForeignKey("crawl_batches.id", ondelete="CASCADE"), nullable=True
    )
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    route_path: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    category: Mapped[str] = mapped_column(String(40), default="other", server_default="other", nullable=False)
    requires_auth: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    interactive_elements: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    navigation_links: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    project = relationship("Project", back_populates="discovered_pages")


class DiscoveredEndpoint(Base):
    """API endpoint discovered from OpenAPI, browser network, Postman, manual entry, or the source code."""

    __tablename__ = "discovered_endpoints"
    __table_args__ = (
        Index(
            "ix_discovered_endpoints_project_method_path",
            "project_id",
            "method",
            "path",
            mysql_length={"path": 255},
        ),
    )

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(
        Enum("openapi", "browser_network", "postman", "manual", "codebase", name="endpoint_source_enum"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(
        Enum("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", name="http_method_enum"),
        nullable=False,
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    full_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    auth_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_destructive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    request_schema: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    response_schema: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    headers_template: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime6, default=utc_now, nullable=False
    )

    project = relationship("Project", back_populates="discovered_endpoints")
