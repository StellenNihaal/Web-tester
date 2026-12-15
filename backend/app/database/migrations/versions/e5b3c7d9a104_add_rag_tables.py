"""add_rag_tables

Revision ID: e5b3c7d9a104
Revises: d4e2a9c1f702
Create Date: 2026-12-14 15:55:00.000000

Creates rag_documents, rag_chunks, and rag_retrieval_logs tables for the shared RAG engine.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "e5b3c7d9a104"
down_revision: Union[str, Sequence[str], None] = "d4e2a9c1f702"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rag_documents",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "category",
            sa.Enum(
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
        ),
        sa.Column("source_name", sa.String(length=150), nullable=False),
        sa.Column("source_ref", sa.String(length=512), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column(
            "applicable_scope",
            sa.Enum("frontend", "backend", "auto_signup", "both", name="rag_scope_enum"),
            nullable=False,
        ),
        sa.Column(
            "trust_level",
            sa.Enum("curated_official", "internal_approved", name="rag_trust_level_enum"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_hash"),
    )
    op.create_index(op.f("ix_rag_documents_category"), "rag_documents", ["category"], unique=False)
    op.create_index(op.f("ix_rag_documents_applicable_scope"), "rag_documents", ["applicable_scope"], unique=False)

    op.create_table(
        "rag_chunks",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column("document_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("qdrant_point_id", sa.String(length=64), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["rag_documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("qdrant_point_id"),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_rag_chunks_doc_idx"),
    )
    op.create_index(op.f("ix_rag_chunks_content_hash"), "rag_chunks", ["content_hash"], unique=False)
    op.create_index(op.f("ix_rag_chunks_document_id"), "rag_chunks", ["document_id"], unique=False)
    op.create_index("ix_rag_chunks_doc_hash", "rag_chunks", ["document_id", "content_hash"], unique=False)

    op.create_table(
        "rag_retrieval_logs",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, nullable=False),
        sa.Column("project_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column(
            "consumer_type",
            sa.Enum(
                "frontend_gen",
                "backend_gen",
                "auto_signup_data",
                "auto_signup_scenario",
                name="rag_consumer_enum",
            ),
            nullable=False,
        ),
        sa.Column("query_summary", sa.String(length=512), nullable=False),
        sa.Column("retrieved_chunk_ids", sa.JSON(), nullable=False),
        sa.Column("relevance_scores", sa.JSON(), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rag_retrieval_logs_consumer_type"), "rag_retrieval_logs", ["consumer_type"], unique=False)
    op.create_index(op.f("ix_rag_retrieval_logs_project_id"), "rag_retrieval_logs", ["project_id"], unique=False)


def downgrade() -> None:
    op.drop_table("rag_retrieval_logs")
    op.drop_table("rag_chunks")
    op.drop_table("rag_documents")
