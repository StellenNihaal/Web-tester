from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.security.rag_validator import RAGCategory, RAGScope, RAGTrustLevel


class RAGRetrievalFilters(BaseModel):
    """Validated metadata filters for hybrid RAG retrieval."""

    category: Optional[RAGCategory] = None
    subtopic: Optional[str] = Field(default=None, max_length=120)
    scope: Optional[RAGScope] = None
    tags: list[str] = Field(default_factory=list)
    trust_level: Optional[RAGTrustLevel] = None


class RetrievedKnowledgeChunk(BaseModel):
    """Ranked, validated, provenance-attributed QA knowledge chunk."""

    document_id: int
    chunk_id: int
    qdrant_point_id: str
    title: str
    version: str
    source_name: str
    source_ref: str
    category: RAGCategory
    applicable_scope: RAGScope
    trust_level: RAGTrustLevel
    content_hash: str
    content: str
    formatted_reference: str
    vector_score: Optional[float] = None
    bm25_score: Optional[float] = None
    rrf_score: float
    final_score: float
    retrieval_sources: list[Literal["vector", "bm25"]] = Field(default_factory=list)
    ranking_metadata: dict[str, Any] = Field(default_factory=dict)


class RAGRetrievalResult(BaseModel):
    """Controlled hybrid retrieval response with fallback observability."""

    query_hash: str
    retrieval_method: Literal["hybrid", "vector_only", "bm25_only", "empty", "unavailable"]
    degraded: bool = False
    fallback_reason: Optional[str] = None
    chunks: list[RetrievedKnowledgeChunk] = Field(default_factory=list)
    total_candidates: int = 0
    duration_ms: int = 0
    warnings: list[str] = Field(default_factory=list)
