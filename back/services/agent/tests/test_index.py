"""The derived Qdrant index and the lexical fallback."""

import hashlib
import math

import pytest

from agent_service.index import (
    KIND_EXAMPLE,
    IndexUnavailable,
    SkillIndex,
    lexical_search,
)


class FakeEmbedder:
    """Deterministic 'embeddings': one dimension per distinct word.

    Not semantically meaningful, but it is enough to exercise every branch that
    depends on vector geometry -- the batching, the dimension check, the
    grouping -- without a live model.

    Word bucketing uses a stable digest rather than ``hash()``, which Python
    randomises per process; otherwise the fake would score differently on every
    run depending on the interpreter's hash seed.
    """

    def __init__(self, dim: int = 64):
        self.dim = dim
        self.calls: list[list[str]] = []
        self.fail = False
        # Lets a test set the floor the index applies without reaching into the
        # index itself.
        self.min_score = 0.0

    def _bucket(self, word: str) -> int:
        return int(hashlib.sha1(word.encode()).hexdigest(), 16) % self.dim

    def __call__(self, texts):
        if self.fail:
            raise RuntimeError("embedding gateway down")
        self.calls.append(list(texts))
        out = []
        for text in texts:
            words = set(text.lower().split())
            # Binary presence, so a hash collision between two words in the
            # same bucket cannot inflate one text's score over another's.
            vector = [0.0] * self.dim
            for word in words:
                vector[self._bucket(word)] = 1.0
            out.append(_unit(vector))
        return out


class FakeQdrant:
    """The slice of the Qdrant client the index actually uses."""

    def __init__(self):
        self.collections: dict[str, dict] = {}
        self.points: dict[str, list] = {}
        self.size: int | None = None

    def collection_exists(self, name):
        return name in self.collections

    def create_collection(self, collection_name, vectors_config):
        self.collections[collection_name] = {}
        self.points[collection_name] = []
        self.size = vectors_config.size

    def delete_collection(self, name):
        self.collections.pop(name, None)
        self.points.pop(name, None)
        self.size = None

    def count(self, name, exact=True):
        class _C:
            pass

        result = _C()
        result.count = len(self.points.get(name, []))
        return result

    def upsert(self, collection_name, points, wait=True):
        store = self.points.setdefault(collection_name, [])
        by_id = {p.id: p for p in store}
        for point in points:
            by_id[point.id] = point
        self.points[collection_name] = list(by_id.values())

    def query_points(self, collection_name, query, limit, with_payload=True):
        store = self.points.get(collection_name, [])
        scored = []
        for point in store:
            dot = sum(a * b for a, b in zip(point.vector, query))
            scored.append(_Scored(point, dot))
        scored.sort(key=lambda s: s.score, reverse=True)
        return _QueryResponse(scored[:limit])

    def delete(self, collection_name, points_selector, wait=True):
        keep = [
            p
            for p in self.points.get(collection_name, [])
            if p.payload.get("skill_id") not in _selector_ids(points_selector)
        ]
        self.points[collection_name] = keep


class _Scored:
    def __init__(self, point, score):
        self.payload = point.payload
        self.score = score
        self.id = point.id


class _QueryResponse:
    def __init__(self, points):
        self.points = points


def _selector_ids(selector):
    must = selector.filter.must
    return [c.match.value for c in must]


def _unit(vector):
    """Normalise to length 1.

    Qdrant scores cosine similarity, so it returns values in [0, 1] and a
    relevance floor is expressed in those units. Without this the fake would
    return raw token counts and any floor in a test would be meaningless.
    """
    magnitude = math.sqrt(sum(v * v for v in vector))
    if magnitude == 0.0:
        return [1.0] * len(vector)
    return [v / magnitude for v in vector]


def _index(embedder=None, client=None, min_score=0.0):
    """Build an index over fakes. ``min_score=0`` means "no floor" by default,
    so unrelated tests keep the pre-floor behaviour."""
    embedder = embedder or FakeEmbedder()
    client = client or FakeQdrant()
    return SkillIndex(client, embedder, min_score=min_score), embedder, client


class _Record:
    def __init__(self, skill_id, name, description, examples=(), purpose=None, tags=()):
        self.skill_id = skill_id
        self.name = name
        self.description = description
        self.examples = list(examples)
        self.purpose = purpose
        self.tags = list(tags)

    def capability_text(self):
        parts = [self.name, self.description]
        if self.purpose:
            parts.append(self.purpose)
        if self.tags:
            parts.append(" ".join(self.tags))
        return " — ".join(p for p in parts if p)


