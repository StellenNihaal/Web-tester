import hashlib
import logging
import time
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.project import Project
from app.models.rag import RAGChunk, RAGDocument, RAGRetrievalLog
from app.schemas.rag import RAGRetrievalFilters, RAGRetrievalResult, RetrievedKnowledgeChunk
from app.security.rag_validator import RAGSecurityError, format_untrusted_retrieved_chunk
from app.security.redaction import redact_sensitive_data
from app.services.rag_bm25 import BM25IndexManager, tokenize_for_bm25
from app.services.rag_qdrant import QdrantStore
from app.services.rag_test_sheets import SITE_TAG_PREFIX
from app.services.test_generator import GeminiClient

logger = logging.getLogger(__name__)


class RAGRetrievalService:
    """Hybrid Vector (Qdrant) + Lexical (BM25) + RRF retrieval with deterministic metadata reranking."""

    def __init__(
        self,
        db: Session,
        *,
        gemini_client: GeminiClient | None = None,
        qdrant_store: QdrantStore | None = None,
        bm25_manager: BM25IndexManager | None = None,
        vector_top_k: int | None = None,
        bm25_top_k: int | None = None,
        final_top_k: int | None = None,
        rrf_k: int | None = None,
        min_relevance_score: float | None = None,
        max_context_chars: int | None = None,
        retrieval_timeout_s: float | None = None,
        scope_weight: float | None = None,
        category_weight: float | None = None,
        trust_weight: float | None = None,
    ) -> None:
        self.db = db
        self.gemini_client = gemini_client or GeminiClient()
        self.qdrant_store = qdrant_store or QdrantStore()
        self.bm25_manager = bm25_manager or BM25IndexManager()

        self.vector_top_k = int(vector_top_k if vector_top_k is not None else settings.RAG_VECTOR_TOP_K)
        self.bm25_top_k = int(bm25_top_k if bm25_top_k is not None else settings.RAG_BM25_TOP_K)
        self.final_top_k = int(final_top_k if final_top_k is not None else settings.RAG_FINAL_TOP_K)
        self.rrf_k = int(rrf_k if rrf_k is not None else settings.RAG_RRF_K)
        self.min_relevance_score = float(
            min_relevance_score if min_relevance_score is not None else settings.RAG_MIN_RELEVANCE_SCORE
        )
        self.max_context_chars = int(
            max_context_chars if max_context_chars is not None else settings.RAG_MAX_CONTEXT_CHARS
        )
        self.retrieval_timeout_s = float(
            retrieval_timeout_s if retrieval_timeout_s is not None else settings.RAG_RETRIEVAL_TIMEOUT_S
        )
        self.scope_weight = float(scope_weight if scope_weight is not None else settings.RAG_SCOPE_WEIGHT)
        self.category_weight = float(category_weight if category_weight is not None else settings.RAG_CATEGORY_WEIGHT)
        self.trust_weight = float(trust_weight if trust_weight is not None else settings.RAG_TRUST_WEIGHT)

    def _chunks_of_other_sites(self, project_id: int | None) -> tuple[set[int], set[str]]:
        """Chunk and vector ids of knowledge that is about a website other than this project's (tag `site:<domain>`)."""
        project = self.db.get(Project, project_id) if project_id is not None else None
        host = (urlparse(project.base_url).hostname or "").lower() if project else ""
        chunk_ids: set[int] = set()
        point_ids: set[str] = set()
        rows = (
            self.db.query(RAGChunk.id, RAGChunk.qdrant_point_id, RAGChunk.metadata_json)
            .join(RAGDocument, RAGChunk.document_id == RAGDocument.id)
            .filter(RAGDocument.is_active.is_(True))
        )
        for chunk_id, point_id, metadata in rows:
            tags = [str(t).lower() for t in (metadata or {}).get("tags") or []]
            sites = [t.removeprefix(SITE_TAG_PREFIX) for t in tags if t.startswith(SITE_TAG_PREFIX)]
            if sites and not any(host == site or host.endswith(f".{site}") for site in sites):
                chunk_ids.add(chunk_id)
                point_ids.add(point_id)
        return chunk_ids, point_ids

    @staticmethod
    def _matches_filters(
        doc: RAGDocument,
        chunk: RAGChunk,
        filters: RAGRetrievalFilters,
    ) -> bool:
        if not doc.is_active:
            return False
        if filters.category and doc.category != filters.category:
            return False
        if filters.scope and filters.scope != "both":
            if doc.applicable_scope not in (filters.scope, "both"):
                return False
        if filters.trust_level and doc.trust_level != filters.trust_level:
            return False
        meta = chunk.metadata_json or {}
        if filters.tags:
            chunk_tags = {str(t).lower() for t in (meta.get("tags") or [])}
            wanted_tags = {str(t).lower() for t in filters.tags if str(t).strip()}
            if wanted_tags and chunk_tags.isdisjoint(wanted_tags):
                return False
        if filters.subtopic:
            sub_low = filters.subtopic.strip().lower()
            haystack = " ".join(
                [
                    doc.title or "",
                    str(meta.get("section_heading") or ""),
                    " ".join(str(t) for t in (meta.get("tags") or [])),
                    chunk.content or "",
                ]
            ).lower()
            if sub_low not in haystack:
                return False
        return True

    def retrieve(
        self,
        query: str,
        *,
        filters: RAGRetrievalFilters | dict[str, Any] | None = None,
        project_id: int | None = None,
        consumer_type: Literal["frontend_gen", "backend_gen", "auto_signup_data", "auto_signup_scenario"] = "frontend_gen",
    ) -> RAGRetrievalResult:
        """Execute hybrid vector + BM25 retrieval with RRF fusion, metadata reranking, and safe fallbacks."""
        t0 = time.monotonic()

        if isinstance(filters, dict):
            try:
                parsed_filters = RAGRetrievalFilters.model_validate(filters)
            except ValidationError as exc:
                raise ValueError(f"Invalid RAG metadata filters: {exc}") from exc
        elif filters is None:
            parsed_filters = RAGRetrievalFilters()
        else:
            parsed_filters = filters

        safe_query = str(redact_sensitive_data(query or "")).strip()
        query_hash = hashlib.sha256(safe_query.encode("utf-8")).hexdigest()
        warnings: list[str] = []

        if not safe_query:
            return RAGRetrievalResult(
                query_hash=query_hash,
                retrieval_method="empty",
                degraded=False,
                chunks=[],
                total_candidates=0,
                duration_ms=int((time.monotonic() - t0) * 1000),
                warnings=["Empty retrieval query."],
            )

        other_chunks, other_points = self._chunks_of_other_sites(project_id)

        # 1. Vector search (Gemini embed + Qdrant)
        vector_ok = False
        vector_hits: list[dict[str, Any]] = []
        vector_err: str | None = None
        try:
            q_vec = self.gemini_client.embed_text(safe_query, task_type="RETRIEVAL_QUERY")
            vector_hits = self.qdrant_store.search_vectors(
                q_vec,
                top_k=self.vector_top_k + len(other_points),
                category=parsed_filters.category,
                scope=parsed_filters.scope,
                tags=parsed_filters.tags or None,
                trust_level=parsed_filters.trust_level,
                timeout=self.retrieval_timeout_s,
            )
            vector_hits = [h for h in vector_hits if h["qdrant_point_id"] not in other_points][: self.vector_top_k]
            vector_ok = True
        except Exception as exc:
            vector_err = str(redact_sensitive_data(str(exc)))
            warnings.append(f"Vector retrieval failed: {vector_err}")
            logger.warning("RAG vector retrieval fallback triggered: %s", vector_err)

        # 2. BM25 lexical search
        bm25_ok = False
        bm25_hits: list[tuple[int, float]] = []
        bm25_err: str | None = None
        try:
            self.bm25_manager.load_or_rebuild(self.db)
            bm25_hits = self.bm25_manager.search_scores(safe_query, top_k=self.bm25_top_k + len(other_chunks))
            bm25_hits = [hit for hit in bm25_hits if hit[0] not in other_chunks][: self.bm25_top_k]
            bm25_ok = True
        except Exception as exc:
            bm25_err = str(redact_sensitive_data(str(exc)))
            warnings.append(f"BM25 retrieval failed: {bm25_err}")
            logger.warning("RAG BM25 retrieval fallback triggered: %s", bm25_err)

        # Determine retrieval method & degradation state honestly
        degraded = not (vector_ok and bm25_ok)
        fallback_reason: str | None = None
        if vector_ok and bm25_ok:
            retrieval_method: Literal["hybrid", "vector_only", "bm25_only", "empty", "unavailable"] = "hybrid"
        elif vector_ok:
            retrieval_method = "vector_only"
            fallback_reason = bm25_err
        elif bm25_ok:
            retrieval_method = "bm25_only"
            fallback_reason = vector_err
        else:
            duration_ms = int((time.monotonic() - t0) * 1000)
            self._log_retrieval(
                project_id=project_id,
                consumer_type=consumer_type,
                query_hash=query_hash,
                method="unavailable",
                chunk_ids=[],
                scores=[],
                degraded=True,
                duration_ms=duration_ms,
                warnings=warnings,
            )
            return RAGRetrievalResult(
                query_hash=query_hash,
                retrieval_method="unavailable",
                degraded=True,
                fallback_reason=f"vector={vector_err}; bm25={bm25_err}",
                chunks=[],
                total_candidates=0,
                duration_ms=duration_ms,
                warnings=warnings,
            )

        # 3. Resolve candidate chunks from MySQL (authoritative active state & provenance)
        vec_rank_by_pid: dict[str, tuple[int, float]] = {
            h["qdrant_point_id"]: (idx + 1, float(h["score"]))
            for idx, h in enumerate(vector_hits)
        }
        bm25_rank_by_cid: dict[int, tuple[int, float]] = {
            cid: (idx + 1, float(score))
            for idx, (cid, score) in enumerate(bm25_hits)
        }

        chunk_map: dict[int, tuple[RAGChunk, RAGDocument]] = {}
        try:
            if vec_rank_by_pid:
                rows = (
                    self.db.query(RAGChunk, RAGDocument)
                    .join(RAGDocument, RAGChunk.document_id == RAGDocument.id)
                    .filter(RAGChunk.qdrant_point_id.in_(list(vec_rank_by_pid.keys())))
                    .all()
                )
                for ch, doc in rows:
                    chunk_map[ch.id] = (ch, doc)
            if bm25_rank_by_cid:
                rows = (
                    self.db.query(RAGChunk, RAGDocument)
                    .join(RAGDocument, RAGChunk.document_id == RAGDocument.id)
                    .filter(RAGChunk.id.in_(list(bm25_rank_by_cid.keys())))
                    .all()
                )
                for ch, doc in rows:
                    chunk_map[ch.id] = (ch, doc)
        except Exception as exc:
            db_err = str(redact_sensitive_data(str(exc)))
            warnings.append(f"Database resolution failed: {db_err}")
            return RAGRetrievalResult(
                query_hash=query_hash,
                retrieval_method="unavailable",
                degraded=True,
                fallback_reason=db_err,
                chunks=[],
                total_candidates=0,
                duration_ms=int((time.monotonic() - t0) * 1000),
                warnings=warnings,
            )

        # 4. RRF fusion + relevance threshold + deterministic metadata reranking
        query_tokens = set(tokenize_for_bm25(safe_query))
        scored_candidates: list[RetrievedKnowledgeChunk] = []

        for cid, (ch, doc) in chunk_map.items():
            if not self._matches_filters(doc, ch, parsed_filters):
                continue

            rrf = 0.0
            vec_score: float | None = None
            bm25_score: float | None = None
            sources: list[Literal["vector", "bm25"]] = []

            if ch.qdrant_point_id in vec_rank_by_pid:
                v_rank, v_score = vec_rank_by_pid[ch.qdrant_point_id]
                rrf += 1.0 / (self.rrf_k + v_rank)
                vec_score = v_score
                sources.append("vector")

            if cid in bm25_rank_by_cid:
                b_rank, b_score = bm25_rank_by_cid[cid]
                rrf += 1.0 / (self.rrf_k + b_rank)
                bm25_score = b_score
                sources.append("bm25")

            # Enforce relevance threshold on RRF score BEFORE metadata boosts
            if rrf < self.min_relevance_score:
                continue

            # Deterministic metadata boosts
            scope_boost = 0.0
            if parsed_filters.scope and parsed_filters.scope != "both":
                if doc.applicable_scope == parsed_filters.scope:
                    scope_boost = self.scope_weight
                elif doc.applicable_scope == "both":
                    scope_boost = 0.5 * self.scope_weight

            meta = ch.metadata_json or {}
            tag_tokens = {str(t).lower() for t in (meta.get("tags") or [])}
            cat_boost = 0.0
            if parsed_filters.category == doc.category or not query_tokens.isdisjoint(tag_tokens):
                cat_boost = self.category_weight

            trust_boost = (
                self.trust_weight
                if doc.trust_level == "curated_official"
                else 0.5 * self.trust_weight
            )

            final_score = rrf + scope_boost + cat_boost + trust_boost

            try:
                formatted_ref = format_untrusted_retrieved_chunk(
                    ch.content,
                    source_name=doc.source_name,
                    source_ref=doc.source_ref,
                    version=doc.version,
                    category=doc.category,
                )
            except RAGSecurityError as sec_exc:
                warnings.append(f"Skipped chunk {ch.id} failing security validation: {sec_exc}")
                continue

            scored_candidates.append(
                RetrievedKnowledgeChunk(
                    document_id=doc.id,
                    chunk_id=ch.id,
                    qdrant_point_id=ch.qdrant_point_id,
                    title=doc.title,
                    version=doc.version,
                    source_name=doc.source_name,
                    source_ref=doc.source_ref,
                    category=doc.category,  # type: ignore[arg-type]
                    applicable_scope=doc.applicable_scope,  # type: ignore[arg-type]
                    trust_level=doc.trust_level,  # type: ignore[arg-type]
                    content_hash=ch.content_hash,
                    content=ch.content,
                    formatted_reference=formatted_ref,
                    vector_score=vec_score,
                    bm25_score=bm25_score,
                    rrf_score=round(rrf, 6),
                    final_score=round(final_score, 6),
                    retrieval_sources=sources,
                    ranking_metadata={
                        "scope_boost": round(scope_boost, 6),
                        "category_boost": round(cat_boost, 6),
                        "trust_boost": round(trust_boost, 6),
                    },
                )
            )

        scored_candidates.sort(
            key=lambda c: (-c.final_score, -c.rrf_score, c.chunk_id)
        )

        # Enforce final_top_k and max_context_chars budget
        selected: list[RetrievedKnowledgeChunk] = []
        used_chars = 0
        for cand in scored_candidates:
            if len(selected) >= self.final_top_k:
                break
            cand_len = len(cand.formatted_reference)
            if selected and (used_chars + cand_len > self.max_context_chars):
                break
            if not selected and cand_len > self.max_context_chars:
                # Truncate single oversized reference only if it's the first item
                cand = cand.model_copy(
                    update={"formatted_reference": cand.formatted_reference[: self.max_context_chars]}
                )
            selected.append(cand)
            used_chars += len(cand.formatted_reference)

        if not selected and retrieval_method == "hybrid" and not chunk_map:
            retrieval_method = "empty"

        duration_ms = int((time.monotonic() - t0) * 1000)
        self._log_retrieval(
            project_id=project_id,
            consumer_type=consumer_type,
            query_hash=query_hash,
            method=retrieval_method,
            chunk_ids=[c.chunk_id for c in selected],
            scores=[c.final_score for c in selected],
            degraded=degraded,
            duration_ms=duration_ms,
            warnings=warnings,
        )

        return RAGRetrievalResult(
            query_hash=query_hash,
            retrieval_method=retrieval_method,
            degraded=degraded,
            fallback_reason=fallback_reason,
            chunks=selected,
            total_candidates=len(chunk_map),
            duration_ms=duration_ms,
            warnings=warnings,
        )

    def _log_retrieval(
        self,
        *,
        project_id: int | None,
        consumer_type: Literal["frontend_gen", "backend_gen", "auto_signup_data", "auto_signup_scenario"],
        query_hash: str,
        method: str,
        chunk_ids: list[int],
        scores: list[float],
        degraded: bool,
        duration_ms: int,
        warnings: list[str],
    ) -> None:
        if project_id is None:
            return
        try:
            summary = f"sha256:{query_hash[:16]} method={method} count={len(chunk_ids)} ms={duration_ms}"
            log_row = RAGRetrievalLog(
                project_id=project_id,
                consumer_type=consumer_type,
                query_summary=summary[:512],
                retrieved_chunk_ids=chunk_ids,
                relevance_scores=scores,
                fallback_used=degraded,
            )
            self.db.add(log_row)
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            warnings.append(f"Retrieval logging skipped: {exc}")
