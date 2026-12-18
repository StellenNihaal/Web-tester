import logging
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchAny,
    MatchValue,
    PayloadSchemaType,
    PointIdsList,
    PointStruct,
    VectorParams,
)

from app.config import settings

logger = logging.getLogger(__name__)


class QdrantStore:
    """Qdrant vector store integration with connection validation, dimension checks, and health checks."""

    def __init__(
        self,
        *,
        client: QdrantClient | None = None,
        url: str | None = None,
        api_key: str | None = None,
        collection_name: str | None = None,
        vector_size: int | None = None,
    ) -> None:
        self.url = (url or settings.QDRANT_URL).strip().rstrip("/")
        self.api_key = (api_key if api_key is not None else settings.QDRANT_API_KEY).strip() or None
        self.collection_name = (collection_name or settings.QDRANT_COLLECTION_NAME).strip()
        self.vector_size = int(vector_size or settings.RAG_EMBEDDING_DIMENSIONS)
        self._client = client

    @property
    def client(self) -> QdrantClient:
        if self._client is None:
            self._client = QdrantClient(url=self.url, api_key=self.api_key, timeout=10.0)
        return self._client

    def health_check(self) -> bool:
        """Verify Qdrant connectivity without raising."""
        try:
            self.client.get_collections()
            return True
        except Exception as exc:
            logger.warning("Qdrant health check failed (%s): %s", self.url, exc)
            return False

    def ensure_collection(self, vector_size: int | None = None) -> None:
        """Create the knowledge collection if missing and validate vector dimensions if present."""
        expected_dim = int(vector_size or self.vector_size)
        collections = self.client.get_collections()
        existing_names = {c.name for c in getattr(collections, "collections", [])}

        if self.collection_name not in existing_names:
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=expected_dim, distance=Distance.COSINE),
            )
            for field_name, schema_type in (
                ("category", PayloadSchemaType.KEYWORD),
                ("applicable_scope", PayloadSchemaType.KEYWORD),
                ("tags", PayloadSchemaType.KEYWORD),
                ("trust_level", PayloadSchemaType.KEYWORD),
                ("doc_id", PayloadSchemaType.INTEGER),
            ):
                try:
                    self.client.create_payload_index(
                        collection_name=self.collection_name,
                        field_name=field_name,
                        field_schema=schema_type,
                    )
                except Exception:
                    pass
            return

        info = self.client.get_collection(collection_name=self.collection_name)
        vectors_cfg = getattr(getattr(info, "config", None), "params", None)
        vectors_obj = getattr(vectors_cfg, "vectors", None)
        actual_dim = getattr(vectors_obj, "size", None)
        if actual_dim is not None and int(actual_dim) != expected_dim:
            raise ValueError(
                f"Qdrant collection '{self.collection_name}' dimension mismatch: "
                f"expected {expected_dim}, found {actual_dim}."
            )

    def upsert_points(self, points: list[dict[str, Any]]) -> None:
        """Upsert vector points into the Qdrant collection."""
        if not points:
            return
        self.ensure_collection()
        structs = [
            PointStruct(
                id=p["id"],
                vector=p["vector"],
                payload=p["payload"],
            )
            for p in points
        ]
        self.client.upsert(collection_name=self.collection_name, points=structs, wait=True)

    def set_tags(self, point_ids: list[str], tags: list[str]) -> None:
        self.client.set_payload(collection_name=self.collection_name, payload={"tags": tags}, points=point_ids)

    def delete_points_by_ids(self, point_ids: list[str]) -> None:
        if not point_ids:
            return
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=PointIdsList(points=list(point_ids)),
            wait=True,
        )

    def delete_points_by_doc_id(self, doc_id: int) -> None:
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))]
                )
            ),
            wait=True,
        )

    def search_vectors(
        self,
        query_vector: list[float],
        *,
        top_k: int = 12,
        category: str | None = None,
        scope: str | None = None,
        tags: list[str] | None = None,
        trust_level: str | None = None,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Query Qdrant for nearest vector matches with optional metadata filters."""
        must_conditions: list[FieldCondition] = []
        if category:
            must_conditions.append(FieldCondition(key="category", match=MatchValue(value=category)))
        if scope and scope != "both":
            must_conditions.append(
                FieldCondition(key="applicable_scope", match=MatchAny(any=[scope, "both"]))
            )
        if trust_level:
            must_conditions.append(
                FieldCondition(key="trust_level", match=MatchValue(value=trust_level))
            )
        if tags:
            must_conditions.append(FieldCondition(key="tags", match=MatchAny(any=list(tags))))

        q_filter = Filter(must=must_conditions) if must_conditions else None
        response = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=q_filter,
            limit=max(1, int(top_k)),
            with_payload=True,
            timeout=int(timeout) if timeout is not None else None,
        )
        points = getattr(response, "points", response) or []
        return [
            {
                "qdrant_point_id": str(pt.id),
                "score": float(getattr(pt, "score", 0.0) or 0.0),
                "payload": dict(getattr(pt, "payload", None) or {}),
            }
            for pt in points
        ]
