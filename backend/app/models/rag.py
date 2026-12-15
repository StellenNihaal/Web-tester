from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Enum, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, DateTime6, TimestampMixin, UnsignedBigInt, utc_now


class RAGDocument(Base, TimestampMixin):
    """Curated QA knowledge document with provenance, versioning, and content hash."""

    __tablename__ = "rag_documents"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(
        Enum(
            "testing_fundamentals",
            "testing_techniques",
            "istqb",
            "owasp_wstg",
            "accessibility",
            "functional_patterns",
            "edge_cases",
            "expected_outcomes",
            name="rag_category_enum",
        ),
        nullable=False,
        index=True,
    )
    source_name: Mapped[str] = mapped_column(String(150), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    version: Mapped[str] = mapped_column(String(50), default="1.0", nullable=False)
    applicable_scope: Mapped[str] = mapped_column(
        Enum("frontend", "backend", "auto_signup", "both", name="rag_scope_enum"),
        default="both",
        nullable=False,
        index=True,
    )
    trust_level: Mapped[str] = mapped_column(
        Enum("curated_official", "internal_approved", name="rag_trust_level_enum"),
        default="curated_official",
        nullable=False,
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    chunks = relationship("RAGChunk", back_populates="document", cascade="all, delete-orphan")


class RAGChunk(Base):
    """Sanitized, embedded chunk linked to Qdrant point ID and parent RAGDocument."""

    __tablename__ = "rag_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_rag_chunks_doc_idx"),
        Index("ix_rag_chunks_doc_hash", "document_id", "content_hash"),
    )

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("rag_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    qdrant_point_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)

    document = relationship("RAGDocument", back_populates="chunks")


class RAGRetrievalLog(Base):
    """Audit log of RAG retrieval queries, returned chunk IDs, scores, and fallback status."""

    __tablename__ = "rag_retrieval_logs"

    id: Mapped[int] = mapped_column(UnsignedBigInt, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        UnsignedBigInt, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    consumer_type: Mapped[str] = mapped_column(
        Enum(
            "frontend_gen",
            "backend_gen",
            "auto_signup_data",
            "auto_signup_scenario",
            name="rag_consumer_enum",
        ),
        nullable=False,
        index=True,
    )
    query_summary: Mapped[str] = mapped_column(String(512), nullable=False)
    retrieved_chunk_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    relevance_scores: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime6, default=utc_now, nullable=False)

    project = relationship("Project")
