"""The relevance floor is tuned against measured score distributions, not
guessed -- so the measurement itself is a test.

Vector search always returns its nearest neighbour, so a nonsense query is
answered with a plausible-looking wrong skill unless something rejects it. The
floor in ``SkillIndex`` is that something, and its value depends entirely on the
embedding model in use. These tests run against real embeddings and assert the
separation the default value assumes: genuine requests well above the floor,
out-of-domain and non-requests well below it.

When the embedding gateway is unavailable the tests skip, so the hermetic suite
is unaffected. Re-tune ``SKILL_MIN_SCORE`` if these bands ever start touching.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

from agent_service.index import SkillIndex
from agent_service.index.lexical import lexical_search

pytestmark = pytest.mark.integration

COLLECTION = "skill_index_floor_test"
MODEL = os.environ.get("EMBED_MODEL", "all-minilm")
FLOOR = 0.45


class _Record:
    """The minimum a record needs for both index paths."""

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


REGISTRY = [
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

# Requests the registry genuinely covers, with the skill each should reach.
IN_DOMAIN = [
    ("search the web for something", "web-search"),
    ("look up current information about a topic", "web-search"),
    ("find me some recent news", "web-search"),
    ("what time is it", "current-time"),
    ("what is today's date", "current-time"),
    ("I need to know the date today", "current-time"),
    ("what's the time right now in utc", "current-time"),
    ("send an email to my boss", "send-email"),
    ("email my colleague a message", "send-email"),
    ("message someone by email", "send-email"),
    ("how many words are in this", "word-count"),
    ("count the words in a sentence", "word-count"),
    ("work out the length of this text", "word-count"),
]

# Real requests for capabilities that are not installed. These must not be
# answered with a plausible-looking wrong skill.
OUT_OF_DOMAIN = [
    "book me a flight to tokyo",
    "convert this video to a gif",
    "generate an image of a mountain",
    "run a sql query against my database",
    "play some music",
    "translate this into french",
    "control the lights in my house",
    "deploy my application to production",
    "read the balance of my bank account",
    "what is the weather forecast",
]

# Not requests at all.
NONSENSE = [
    "asdfghjkl qwerty zxcvbn",
    "hello",
    "thanks!",
    "ok",
    "the the the",
]


def _embed(texts):
    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    request = urllib.request.Request(
        f"{base}/api/embed",
        data=json.dumps({"model": MODEL, "input": list(texts)}).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(request, timeout=60).read())["embeddings"]


@pytest.fixture(scope="module")
def index():
    try:
        from qdrant_client import QdrantClient

        skill_index = SkillIndex(
            QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
            _embed,
            collection=COLLECTION,
            min_score=FLOOR,
        )
        skill_index.rebuild([_Record(spec) for spec in REGISTRY])
    except Exception as exc:  # noqa: BLE001
        # The embedder talks to Ollama over HTTP and the index to Qdrant; either
        # being down should skip, not fail.
        pytest.skip(f"embedding/index infrastructure unavailable: {exc}")
    try:
        yield skill_index
    finally:
        try:
            skill_index.drop()
        except Exception:
            pass


def _top(index, query):
    hits = index.search(query, limit=4)
    return (hits[0].skill_id, hits[0].score) if hits else (None, 0.0)


# ---- the semantic path -----------------------------------------------------


def test_every_in_domain_request_reaches_its_skill(index):
    wrong = [
        (query, got, want)
        for query, want in IN_DOMAIN
        for got, _ in [_top(index, query)]
        if got != want
    ]
    assert not wrong, f"top-1 mismatches: {wrong}"


def test_in_domain_requests_beat_the_floor_with_margin(index):
    lowest = min(_top(index, query)[1] for query, _ in IN_DOMAIN)
    assert lowest >= FLOOR, f"weakest genuine match scored {lowest:.3f}, below the {FLOOR} floor"


def test_out_of_domain_requests_fall_below_the_floor(index):
    scores = {query: _top(index, query)[1] for query in OUT_OF_DOMAIN}
    offenders = {q: s for q, s in scores.items() if s >= FLOOR}
    assert not offenders, f"out-of-domain queries passed the floor: {offenders}"


def test_nonsense_returns_nothing_at_all(index):
    survivors = {q: _top(index, q)[1] for q in NONSENSE if _top(index, q)[0] is not None}
    assert not survivors, f"nonsense matched a skill: {survivors}"


def test_the_two_bands_do_not_overlap(index):
    """The margin the default value depends on, asserted directly."""
    genuine = min(_top(index, q)[1] for q, _ in IN_DOMAIN)
    spurious = max(
        [_top(index, q)[1] for q in OUT_OF_DOMAIN + NONSENSE] or [0.0]
    )
    assert genuine > spurious, (
        f"weakest genuine {genuine:.3f} does not clear strongest spurious {spurious:.3f}; "
        f"re-tune SKILL_MIN_SCORE"
    )


# ---- the lexical fallback --------------------------------------------------
#
# The fallback cannot use the numeric floor: over these same queries genuine
# requests score 0.44-1.00 and out-of-domain 0.00-0.40, so a threshold tight
# enough to reject the false positives also starts rejecting real ones. It uses
# agreement between words instead, and these assert that holds.


def test_lexical_finds_every_in_domain_skill():
    records = [_Record(spec) for spec in REGISTRY]
    wrong = [
        (query, want)
        for query, want in IN_DOMAIN
        if (hits := lexical_search(records, [query], limit=4)) is None
        or not hits
        or hits[0].skill_id != want
    ]
    assert not wrong, f"lexical top-1 mismatches: {wrong}"


def test_lexical_answers_nothing_for_a_nonsense_query():
    records = [_Record(spec) for spec in REGISTRY]
    for query in NONSENSE:
        assert lexical_search(records, [query], limit=4) == [], query


def test_lexical_answers_nothing_for_an_uninstalled_capability():
    """The corroboration rule exists for exactly this: 'play some music' used to
    reach web-search through the 'some' in 'find me some recent news'."""
    records = [_Record(spec) for spec in REGISTRY]
    hits = lexical_search(records, ["play some music"], limit=4)
    assert hits == []
