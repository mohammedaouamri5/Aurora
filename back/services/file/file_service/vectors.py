"""Qdrant-backed vector store for file chunks.

Only the file service touches the ``files`` collection (goal §14); chunks are
scoped by ``owner_id`` so retrieval can never cross user boundaries. Point IDs
are deterministic (uuid5 of file_id + chunk index) so re-ingesting the same
file overwrites rather than duplicates.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

NAMESPACE = uuid.UUID("6f6f2f2a-0000-4000-8000-000000000001")


def point_id(file_id: str, chunk_index: int) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{file_id}:{chunk_index}"))


class QdrantFileStore:
    def __init__(self, client: QdrantClient, collection: str = "files"):
        self.client = client
        self.collection = collection
        self._size: Optional[int] = None

    def _ensure(self, size: int) -> None:
        if self._size == size:
            return
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=qm.VectorParams(size=size, distance=qm.Distance.COSINE),
            )
        self._size = size

    def upsert_many(
        self, file_id: str, owner_id: str, chunks: list[str], vectors: list[list[float]]
    ) -> None:
        if not chunks:
            return
        self._ensure(len(vectors[0]))
        points = []
        for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
            points.append(
                qm.PointStruct(
                    id=point_id(file_id, index),
                    vector=vector,
                    payload={
                        "file_id": file_id,
                        "owner_id": owner_id,
                        "chunk_index": index,
                        "text": chunk,
                    },
                )
            )
        self.client.upsert(collection_name=self.collection, points=points)

    def search(
        self,
        vector: list[float],
        owner_id: str,
        file_ids: Optional[list[str]],
        limit: int,
    ) -> list[qm.ScoredPoint]:
        self._ensure(len(vector))
        must: list[Any] = [
            qm.FieldCondition(key="owner_id", match=qm.MatchValue(value=owner_id))
        ]
        if file_ids:
            must.append(
                qm.FieldCondition(key="file_id", match=qm.MatchAny(any=list(file_ids)))
            )
        resp = self.client.query_points(
            collection_name=self.collection,
            query=vector,
            query_filter=qm.Filter(must=must),
            limit=limit,
            with_payload=True,
        )
        return list(resp.points)
