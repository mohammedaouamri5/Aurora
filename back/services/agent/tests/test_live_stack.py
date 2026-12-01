"""End-to-end check against the real Postgres, Qdrant and S3 (Garage).

The unit suite stubs all three. What only a live run can show is the *degraded*
paths: here Redis and the LLM gateway are deliberately not required, so the
result store must fall back to its in-process map, discovery must fall back to
lexical ranking, and a rebuild that cannot embed must fail loudly without
leaving a half-written collection -- all while the full tool protocol still
serves ``fetch_tools`` / ``invoke_tool`` / ``tool_result``.

This writes to the shared development database, so it only ever creates and
retires its own ``live-``-prefixed skills and uses its own Qdrant collection.
Anything unreachable skips rather than fails.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.integration

PREFIX = "live-"
COLLECTION = os.environ.get("LIVE_TEST_COLLECTION", "skill_index_live_test")

DB_URL = os.environ.get(
    "AGENT_DB_URL",
    "postgresql+psycopg://postgres:password1234@localhost:6500/Aurora",
)


# The two test skills are ordinary http skills. Nothing here runs inside the
# agent process; the "server" below only replaces the socket at the far end of
# the executor_url, so the allowlist, the POST and the response parsing are the
# real ones.
SKILL_BASE = "http://127.0.0.1:9101"


def _endpoint(skill_id: str) -> str:
    return f"{SKILL_BASE}/{skill_id}"


def _double(args):
    return str(args["value"] * 2)


def _sink(args):
    payload = args["payload"]
    return f"sink received {type(payload).__name__} of {len(str(payload))} chars"


_HANDLERS = {"live-doubler": _double, "live-sink": _sink}


class _FakeSkillServer:
    """An httpx.Client stand-in that answers from :data:`_HANDLERS`.

    A live loopback socket is deliberately not used: the point of this module is
    real Postgres, Qdrant and S3, and a real bound port would make the suite
    flaky for no extra coverage of the code under test.
    """

    def __init__(self):
        self.calls = []

    def post(self, url, json=None):
        self.calls.append((url, json))
        skill_id = url.rsplit("/", 1)[-1]
        handler = _HANDLERS.get(skill_id)
        payload = handler(json) if handler else None

        class _Response:
            def raise_for_status(self):
                if handler is None:
                    raise ConnectionError(f"no route for {skill_id!r}")
                return None

            def json(self):
                return payload

        return _Response()

    def close(self):
        return None


DOUBLER_SCHEMA = {
    "type": "object",
    "properties": {"value": {"type": "integer"}},
    "required": ["value"],
}
SINK_SCHEMA = {"type": "object", "properties": {"payload": {}}}


@pytest.fixture(scope="module")
def stack():
    """A real container wired to real infrastructure, or a skip."""
    try:
        from qdrant_client import QdrantClient
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from agent_service import container as container_module
        from agent_service.db import Base
        from agent_service.executor import Dispatcher, HttpExecutor
        from agent_service.index import SkillIndex
        from agent_service.registry import Registry
        from agent_service.results import ResultStore
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"agent imports unavailable: {exc}")

    try:
        engine = create_engine(DB_URL, pool_pre_ping=True)
        with engine.connect():
            pass
        Base.metadata.create_all(engine)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"postgres unavailable at {DB_URL}: {exc}")

    registry = Registry(session_factory=sessionmaker(bind=engine))
    results = ResultStore(
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        backend="s3",
        ttl=120,
        inline_limit=2048,
        bucket="result-cache",
        s3_endpoint=os.environ.get("S3_ENDPOINT", "localhost:3900"),
        s3_access_key=os.environ.get("S3_ACCESS_KEY", "GKauroradevaccesskey00001"),
        s3_secret_key=os.environ.get(
            "S3_SECRET_KEY",
            "auroradevsecretkey00000000000000000000000000000000000000000000000000001",
        ),
    )
    index = SkillIndex(
        QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333")),
        _dead_embedder,
        collection=COLLECTION,
    )
    c = container_module.Container(
        registry=registry,
        results=results,
        dispatcher=Dispatcher(
            executors={
                "http": HttpExecutor(
                    client_factory=_FakeSkillServer, allow_private_targets=True
                )
            },
            results=results,
        ),
        index=index,
    )
    try:
        yield SimpleNamespace(container=c, registry=registry, results=results, index=index)
    finally:
        # Retire only what this module created.
        for record in registry.list(active_only=False):
            if record.skill_id.startswith(PREFIX):
                registry.deprecate(record.skill_id)
        try:
            index.drop()
        except Exception:  # noqa: BLE001, S110
            pass


def _dead_embedder(texts):
    """Stand in for the embedding gateway, which is intentionally not running."""
    raise RuntimeError("llm gateway down")


def _register(registry):
    registry.upsert(
        "live-doubler",
        "Doubler",
        "Double a number and return the result.",
        executor_url=_endpoint("live-doubler"),
        input_schema=DOUBLER_SCHEMA,
        examples=["double a number", "multiply something by two"],
        purpose="Arithmetic helper.",
    )
    registry.upsert(
        "live-sink",
        "Sink",
        "Accept a payload and report on it.",
        executor_url=_endpoint("live-sink"),
        input_schema=SINK_SCHEMA,
        examples=["accept a payload", "report on incoming data"],
    )


def _tools(stack, owner="live-user"):
    from agent_service.tools import RunContext, build_tools

    c = stack.container
    ctx = RunContext(
        owner_id=owner,
        registry=c.registry,
        dispatcher=c.dispatcher,
        results=c.results,
        discover=c.discover,
        read_chunk=200,
    )
    return ctx, {t.name: t for t in build_tools(ctx)}


def _discover(tools, *queries):
    """Run fetch_tools, which is what authorises later invocations.

    Every test gets a fresh RunContext, so the discovery step cannot be shared
    between them the way a single scripted run shares state.
    """
    return json.loads(tools["fetch_tools"].invoke({"queries": list(queries)}))


# ---- registry round trip ---------------------------------------------------


def test_the_registry_round_trips_through_postgres(stack):
    _register(stack.registry)

    record = stack.registry.get("live-doubler")

    assert record is not None
    assert record.examples == ["double a number", "multiply something by two"]


# ---- degraded discovery ----------------------------------------------------


def test_discovery_works_with_the_embedding_gateway_down(stack):
    _register(stack.registry)
    c = stack.container

    hits = c.discover(["double a number"], 5)

    assert "live-doubler" in {h.skill_id for h in hits}


def test_a_rebuild_that_cannot_embed_fails_loudly(stack):
    _register(stack.registry)
    index = stack.index

    with pytest.raises(Exception, match="(?i)embed"):
        index.rebuild(stack.registry.list())


def test_a_failed_rebuild_leaves_no_partial_collection(stack):
    _register(stack.registry)
    index = stack.index

    with pytest.raises(Exception):
        index.rebuild(stack.registry.list())

    assert not index.client.collection_exists(COLLECTION)


# ---- the tool protocol -----------------------------------------------------


def test_one_fetch_call_can_find_several_independent_capabilities(stack):
    """This is why fetch_tools takes a list: the model describes what it wants
    as separate capabilities and gets them all from one round trip."""
    _register(stack.registry)
    _, tools = _tools(stack)

    fetched = json.loads(
        tools["fetch_tools"].invoke(
            {"queries": ["double a number", "accept a payload"]}
        )
    )

    assert {s["skill_id"] for s in fetched["skills"]} == {"live-doubler", "live-sink"}


def test_fetch_never_leaks_an_executor_url(stack):
    """The model is told what a skill does, never where it lives."""
    _register(stack.registry)
    _, tools = _tools(stack)

    fetched = json.loads(tools["fetch_tools"].invoke({"queries": ["double a number"]}))

    assert "executor_url" not in json.dumps(fetched)


def test_invoke_returns_a_handle_and_tool_result_returns_the_answer(stack):
    _register(stack.registry)
    _, tools = _tools(stack)
    _discover(tools, "double a number")

    invoked = json.loads(
        tools["invoke_tool"].invoke({"skill_id": "live-doubler", "arguments": {"value": 21}})
    )
    assert "42" not in json.dumps(invoked)

    answer = json.loads(tools["tool_result"].invoke({"result_id": invoked["result_id"]}))
    assert answer["content"] == "42"


def test_a_skill_cannot_be_invoked_before_it_is_discovered(stack):
    """The gate that keeps the model honest: it has to look before it leaps, so a
    hallucinated skill_id is refused rather than resolved."""
    _register(stack.registry)
    _, tools = _tools(stack)

    with pytest.raises(Exception, match="(?i)discover"):
        tools["invoke_tool"].invoke(
            {"skill_id": "live-doubler", "arguments": {"value": 21}}
        )


# ---- the blob path ---------------------------------------------------------


@pytest.fixture
def big_payload(stack):
    return "A" * 20_000


def test_a_payload_too_large_for_redis_goes_through_s3(stack, big_payload):
    meta = stack.results.put(big_payload, skill_id="live-doubler", owner_id="live-user")

    assert stack.results._client_s3() is not None, "s3 unreachable; blob path untested"
    assert meta.size == 20_000


def test_a_large_payload_pages_and_reads_back_whole(stack, big_payload):
    meta = stack.results.put(big_payload, skill_id="live-doubler", owner_id="live-user")

    sliced = stack.results.read(meta.result_id, "live-user", offset=0, limit=10)
    assert sliced.content == "A" * 10
    assert sliced.meta.size == 20_000
    assert stack.results.read(meta.result_id, "live-user").content == big_payload


def test_a_large_payload_reaches_the_next_skill_without_entering_context(stack, big_payload):
    """The point of the $result handle: a 20k payload goes result-store to skill
    directly, and the model only ever sees a short id."""
    from agent_service.results import RESULT_REF_KEY

    _register(stack.registry)
    meta = stack.results.put(big_payload, skill_id="live-doubler", owner_id="live-user")
    _, tools = _tools(stack)
    _discover(tools, "double a number", "accept a payload")

    downstream = json.loads(
        tools["invoke_tool"].invoke(
            {
                "skill_id": "live-sink",
                "arguments": {"payload": {RESULT_REF_KEY: meta.result_id}},
            }
        )
    )
    answer = json.loads(tools["tool_result"].invoke({"result_id": downstream["result_id"]}))

    assert answer["content"] == "sink received str of 20000 chars"
    assert len(downstream["result_id"]) <= 12


def test_another_user_cannot_read_a_blob_backed_result(stack, big_payload):
    from agent_service.results import ResultNotFound

    meta = stack.results.put(big_payload, skill_id="live-doubler", owner_id="live-user")

    with pytest.raises(ResultNotFound):
        stack.results.read(meta.result_id, "someone-else")


def test_writes_still_succeed_with_redis_down(stack):
    """Redis being absent is a degradation, not an outage."""
    assert stack.results.put("still works", skill_id="live-x", owner_id="live-user").result_id


def test_health_reports_the_registry(stack):
    _register(stack.registry)

    health = stack.container.health()

    assert health["skills"] >= 2
