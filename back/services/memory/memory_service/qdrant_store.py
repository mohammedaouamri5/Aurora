"""Qdrant-backed vector store for long-term memories.

Only the memory service touches the ``memories`` collection (goal §14); the
conversation service and gateway go through this gRPC surface. The vector
size is learned from the first embedding so the collection is created lazily
and stays compatible with whatever embedding model the LLM gateway uses.
"""

from __future__ import annotations

from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm


class QdrantMemoryStore:
    def __init__(self, client: QdrantClient, collection: str = "memories"):
        self.client = client
        self.collection = collection
        self._size: int | None = None

    def _ensure(self, size: int) -> None:
        if self._size == size:
            return
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=qm.VectorParams(size=size, distance=qm.Distance.COSINE),
            )
        self._size = size

    def upsert(self, point_id: str, vector: list[float], payload: dict[str, Any]) -> None:
        self._ensure(len(vector))
        self.client.upsert(
            collection_name=self.collection,
            points=[qm.PointStruct(id=point_id, vector=vector, payload=payload)],
        )

    def search(self, vector: list[float], owner_id: str, limit: int) -> list[qm.ScoredPoint]:
        self._ensure(len(vector))
        owner_filter = qm.Filter(
            must=[
                qm.FieldCondition(
                    key="owner_id", match=qm.MatchValue(value=owner_id)
                )
            ]
        )
        resp = self.client.query_points(
            collection_name=self.collection,
            query=vector,
            query_filter=owner_filter,
            limit=limit,
            with_payload=True,
        )
        return list(resp.points)
