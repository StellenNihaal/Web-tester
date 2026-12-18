import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.rag import RAGChunk, RAGDocument
from app.security.rag_validator import (
    RAGCategory,
    RAGScope,
    RAGTrustLevel,
    validate_and_prepare_document,
)
from app.services.rag_bm25 import BM25IndexManager
from app.services.rag_chunker import chunk_document
from app.services.rag_qdrant import QdrantStore
from app.services.test_generator import GeminiClient

logger = logging.getLogger(__name__)


class RAGIngestionService:
    """Orchestrates validated, idempotent, MySQL+Qdrant-consistent knowledge ingestion and BM25 indexing."""

    def __init__(
        self,
        db: Session,
        *,
        gemini_client: GeminiClient | None = None,
        qdrant_store: QdrantStore | None = None,
        bm25_manager: BM25IndexManager | None = None,
        max_chunk_tokens: int = 320,
        overlap_tokens: int = 40,
    ) -> None:
        self.db = db
        self.gemini_client = gemini_client or GeminiClient()
        self.qdrant_store = qdrant_store or QdrantStore()
        self.bm25_manager = bm25_manager or BM25IndexManager()
        self.max_chunk_tokens = max_chunk_tokens
        self.overlap_tokens = overlap_tokens

    def ingest_document(
        self,
        *,
        title: str,
        category: RAGCategory,
        source_name: str,
        source_ref: str,
        version: str,
        content: str,
        applicable_scope: RAGScope = "both",
        trust_level: RAGTrustLevel = "curated_official",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Validate -> sanitize -> chunk -> hash -> embed -> store in MySQL -> upsert Qdrant -> rebuild BM25."""
        # 1-2. Validate & sanitize untrusted input + preserve provenance
        doc_data = validate_and_prepare_document(
            title=title,
            category=category,
            source_name=source_name,
            source_ref=source_ref,
            version=version,
            content=content,
            applicable_scope=applicable_scope,
            trust_level=trust_level,
            tags=tags,
        )

        # 3. Idempotent duplicate check by content_hash
        existing_same = (
            self.db.query(RAGDocument)
            .filter(RAGDocument.content_hash == doc_data.content_hash)
            .first()
        )
        if existing_same is not None:
            if not existing_same.is_active:
                existing_same.is_active = True
                self.db.commit()
                self.bm25_manager.rebuild_from_db(self.db)
            retagged = self._replace_tags(existing_same, doc_data.tags)
            return {
                "status": "tags_updated" if retagged else "duplicate_skipped",
                "document_id": existing_same.id,
                "version": existing_same.version,
                "chunks_count": len(existing_same.chunks),
            }

        # Check for prior version of the same logical document
        prior_docs = (
            self.db.query(RAGDocument)
            .filter(
                RAGDocument.title == doc_data.title,
                RAGDocument.source_name == doc_data.source_name,
                RAGDocument.category == doc_data.category,
                RAGDocument.is_active.is_(True),
            )
            .all()
        )

        # 4. Semantic chunking
        drafts = chunk_document(
            doc_data,
            max_tokens=self.max_chunk_tokens,
            overlap_tokens=self.overlap_tokens,
        )
        if not drafts:
            raise ValueError("Document produced zero chunks after sanitization.")

        # 5. Embed before mutating DB or Qdrant so embedding failure leaves state untouched
        vectors = self.gemini_client.embed_batch(
            [d.content for d in drafts],
            task_type="RETRIEVAL_DOCUMENT",
        )

        # 6. Persist to MySQL (flush only) and upsert to Qdrant before committing
        new_doc = RAGDocument(
            title=doc_data.title,
            category=doc_data.category,
            source_name=doc_data.source_name,
            source_ref=doc_data.source_ref,
            version=doc_data.version,
            applicable_scope=doc_data.applicable_scope,
            trust_level=doc_data.trust_level,
            content_hash=doc_data.content_hash,
            is_active=True,
        )
        self.db.add(new_doc)
        self.db.flush()

        new_point_ids: list[str] = []
        qdrant_points: list[dict[str, Any]] = []
        for draft, vec in zip(drafts, vectors):
            pid = str(uuid.uuid4())
            new_point_ids.append(pid)
            chunk_row = RAGChunk(
                document_id=new_doc.id,
                qdrant_point_id=pid,
                chunk_index=draft.chunk_index,
                content=draft.content,
                metadata_json=draft.metadata_json,
                token_count=draft.token_count,
                content_hash=draft.content_hash,
            )
            self.db.add(chunk_row)
            qdrant_points.append(
                {
                    "id": pid,
                    "vector": vec,
                    "payload": {
                        **draft.metadata_json,
                        "doc_id": new_doc.id,
                        "content": draft.content,
                    },
                }
            )

        self.db.flush()

        try:
            self.qdrant_store.upsert_points(qdrant_points)
        except Exception:
            self.db.rollback()
            raise

        # Supersede prior versions in DB & Qdrant
        old_point_ids: list[str] = []
        for old_doc in prior_docs:
            old_doc.is_active = False
            for ch in old_doc.chunks:
                old_point_ids.append(ch.qdrant_point_id)

        try:
            self.db.commit()
        except Exception:
            self.db.rollback()
            try:
                self.qdrant_store.delete_points_by_ids(new_point_ids)
            except Exception:
                logger.warning("Compensating Qdrant delete failed for point IDs %s", new_point_ids)
            raise

        if old_point_ids:
            try:
                self.qdrant_store.delete_points_by_ids(old_point_ids)
            except Exception as exc:
                logger.warning("Failed to prune superseded Qdrant points %s: %s", old_point_ids, exc)

        self.bm25_manager.rebuild_from_db(self.db)
        return {
            "status": "updated" if prior_docs else "ingested",
            "document_id": new_doc.id,
            "version": new_doc.version,
            "chunks_count": len(drafts),
            "superseded_document_ids": [d.id for d in prior_docs],
        }

    def _replace_tags(self, document: RAGDocument, tags: list[str]) -> bool:
        """Give a stored document other tags. Its text is the same, so it needs no new embeddings."""
        changed = [c for c in document.chunks if (c.metadata_json or {}).get("tags", []) != tags]
        if not changed:
            return False
        self.qdrant_store.set_tags([c.qdrant_point_id for c in changed], tags)
        for chunk in changed:
            chunk.metadata_json = {**(chunk.metadata_json or {}), "tags": tags}
        self.db.commit()
        self.bm25_manager.rebuild_from_db(self.db)
        return True

    def delete_document(self, document_id: int) -> bool:
        """Delete a RAGDocument and its chunks from both Qdrant and MySQL, then rebuild BM25."""
        doc = self.db.query(RAGDocument).filter(RAGDocument.id == document_id).first()
        if doc is None:
            return False

        point_ids = [c.qdrant_point_id for c in doc.chunks]
        if point_ids:
            self.qdrant_store.delete_points_by_ids(point_ids)

        self.db.delete(doc)
        self.db.commit()
        self.bm25_manager.rebuild_from_db(self.db)
        return True

    def recover_indexes(self) -> dict[str, int]:
        """Rebuild BM25 from MySQL and ensure Qdrant collection/points are synchronized for active docs."""
        self.qdrant_store.ensure_collection()
        active_docs = (
            self.db.query(RAGDocument)
            .filter(RAGDocument.is_active.is_(True))
            .all()
        )
        synced_points = 0
        for doc in active_docs:
            chunks = sorted(doc.chunks, key=lambda c: c.chunk_index)
            if not chunks:
                continue
            vectors = self.gemini_client.embed_batch(
                [c.content for c in chunks],
                task_type="RETRIEVAL_DOCUMENT",
            )
            pts = [
                {
                    "id": c.qdrant_point_id,
                    "vector": vec,
                    "payload": {
                        **(c.metadata_json or {}),
                        "doc_id": doc.id,
                        "content": c.content,
                    },
                }
                for c, vec in zip(chunks, vectors)
            ]
            self.qdrant_store.upsert_points(pts)
            synced_points += len(pts)

        bm25_count = self.bm25_manager.rebuild_from_db(self.db)
        return {"documents_synced": len(active_docs), "points_synced": synced_points, "bm25_chunks": bm25_count}
