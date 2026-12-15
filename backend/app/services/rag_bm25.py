import json
import logging
import re
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi
from sqlalchemy.orm import Session

from app.config import settings
from app.models.rag import RAGChunk, RAGDocument

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize_for_bm25(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


class BM25IndexManager:
    """Builds, persists (JSON), and recovers a BM25 lexical index from active MySQL RAGChunks."""

    def __init__(self, index_path: Path | None = None) -> None:
        self.index_path = index_path or (Path(settings.STORAGE_DIR).resolve() / "rag" / "bm25_index.json")
        self.chunk_ids: list[int] = []
        self.tokenized_corpus: list[list[str]] = []
        self._bm25: BM25Okapi | None = None

    def rebuild_from_db(self, db: Session) -> int:
        """Rebuild the BM25 index from active RAGChunk rows in MySQL and persist JSON snapshot."""
        rows = (
            db.query(RAGChunk)
            .join(RAGDocument, RAGChunk.document_id == RAGDocument.id)
            .filter(RAGDocument.is_active.is_(True))
            .order_by(RAGChunk.id.asc())
            .all()
        )
        self.chunk_ids = [r.id for r in rows]
        self.tokenized_corpus = [
            tokenize_for_bm25(
                f"{(r.metadata_json or {}).get('title', '')} "
                f"{' '.join((r.metadata_json or {}).get('tags', []))} "
                f"{r.content}"
            )
            for r in rows
        ]
        self._bm25 = BM25Okapi(self.tokenized_corpus) if self.tokenized_corpus else None
        self._save_snapshot()
        return len(self.chunk_ids)

    def _save_snapshot(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.index_path.with_suffix(".json.tmp")
        payload = {
            "chunk_ids": self.chunk_ids,
            "tokenized_corpus": self.tokenized_corpus,
        }
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        tmp_path.replace(self.index_path)

    def load_or_rebuild(self, db: Session) -> int:
        """Load JSON snapshot if valid; otherwise rebuild safely from MySQL."""
        if self.index_path.exists():
            try:
                data = json.loads(self.index_path.read_text(encoding="utf-8"))
                cids = data.get("chunk_ids")
                corp = data.get("tokenized_corpus")
                if isinstance(cids, list) and isinstance(corp, list) and len(cids) == len(corp):
                    self.chunk_ids = [int(x) for x in cids]
                    self.tokenized_corpus = [[str(t) for t in doc] for doc in corp]
                    self._bm25 = BM25Okapi(self.tokenized_corpus) if self.tokenized_corpus else None
                    return len(self.chunk_ids)
            except Exception as exc:
                logger.warning("BM25 snapshot corrupted; rebuilding from MySQL: %s", exc)
        return self.rebuild_from_db(db)

    def search_scores(self, query: str, *, top_k: int = 10) -> list[tuple[int, float]]:
        """Return (chunk_id, bm25_score) pairs sorted descending for chunks matching query tokens."""
        if self._bm25 is None or not self.chunk_ids:
            return []
        q_tokens = tokenize_for_bm25(query)
        if not q_tokens:
            return []
        q_set = set(q_tokens)
        scores = self._bm25.get_scores(q_tokens)
        matches: list[tuple[int, float]] = []
        for i, cid in enumerate(self.chunk_ids):
            if q_set.isdisjoint(self.tokenized_corpus[i]):
                continue
            sc = float(scores[i])
            matches.append((cid, sc if sc > 0.0 else 1e-6))
        matches.sort(key=lambda item: item[1], reverse=True)
        return matches[:top_k]
