"""The Qdrant index lifecycle with real embeddings.

The unit suite in ``test_index.py`` uses a fake embedder, which cannot show
whether the *point layout* actually retrieves well: one capability point plus
one point per registered phrasing, indexed separately so a user's wording
matches a phrasing rather than being compared against a tool description.

The real LLM gateway is not required here. The embedder is injected, so this
drives the production index code against a local embedding model over Ollama's
HTTP endpoint, which is enough to verify what matters about the layout. Anything
unavailable skips.
"""

from __future__ import annotations

import json
import os
import urllib.request

import pytest

from agent_service.index import KIND_CAPABILITY, KIND_EXAMPLE, SkillIndex

pytestmark = pytest.mark.integration

COLLECTION = os.environ.get("LIVE_TEST_INDEX_COLLECTION", "skill_index_live_semantic")
MODEL = os.environ.get("EMBED_MODEL", "all-minilm")

SPECS = [
    {
        "skill_id": "web-search",
        "name": "Web search",
        "description": "Search the web and return ranked results with titles and URLs.",
        "purpose": "Look up current information that is not in the conversation.",
        "tags": ["research", "internet"],
        "examples": [
            "search the web for something",
            "look up current information about a topic",
            "find me some recent news",
        ],
    },
    {
        "skill_id": "current-time",
        "name": "Current time",
        "description": "Return the current UTC date and time in ISO 8601 format.",
        "purpose": "Read the current date and time from the system clock.",
        "tags": ["system"],
        "examples": ["what time is it", "what is today's date"],
    },
    {
        "skill_id": "send-email",
        "name": "Send email",
        "description": "Send an email message to one or more recipients.",
        "purpose": "Deliver a written message to someone's inbox.",
        "tags": ["messaging"],
        "examples": ["send an email to someone", "email my colleague a message"],
    },
    {
        "skill_id": "word-count",
        "name": "Word count",
        "description": "Count the words in a piece of text.",
        "purpose": "Measure text length.",
        "tags": ["text"],
        "examples": ["how many words is this", "count the words in a sentence"],
    },
]

EXPECTED_POINTS = len(SPECS) + sum(len(s["examples"]) for s in SPECS)


class _Record:
    def __init__(self, spec):
        self.skill_id = spec["skill_id"]
        self.name = spec["name"]
        self.description = spec["description"]
        self.purpose = spec["purpose"]
        self.tags = spec["tags"]
        self.examples = spec["examples"]

    def capability_text(self):
        parts = [self.name, self.description, self.purpose, " ".join(self.tags)]
        return " — ".join(p for p in parts if p)


def _embed(texts):
    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    request = urllib.request.Request(
        f"{base}/api/embed",
        data=json.dumps({"model": MODEL, "input": list(texts)}).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(request, timeout=60).read())["embeddings"]


@pytest.fixture
def index():
    """A real index over real embeddings, rebuilt from scratch, dropped after."""
    try:
        from qdrant_client import QdrantClient

        skill_index = SkillIndex(
            QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
            _embed,
            collection=COLLECTION,
        )
        skill_index.drop()
        skill_index.rebuild([_Record(spec) for spec in SPECS])
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"qdrant/embedding infrastructure unavailable: {exc}")
    try:
        yield skill_index
    finally:
        try:
            skill_index.drop()
        except Exception:  # noqa: BLE001, S110
            pass


# ---- point layout ----------------------------------------------------------


def test_rebuild_writes_one_capability_point_plus_every_example(index):
    assert index.count() == EXPECTED_POINTS


# ---- retrieval -------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected",
    [
        ("search the web for something", "web-search"),
        ("what time is it right now", "current-time"),
        ("send an email to my boss", "send-email"),
        ("how many words are in this", "word-count"),
    ],
)
def test_a_requested_capability_comes_back_first(index, query, expected):
    hits = index.search(query, limit=4)

    assert hits, f"nothing retrieved for {query!r}"
    assert hits[0].skill_id == expected


