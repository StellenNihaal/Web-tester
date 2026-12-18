from pathlib import Path
from types import SimpleNamespace

import pytest
from rank_bm25 import BM25Okapi

from app.database.session import SessionLocal
from app.models.project import Project
from app.models.rag import RAGChunk, RAGDocument, RAGRetrievalLog
from app.models.user import User
from app.services.rag_bm25 import BM25IndexManager
from app.services.rag_ingestion import RAGIngestionService
from app.services.rag_qdrant import QdrantStore
from app.services.rag_retrieval import RAGRetrievalService
from app.services.test_generator import GeminiAPIError


class FakeHybridQdrantClient:
    """In-memory Qdrant mock supporting query_points, upsert, and delete."""

    def __init__(self, *, fail_query: bool = False) -> None:
        self.collections: dict[str, int] = {}
        self.points: dict[str, dict] = {}
        self.fail_query = fail_query

    def get_collections(self):
        return SimpleNamespace(collections=[SimpleNamespace(name=n) for n in self.collections])

    def create_collection(self, collection_name: str, vectors_config):
        self.collections[collection_name] = vectors_config.size

    def create_payload_index(self, **kwargs):
        return None

    def get_collection(self, collection_name: str):
        dim = self.collections[collection_name]
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=SimpleNamespace(size=dim))))

    def upsert(self, collection_name: str, points: list, wait: bool = True):
        for pt in points:
            self.points[str(pt.id)] = {"vector": pt.vector, "payload": pt.payload}

    def delete(self, collection_name: str, points_selector, wait: bool = True):
        ids = getattr(points_selector, "points", None)
        if ids is not None:
            for pid in ids:
                self.points.pop(str(pid), None)

    def query_points(self, collection_name: str, query: list[float], query_filter=None, limit: int = 10, **kwargs):
        if self.fail_query:
            raise RuntimeError("Qdrant search connection error")
        scored = []
        for pid, entry in self.points.items():
            vec = entry["vector"]
            dot = sum(a * b for a, b in zip(query, vec))
            scored.append(SimpleNamespace(id=pid, score=dot, payload=entry["payload"]))
        scored.sort(key=lambda x: x.score, reverse=True)
        return SimpleNamespace(points=scored[:limit])