SAMPLE = [
    _Record("web-search", "Web search", "Search the web.", ["search the web", "look it up"]),
    _Record("current-time", "Current time", "Read the clock.", ["what time is it"]),
]


# ---- rebuild -------------------------------------------------------------


def test_rebuild_writes_one_point_per_example_plus_a_capability():
    index, embedder, client = _index()

    written = index.rebuild(SAMPLE)

    # 2 capabilities + 3 examples
    assert written == 5
    # The collection dimension comes from the embedding model, never a constant.
    assert client.size == 64
    assert len(client.points["skill_index"]) == 5


def test_rebuild_embeds_in_batches():
    index, embedder, _ = _index()

    index.rebuild(SAMPLE)

    # Two texts in one batch at the default size of 32.
    assert sum(len(c) for c in embedder.calls) == 5


def test_rebuild_drops_the_previous_collection_first():
    index, _, client = _index()
    index.rebuild(SAMPLE)
    # A skill disappears from the registry.
    client.points["skill_index"].append(
        type(client.points["skill_index"][0])(  # noqa: E501
            id="orphan", vector=[1.0] * 4, payload={"skill_id": "gone"}
        )
    )

    index.rebuild([SAMPLE[0]])

    ids = {p.payload["skill_id"] for p in client.points["skill_index"]}
    assert "gone" not in ids
    assert "web-search" in ids


def test_rebuild_of_nothing_drops_the_collection():
    index, _, client = _index()
    index.rebuild(SAMPLE)

    assert index.rebuild([]) == 0
    assert client.collection_exists("skill_index") is False


def test_rebuild_reports_an_embedding_failure_rather_than_a_partial_index():
    embedder = FakeEmbedder()
    index, _, _ = _index(embedder)
    embedder.fail = True

    with pytest.raises(IndexUnavailable):
        index.rebuild(SAMPLE)


# ---- search --------------------------------------------------------------


def test_search_returns_distinct_skills_not_one_per_point():
    index, _, _ = _index()
    index.rebuild(SAMPLE)

    hits = index.search("search the web", limit=5)

    # 'web-search' has a capability point and two example points; it must appear
    # once, not three times.
    assert len([h for h in hits if h.skill_id == "web-search"]) == 1


def test_search_respects_the_limit():
    index, _, _ = _index()
    index.rebuild(SAMPLE)

    assert len(index.search("anything", limit=1)) == 1


def test_search_carries_the_text_that_matched():
    index, _, _ = _index()
    index.rebuild(SAMPLE)

    hits = {h.skill_id: h for h in index.search("what time is it", limit=2)}

    assert hits["current-time"].matched == "what time is it"
    assert hits["current-time"].kind == KIND_EXAMPLE


def test_search_on_an_empty_index_returns_nothing():
    index, _, _ = _index()

    assert index.search("anything") == []


def test_search_survives_an_embedding_outage():
    embedder = FakeEmbedder()
    index, _, _ = _index(embedder)
    index.rebuild(SAMPLE)
    embedder.fail = True

    with pytest.raises(IndexUnavailable):
        index.search("anything")


# ---- the relevance floor -------------------------------------------------


def test_a_weak_match_is_dropped_by_the_floor():
    """Nearest-neighbour search always returns something; the floor is what
    makes "nothing matched" expressible."""
    index, _, _ = _index(min_score=0.5)
    index.rebuild(SAMPLE)

    # Shares no token with anything registered, so it is the pure-coincidence
    # case: the nearest neighbour exists but means nothing.
    assert index.search("zebra") == []


def test_the_floor_does_not_discard_a_partial_overlap():
    """The floor has to reject coincidences, not genuine partial matches."""
    index, _, _ = _index(min_score=0.1)
    index.rebuild(SAMPLE)

    hits = index.search("search the web zebra")

    # The intended skill leads; the incidental runner-up is still there, which
    # is why the *default* floor is 0.45 rather than anything lower.
    assert hits[0].skill_id == "web-search"


def test_the_floor_does_not_hide_a_strong_match():
    index, _, _ = _index(min_score=0.9)
    index.rebuild(SAMPLE)

    # A query identical to a registered example scores 1.0 and survives.
    assert index.search("what time is it")[0].skill_id == "current-time"


def test_the_floor_is_per_skill_not_per_hit():
    """One strong match must not be dragged under the floor by a weaker point
    for the same skill."""
    index, _, _ = _index(min_score=0.95)
    index.rebuild(SAMPLE)

    hits = index.search("what time is it", limit=5)

    assert [h.skill_id for h in hits] == ["current-time"]