def test_a_paraphrase_reaches_the_right_skill(index):
    """A phrasing the user never registered still lands correctly, because every
    skill also carries a capability point built from its own metadata."""
    hits = index.search("I need to know the date today", limit=1)

    assert hits[0].skill_id == "current-time"


def test_results_collapse_to_distinct_skills(index):
    """One skill owns many points. Returning it three times would spend the
    caller's budget on a single capability."""
    hits = index.search("look something up for me online", limit=3)

    assert len({h.skill_id for h in hits}) == len(hits)


# ---- which point matched ---------------------------------------------------


def test_a_registered_phrasing_matches_the_example_point(index):
    hits = {h.skill_id: h for h in index.search("what time is it", limit=2)}

    assert hits["current-time"].kind == KIND_EXAMPLE
    assert hits["current-time"].matched == "what time is it"


def test_a_vague_query_falls_back_to_the_capability_point(index):
    assert any(hit.kind == KIND_CAPABILITY for hit in index.search("read the system clock", limit=4))


# ---- lifecycle -------------------------------------------------------------


def test_rebuilding_is_idempotent_rather_than_doubling(index):
    written = index.rebuild([_Record(spec) for spec in SPECS])

    assert written == EXPECTED_POINTS
    assert index.count() == EXPECTED_POINTS


def test_deleting_a_skill_removes_only_its_own_points(index):
    examples = len(SPECS[0]["examples"])

    index.delete_skill("web-search")

    # The capability point plus each of its examples, and nothing else.
    assert index.count() == EXPECTED_POINTS - (1 + examples)


def test_a_deleted_skill_stops_being_retrievable(index):
    index.delete_skill("web-search")

    assert "web-search" not in {h.skill_id for h in index.search("search the web", limit=4)}


def test_dropping_the_collection_leaves_nothing_behind(index):
    index.drop()

    assert not index.client.collection_exists(COLLECTION)


# ---- browsing --------------------------------------------------------------
#
# browse() reads the collection rather than the registry, so it can show things
# the registry cannot: a skill whose points failed to embed, or a stale point
# left by an interrupted rebuild. That is the whole reason to browse here rather
# than calling GET /skills.


def test_browse_groups_every_point_under_its_skill(index):
    entries = {e["skill_id"]: e for e in index.browse()}

    assert set(entries) == {s["skill_id"] for s in SPECS}


def test_browse_separates_the_capability_point_from_the_phrasings(index):
    entries = {e["skill_id"]: e for e in index.browse()}

    web = entries["web-search"]
    assert web["examples"] == SPECS[0]["examples"]
    # The capability point is built from the skill's own metadata, so it is not
    # one of the phrasings and must not be listed as one.
    assert web["capability_text"]
    assert web["capability_text"] not in web["examples"]


def test_browse_reports_the_point_count_per_skill(index):
    entries = {e["skill_id"]: e for e in index.browse()}

    for spec in SPECS:
        # One capability point plus one per registered phrasing.
        assert entries[spec["skill_id"]]["point_count"] == 1 + len(spec["examples"])


def test_browse_point_counts_add_up_to_the_collection_size(index):
    entries = index.browse()

    assert sum(e["point_count"] for e in entries) == index.count()


def test_browse_carries_the_metadata_the_page_renders(index):
    entry = next(e for e in index.browse() if e["skill_id"] == "web-search")

    assert entry["name"] == "Web search"
    assert entry["description"]
    assert entry["tags"] == ["research", "internet"]


def test_browse_of_an_absent_collection_is_empty_not_an_error(index):
    index.drop()

    assert index.browse() == []


def test_browse_drops_out_when_a_skill_is_deleted(index):
    """The point of a rebuild is that a removed skill leaves nothing behind to
    be retrieved later, and browse is how you would notice if it had."""
    index.delete_skill("web-search")

    assert "web-search" not in {e["skill_id"] for e in index.browse()}


def test_browse_never_returns_a_vector(index):
    """Scrolling with vectors would pull every embedding into the response."""
    for entry in index.browse():
        assert "vector" not in entry