class FakeDeterministicEmbedder:
    """Maps specific keywords to orthogonal vector directions so vector ranking is deterministic."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def _vec(self, text: str) -> list[float]:
        low = text.lower()
        return [
            1.0 if ("signup" in low or "password" in low) else 0.1,
            1.0 if ("api" in low or "409" in low) else 0.1,
            1.0 if ("accessibility" in low or "aria" in low) else 0.1,
            0.2,
        ]

    def embed_text(self, text: str, *, task_type: str = "RETRIEVAL_QUERY") -> list[float]:
        if self.fail:
            raise GeminiAPIError(503, "Gemini embedding unavailable")
        return self._vec(text)

    def embed_batch(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT", batch_size: int | None = None):
        if self.fail:
            raise GeminiAPIError(503, "Gemini embedding unavailable")
        return [self._vec(t) for t in texts]


class _OnlyNewKnowledge(BM25IndexManager):
    """The database may already hold knowledge for the app itself; this test looks only at what it adds."""

    def __init__(self, db, index_path: Path) -> None:
        super().__init__(index_path=index_path)
        self._existing = {chunk_id for (chunk_id,) in db.query(RAGChunk.id)}

    def rebuild_from_db(self, db) -> int:
        super().rebuild_from_db(db)
        new = [(c, t) for c, t in zip(self.chunk_ids, self.tokenized_corpus) if c not in self._existing]
        self.chunk_ids = [c for c, _ in new]
        self.tokenized_corpus = [t for _, t in new]
        self._bm25 = BM25Okapi(self.tokenized_corpus) if new else None
        self._save_snapshot()
        return len(new)


def test_hybrid_retrieval_rrf_metadata_fallback_logging_and_security(tmp_path: Path) -> None:
    """Comprehensive mocked-Qdrant/embedder + real MySQL/BM25 tests for RAG Chunk 4."""
    db = SessionLocal()
    created_doc_ids: list[int] = []
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="RAG Retrieval Test Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        q_client = FakeHybridQdrantClient()
        q_store = QdrantStore(client=q_client, vector_size=4)
        bm25 = _OnlyNewKnowledge(db, tmp_path / "bm25.json")
        embedder = FakeDeterministicEmbedder()
        ing = RAGIngestionService(db, gemini_client=embedder, qdrant_store=q_store, bm25_manager=bm25)  # type: ignore[arg-type]

        # 1. Empty knowledge base
        empty_svc = RAGRetrievalService(db, gemini_client=embedder, qdrant_store=q_store, bm25_manager=bm25)  # type: ignore[arg-type]
        empty_res = empty_svc.retrieve("signup password validation", project_id=proj.id)
        assert empty_res.retrieval_method == "empty"
        assert empty_res.chunks == []

        # Ingest diverse documents across scopes, categories, and trust levels
        d_signup = ing.ingest_document(
            title="Signup Password & Mismatch Rules",
            category="testing_techniques",
            source_name="ISTQB",
            source_ref="ISTQB-SIGNUP-1",
            version="1.0",
            applicable_scope="auto_signup",
            trust_level="curated_official",
            tags=["signup", "password"],
            content="# Signup Validation\nVerify password mismatch, weak password, and required email rules.",
        )
        created_doc_ids.append(d_signup["document_id"])

        d_api = ing.ingest_document(
            title="API 409 Duplicate Handling",
            category="owasp_wstg",
            source_name="OWASP",
            source_ref="WSTG-API-409",
            version="4.2",
            applicable_scope="backend",
            trust_level="curated_official",
            tags=["api", "409"],
            content="# API Duplicate Rejection\nExpect HTTP 409 on duplicate resource creation.",
        )
        created_doc_ids.append(d_api["document_id"])

        d_internal = ing.ingest_document(
            title="Internal Password Note",
            category="testing_techniques",
            source_name="Internal Wiki",
            source_ref="INT-PW-1",
            version="1.0",
            applicable_scope="both",
            trust_level="internal_approved",
            tags=["signup", "password"],
            content="# Signup Validation\nVerify password mismatch, weak password, and required email rules.",
        )
        created_doc_ids.append(d_internal["document_id"])

        d_inactive = ing.ingest_document(
            title="Deprecated Signup Rule",
            category="testing_techniques",
            source_name="Old Doc",
            source_ref="OLD-1",
            version="0.1",
            applicable_scope="auto_signup",
            trust_level="curated_official",
            tags=["signup", "password"],
            content="# Signup Validation\nDeprecated password rule.",
        )
        created_doc_ids.append(d_inactive["document_id"])
        inactive_row = db.query(RAGDocument).filter(RAGDocument.id == d_inactive["document_id"]).first()
        inactive_row.is_active = False
        db.commit()
        bm25.rebuild_from_db(db)

        # 2. Hybrid retrieval + RRF + trust/scope ranking + deterministic ordering + inactive exclusion
        svc = RAGRetrievalService(db, gemini_client=embedder, qdrant_store=q_store, bm25_manager=bm25)  # type: ignore[arg-type]
        res1 = svc.retrieve(
            "signup password mismatch password=RawSecret99",
            filters={"scope": "auto_signup"},
            project_id=proj.id,
            consumer_type="auto_signup_scenario",
        )
        res2 = svc.retrieve(
            "signup password mismatch password=RawSecret99",
            filters={"scope": "auto_signup"},
            project_id=proj.id,
            consumer_type="auto_signup_scenario",
        )
        assert res1.retrieval_method == "hybrid"
        assert res1.degraded is False
        assert [c.chunk_id for c in res1.chunks] == [c.chunk_id for c in res2.chunks]
        # Inactive doc excluded; backend-only doc excluded by auto_signup scope
        returned_doc_ids = [c.document_id for c in res1.chunks]
        assert d_inactive["document_id"] not in returned_doc_ids
        assert d_api["document_id"] not in returned_doc_ids
        # curated_official + exact scope auto_signup ranks #1 above internal_approved + both
        assert res1.chunks[0].document_id == d_signup["document_id"]
        assert "vector" in res1.chunks[0].retrieval_sources and "bm25" in res1.chunks[0].retrieval_sources
        assert '<retrieved_qa_reference trust="untrusted_advisory"' in res1.chunks[0].formatted_reference

        # 3. Retrieval logging uses query_hash and never logs raw secrets
        log_row = db.query(RAGRetrievalLog).filter(RAGRetrievalLog.project_id == proj.id).order_by(RAGRetrievalLog.id.desc()).first()
        assert log_row is not None
        assert "RawSecret99" not in log_row.query_summary
        assert f"sha256:{res1.query_hash[:16]}" in log_row.query_summary

        # 4. Metadata filters (category, trust_level, tags, subtopic) + invalid filter rejection
        api_res = svc.retrieve("409 duplicate", filters={"category": "owasp_wstg", "scope": "backend", "tags": ["409"]})
        assert len(api_res.chunks) == 1
        assert api_res.chunks[0].document_id == d_api["document_id"]

        with pytest.raises(ValueError, match="Invalid RAG metadata filters"):
            svc.retrieve("test", filters={"category": "nonexistent_category"})

        # 5. Relevance threshold & context size limits
        high_thresh_svc = RAGRetrievalService(
            db, gemini_client=embedder, qdrant_store=q_store, bm25_manager=bm25, min_relevance_score=0.9  # type: ignore[arg-type]
        )
        assert high_thresh_svc.retrieve("signup password").chunks == []

        small_ctx_svc = RAGRetrievalService(
            db, gemini_client=embedder, qdrant_store=q_store, bm25_manager=bm25, max_context_chars=250, final_top_k=5  # type: ignore[arg-type]
        )
        small_res = small_ctx_svc.retrieve("signup password")
        assert len(small_res.chunks) == 1

        # 6. Qdrant failure -> BM25-only fallback (degraded=True)
        qfail_svc = RAGRetrievalService(
            db,
            gemini_client=embedder,  # type: ignore[arg-type]
            qdrant_store=QdrantStore(client=FakeHybridQdrantClient(fail_query=True), vector_size=4),
            bm25_manager=bm25,
        )
        bm25_only = qfail_svc.retrieve("signup password")
        assert bm25_only.retrieval_method == "bm25_only"
        assert bm25_only.degraded is True
        assert len(bm25_only.chunks) >= 1

        # 7. Gemini embedding failure -> BM25-only fallback
        efail_svc = RAGRetrievalService(
            db,
            gemini_client=FakeDeterministicEmbedder(fail=True),  # type: ignore[arg-type]
            qdrant_store=q_store,
            bm25_manager=bm25,
        )
        bm25_only_2 = efail_svc.retrieve("signup password")
        assert bm25_only_2.retrieval_method == "bm25_only"
        assert bm25_only_2.degraded is True

        # 8. BM25 failure -> Vector-only fallback
        class BrokenBM25(BM25IndexManager):
            def load_or_rebuild(self, db):
                raise RuntimeError("BM25 index corrupted")

        vec_only_svc = RAGRetrievalService(
            db,
            gemini_client=embedder,  # type: ignore[arg-type]
            qdrant_store=q_store,
            bm25_manager=BrokenBM25(),
        )
        vec_only = vec_only_svc.retrieve("signup password")
        assert vec_only.retrieval_method == "vector_only"
        assert vec_only.degraded is True
        assert len(vec_only.chunks) >= 1

        # 9. Both sources unavailable -> controlled unavailable result
        both_fail_svc = RAGRetrievalService(
            db,
            gemini_client=FakeDeterministicEmbedder(fail=True),  # type: ignore[arg-type]
            qdrant_store=q_store,
            bm25_manager=BrokenBM25(),
            )
        unavail = both_fail_svc.retrieve("signup password", project_id=proj.id)
        assert unavail.retrieval_method == "unavailable"
        assert unavail.degraded is True
        assert unavail.chunks == []

        # 10. Tampered DB chunk with unsafe markup is blocked at retrieval time
        tampered = db.query(RAGChunk).filter(RAGChunk.document_id == d_internal["document_id"]).first()
        tampered.content = "<script>alert('xss')</script>"
        db.commit()
        bm25.rebuild_from_db(db)
        sec_res = svc.retrieve("signup password")
        assert all(c.document_id != d_internal["document_id"] for c in sec_res.chunks)
        assert any("failing security validation" in w for w in sec_res.warnings)
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
        for did in set(created_doc_ids):
            d = db.query(RAGDocument).filter(RAGDocument.id == did).first()
            if d is not None:
                db.delete(d)
        db.commit()
        db.close()
