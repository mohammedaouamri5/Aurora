"""Qdrant: the derived semantic index over the skill registry.

Only two kinds of point exist here, and neither carries executable anything:

* one ``capability`` point per skill, built from its own metadata, so a vague
  query still has something to land on;
* one ``example`` point per registered phrasing -- "look something up",
  "find current information" -- so retrieval matches the user's *intent*
  rather than the tool's description.

Every point points back at a ``skill_id``. Qdrant decides *which* skill fits;
the registry decides whether that skill exists and how to run it. The whole
collection is disposable: :meth:`SkillIndex.rebuild` regenerates it from the
Postgres rows, and nothing is ever written here by hand.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

log = logging.getLogger("aurora-agent.index")

NAMESPACE = uuid.UUID("6f6a2b1e-0c1a-5f2b-9a7d-3c4e5f6a7b8c")
KIND_CAPABILITY = "capability"
KIND_EXAMPLE = "example"
EMBED_BATCH = 32
# Scroll page size for browse(). Small enough that a big collection still
# pages in bounded work, large enough that the round-trip count stays sane.
SCROLL_PAGE = 256


class IndexUnavailable(RuntimeError):
    """Qdrant or the embedding gateway could not be reached."""


@dataclass(frozen=True)
class SearchHit:
    skill_id: str
    score: float
    matched: str
    kind: str


def _point_id(skill_id: str, kind: str, text: str) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{skill_id}|{kind}|{text}"))


class SkillIndex:
    """Semantic search over skill phrasings."""

    def __init__(
        self,
        client: QdrantClient,
        embed: Callable[[Sequence[str]], list[list[float]]],
        collection: str = "skill_index",
        min_score: float = 0.45,
    ):
        self.client = client
        self._embed = embed
        self.collection = collection
        # A relevance floor, because nearest-neighbour search has no notion of
        # "no match". Measured against all-minilm: genuine requests score
        # 0.65-1.00, out-of-domain requests 0.06-0.31, so 0.45 sits with
        # margin on both sides. It is configurable because the useful value
        # depends on the embedding model, not on this code.
        self.min_score = min_score
        self._size: int | None = None

    # ---- collection lifecycle --------------------------------------------

    def _ensure(self, size: int) -> None:
        """Create the collection lazily from the first embedding's dimension.

        Mirrors the memory service: the vector size is whatever the LLM gateway
        currently reports, so the collection stays compatible across model
        swaps.
        """
        if self._size == size and self.client.collection_exists(self.collection):
            return
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=qm.VectorParams(size=size, distance=qm.Distance.COSINE),
            )
        self._size = size

    def drop(self) -> None:
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self._size = None

    def count(self) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        return int(self.client.count(self.collection, exact=True).count)

    # ---- writes -----------------------------------------------------------

    def _upsert(
        self, records: Iterable[tuple[str, str, str, dict]], vectors: list[list[float]]
    ) -> int:
        points = [
            qm.PointStruct(
                id=_point_id(skill_id, kind, text),
                vector=vector,
                payload={
                    "skill_id": skill_id,
                    "kind": kind,
                    "text": text,
                    **extra,
                },
            )
            for (skill_id, kind, text, extra), vector in zip(records, vectors)
        ]
        if not points:
            return 0
        self._ensure(len(points[0].vector))
        self.client.upsert(collection_name=self.collection, points=points, wait=True)
        return len(points)

    def rebuild(self, skills) -> int:
        """Regenerate the entire index from the registry.

        Dropping first is deliberate: a skill that was deleted or deprecated
        leaves no orphaned point behind to be retrieved later.
        """
        records: list[tuple[str, str, str, dict]] = []
        for record in skills:
            payload = {
                "skill_name": record.name,
                "description": record.description,
                "tags": list(record.tags),
            }
            records.append(
                (
                    record.skill_id,
                    KIND_CAPABILITY,
                    record.capability_text(),
                    payload,
                )
            )
            for example in record.examples:
                records.append((record.skill_id, KIND_EXAMPLE, example, payload))

        if not records:
            self.drop()
            return 0

        texts = [text for _, _, text, _ in records]
        try:
            vectors: list[list[float]] = []
            for start in range(0, len(texts), EMBED_BATCH):
                vectors.extend(self._embed(texts[start : start + EMBED_BATCH]))
        except Exception as exc:
            raise IndexUnavailable(f"embedding failed during rebuild: {exc}") from exc
        if len(vectors) != len(records):
            raise IndexUnavailable(
                f"expected {len(records)} vectors, got {len(vectors)}"
            )

        self.drop()
        written = self._upsert(records, vectors)
        log.info("rebuilt %s with %d point(s)", self.collection, written)
        return written

    def upsert_skill(self, record) -> int:
        """Incrementally refresh one skill, after a registry write."""
        payload = {
            "skill_name": record.name,
            "description": record.description,
            "tags": list(record.tags),
        }
        records: list[tuple[str, str, str, dict]] = [
            (record.skill_id, KIND_CAPABILITY, record.capability_text(), payload)
        ]
        records += [
            (record.skill_id, KIND_EXAMPLE, example, payload)
            for example in record.examples
        ]
        if not self._ensure_for(records):
            return 0
        texts = [text for _, _, text, _ in records]
        vectors = self._embed(texts)
        return self._upsert(records, vectors)

    def browse(self) -> list[dict]:
        """Every indexed point, grouped by skill.

        This reads the collection rather than the registry, so it shows what
        retrieval can actually reach. The difference matters: a skill in Postgres
        whose points failed to embed is invisible to the model, and a stale point
        left behind by an interrupted rebuild looks like a live skill. Browsing
        the index is the only way to see either.

        Vectors are not fetched -- only the payloads, which is what makes a
        whole collection cheap to page through.
        """
        if not self.client.collection_exists(self.collection):
            return []

        grouped: dict[str, dict] = {}
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=self.collection,
                limit=SCROLL_PAGE,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for point in points:
                payload: dict[str, Any] = point.payload or {}
                skill_id = payload.get("skill_id")
                if not skill_id:
                    continue
                entry = grouped.setdefault(
                    skill_id,
                    {
                        "skill_id": skill_id,
                        "name": payload.get("skill_name") or skill_id,
                        "description": payload.get("description") or "",
                        "tags": list(payload.get("tags") or []),
                        "capability_text": "",
                        "examples": [],
                    },
                )
                text = payload.get("text") or ""
                if payload.get("kind") == KIND_CAPABILITY:
                    entry["capability_text"] = text
                elif text not in entry["examples"]:
                    entry["examples"].append(text)
            if offset is None:
                break

        for entry in grouped.values():
            entry["point_count"] = 1 + len(entry["examples"])
        return sorted(grouped.values(), key=lambda e: e["skill_id"])

    def delete_skill(self, skill_id: str) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            collection_name=self.collection,
            points_selector=qm.FilterSelector(
                filter=qm.Filter(
                    must=[
                        qm.FieldCondition(
                            key="skill_id", match=qm.MatchValue(value=skill_id)
                        )
                    ]
                )
            ),
            wait=True,
        )

    def _ensure_for(self, records: list[tuple[str, str, str, dict]]) -> bool:
        """Ensure the collection exists, deriving the size from a probe embed."""
        if self._size is not None and self.client.collection_exists(self.collection):
            return True
        try:
            probe = self._embed(["dimension probe"])
        except Exception as exc:
            raise IndexUnavailable(f"embedding probe failed: {exc}") from exc
        if not probe:
            return False
        self._ensure(len(probe[0]))
        return True

    # ---- reads ------------------------------------------------------------

    def search(self, query: str, limit: int = 5, min_score: float | None = None) -> list[SearchHit]:
        """Return up to ``limit`` *distinct* skills above ``min_score``, best first.

        Several points can belong to one skill (capability + every example), so
        over-fetch and collapse to the best score per skill -- returning a
        skill three times would waste the caller's budget on one capability.

        ``min_score`` is not optional politeness: vector search has no notion of
        "nothing matched" and will always hand back the nearest neighbour, so
        without a floor a nonsense query returns a plausible-looking wrong skill
        and the model proceeds confidently on it. The floor is what lets
        ``fetch_tools`` answer "no registered skill matched" honestly.
        """
        if self._size is None and not self.client.collection_exists(self.collection):
            return []
        try:
            vector = self._embed([query])[0]
        except Exception as exc:
            raise IndexUnavailable(f"embedding failed for query: {exc}") from exc

        self._ensure(len(vector))
        resp = self.client.query_points(
            collection_name=self.collection,
            query=vector,
            limit=max(limit * 4, limit),
            with_payload=True,
        )

        best: dict[str, SearchHit] = {}
        for point in resp.points:
            payload: dict[str, Any] = point.payload or {}
            skill_id = payload.get("skill_id")
            if not skill_id:
                continue
            score = float(point.score)
            current = best.get(skill_id)
            if current is None or score > current.score:
                best[skill_id] = SearchHit(
                    skill_id=skill_id,
                    score=score,
                    matched=payload.get("text", ""),
                    kind=payload.get("kind", KIND_EXAMPLE),
                )
        # Filter on each skill's *best* score, so one strong match is not held
        # back by a weaker one for the same skill.
        floor = self.min_score if min_score is None else min_score
        ranked = sorted(best.values(), key=lambda h: h.score, reverse=True)
        return [hit for hit in ranked if hit.score >= floor][:limit]