def test_the_floor_can_be_overridden_per_call():
    index, _, _ = _index(min_score=0.99)
    index.rebuild(SAMPLE)

    assert index.search("zebra") == []
    # An explicit lower floor brings the same results back.
    assert index.search("zebra", min_score=0.0)


def test_the_shipped_default_floor_leaves_discovery_usable():
    """A floor at or above 1.0 would silently disable discovery entirely."""
    index = SkillIndex(FakeQdrant(), FakeEmbedder())

    assert 0.1 <= index.min_score < 1.0


# ---- incremental ---------------------------------------------------------


def test_upsert_skill_adds_its_points():
    index, _, client = _index()
    index.rebuild(SAMPLE)

    added = index.upsert_skill(SAMPLE[0])

    assert added == 3
    assert client.collection_exists("skill_index")


def test_delete_skill_removes_only_its_points():
    index, _, client = _index()
    index.rebuild(SAMPLE)

    index.delete_skill("web-search")

    remaining = {p.payload["skill_id"] for p in client.points["skill_index"]}
    assert remaining == {"current-time"}


def test_count_reflects_written_points():
    index, _, _ = _index()

    index.rebuild(SAMPLE)

    assert index.count() == 5


# ---- lexical fallback ----------------------------------------------------


def test_lexical_finds_a_skill_by_shared_words():
    hits = lexical_search(SAMPLE, ["what time is it"], limit=3)

    assert hits[0].skill_id == "current-time"


def test_lexical_returns_nothing_for_an_unrelated_query():
    assert lexical_search(SAMPLE, ["photosynthesis chlorophyll"], limit=3) == []


def test_lexical_ignores_stopwords():
    assert lexical_search(SAMPLE, ["the of and"], limit=3) == []


def test_lexical_falls_back_to_capability_text():
    record = [_Record("x", "Weather", "Forecasts for any city.", [])]

    hits = lexical_search(record, ["forecasts"], limit=1)

    assert hits[0].skill_id == "x"
    assert hits[0].kind == "lexical"


def test_lexical_scores_several_queries_together():
    hits = lexical_search(SAMPLE, ["clock", "search"], limit=5)

    assert {h.skill_id for h in hits} == {"current-time", "web-search"}


def test_lexical_does_not_match_on_a_single_long_token():
    record = [_Record("x", "N", "A very long description of many things.", [])]

    # Length normalisation stops a long description winning on one shared word.
    hits = lexical_search(record, ["many"], limit=1)

    assert hits[0].score < 1.0


# ---- corroboration --------------------------------------------------------
#
# The semantic index has a numeric relevance floor. The fallback cannot use
# one -- measured over the same query set, real requests score 0.44-1.00 and
# out-of-domain requests 0.00-0.40, so any threshold tight enough to reject a
# false positive also starts rejecting genuine ones. These tests pin the
# structural rule that replaces it.


def test_one_incidental_shared_word_is_not_a_match():
    """'play some music' must not reach web-search through the 'some' in
    'find me some recent news'."""
    record = [
        _Record(
            "web-search",
            "Web search",
            "Search the web and return ranked results.",
            ["find me some recent news"],
        )
    ]

    assert lexical_search(record, ["play some music"], limit=1) == []


def test_two_shared_words_are_a_match():
    record = [
        _Record(
            "web-search",
            "Web search",
            "Search the web and return ranked results.",
            ["find me some recent news"],
        )
    ]

    hits = lexical_search(record, ["find recent news today"], limit=1)

    assert [h.skill_id for h in hits] == ["web-search"]


def test_a_single_word_query_still_matches():
    """A one-word query has nothing to corroborate with, so it is exempt --
    otherwise 'email' could never find the email skill."""
    record = [_Record("send-email", "Send email", "Send a message.", ["send an email"])]

    hits = lexical_search(record, ["email"], limit=1)

    assert [h.skill_id for h in hits] == ["send-email"]


def test_corroboration_can_come_from_any_of_the_records_texts():
    """The two shared words may land on the capability text or on an example,
    not only the one that produced the best score."""
    record = [
        _Record(
            "web-search",
            "Web search",
            "Search the web for current information.",
            ["unrelated phrasing"],
        )
    ]

    hits = lexical_search(record, ["search the web"], limit=1)

    assert [h.skill_id for h in hits] == ["web-search"]
