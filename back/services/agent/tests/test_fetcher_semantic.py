"""Is the fetcher actually complete?

Every existing test drives fetch_tools through a fake embedder or with the
index disabled, so the semantic path -- the one the fetcher exists to use --
has never been run end to end. This does, with real Qdrant and real
embeddings, through the real Container and the real fetch_tools tool.
"""

from __future__ import annotations

import json

import pytest

from agent_service.index import SkillIndex
from agent_service.llmclient import LLMClient

pytestmark = pytest.mark.integration

COLLECTION = "fetcher_e2e"


@pytest.fixture
def stack(registry, host):
    """A real container with a real index over real embeddings."""
    import json as _json
    import os
    import urllib.request

    from qdrant_client import QdrantClient

    from agent_service import container as container_module
    from agent_service.executor import Dispatcher, HttpExecutor
    from agent_service.results import ResultStore

    addr = os.environ.get("LLM_ADDR", "localhost:50053")

    def embed(texts):
        # Route through the gRPC client when it is up (production path);
        # otherwise Ollama's HTTP embed endpoint.
        try:
            return LLMClient(addr).embed(list(texts))
        except Exception:
            base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
            model = os.environ.get("EMBED_MODEL", "all-minilm")
            req = urllib.request.Request(
                f"{base}/api/embed",
                data=_json.dumps({"model": model, "input": list(texts)}).encode(),
                headers={"Content-Type": "application/json"},
            )
            return _json.loads(urllib.request.urlopen(req, timeout=60).read())[
                "embeddings"
            ]

    # The service registers nothing of its own, so the corpus has to be posted
    # in the way an operator would. Two skills with deliberately similar names
    # and quite different phrasings, because what is under test is whether the
    # right one comes back for a given wording.
    from conftest import executor_url

    registry.upsert(
        "search-news",
        "News search",
        "Search recent news articles about a topic.",
        executor_url=executor_url("search-news"),
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        examples=["what happened today", "find me the latest on a topic"],
    )
    registry.upsert(
        "translate",
        "Translator",
        "Translate a passage into another language.",
        executor_url=executor_url("translate"),
        input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
        examples=["put this in french", "change the language of this text"],
    )

    results = ResultStore(backend="memory", ttl=60)
    index = None
    try:
        index = SkillIndex(
            QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
            embed,
            collection=COLLECTION,
            min_score=0.45,
        )
        index.rebuild(registry.list())
    except Exception as exc:
        pytest.skip(f"qdrant/embeddings unavailable: {exc}")

    c = container_module.Container(
        registry=registry,
        results=results,
        dispatcher=Dispatcher(
            executors={
                "http": HttpExecutor(
                    client_factory=host.client, allow_private_targets=True
                )
            },
            results=results,
        ),
        index=index,
    )
    try:
        yield c
    finally:
        try:
            index.drop()
        except Exception:
            pass


def fetch(c, *queries, limit=0):
    from agent_service.tools import RunContext, build_tools

    ctx = RunContext(
        owner_id="fetcher",
        registry=c.registry,
        dispatcher=c.dispatcher,
        results=c.results,
        discover=c.discover,
    )
    tools = {t.name: t for t in build_tools(ctx)}
    return ctx, json.loads(
        tools["fetch_tools"].invoke({"queries": list(queries), "limit": limit})
    )


def test_the_semantic_path_answers_a_plain_capability_request(stack):
    _, out = fetch(stack, "what happened today")
    ids = [s["skill_id"] for s in out["skills"]]
    print("  ->", [(s["skill_id"], s.get("matched_your_query")) for s in out["skills"]])
    assert "search-news" in ids, out


def test_the_semantic_path_answers_several_queries_in_one_call(stack):
    _, out = fetch(stack, "what happened today", "put this in french")
    ids = {s["skill_id"] for s in out["skills"]}
    print("  ->", ids)
    assert {"search-news", "translate"} <= ids, out


def test_a_query_with_no_capability_returns_nothing_rather_than_a_guess(stack):
    _, out = fetch(stack, "book me a flight to tokyo")
    print("  ->", out)
    assert out["skills"] == []
    assert "hint" in out


def test_every_returned_entry_carries_the_interface_the_model_needs(stack):
    _, out = fetch(stack, "what happened today")
    entry = out["skills"][0]
    print("  ->", _json_keys(entry))
    for key in ("skill_id", "description", "input_schema", "matched_your_query"):
        assert key in entry, f"fetch_tools omitted {key}: {entry}"


def test_a_multi_query_call_answers_each_query_not_just_the_first(stack):
    """The batching is the point of taking a list. If query two is dropped, the
    model silently loses a capability it asked for."""
    ctx, out = fetch(stack, "what happened today", "book me a flight to tokyo")
    ids = [s["skill_id"] for s in out["skills"]]
    print("  ->", ids)
    assert ids == ["search-news"], out
    # Nothing bogus was smuggled in for the unmatched query.
    assert len(ids) == 1


def test_limit_is_honoured(stack):
    _, out = fetch(stack, "what happened today", "put this in french", limit=1)
    assert len(out["skills"]) <= 1, out


def _json_keys(d):
    return sorted(d.keys())
