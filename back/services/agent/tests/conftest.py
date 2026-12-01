"""Shared fixtures.

Everything here runs without Postgres, Qdrant, Redis or S3: the registry is
backed by an in-memory SQLite database and the result store by its in-process
fallback. That is deliberate -- the behaviour under test is the protocol, not the
infrastructure.

The skills under test are ``http`` skills, like every real one. Their endpoints
are handled in-process by :class:`SkillHost` rather than by a loopback socket,
but the executor, the URL allowlist and reference expansion all run for real: the
only thing faked is the socket at the far end.
"""

import json
from typing import Any, Iterator, List, Optional

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from agent_service.db import Base
from agent_service.executor import Dispatcher, HttpExecutor
from agent_service.permissions import GrantStore, PermissionManager
from agent_service.registry import Registry
from agent_service.results import ResultStore
from agent_service.tools import RunContext

# Where the fake skill host pretends to listen. A literal address, not a name:
# the executor resolves the target before requesting it, so a fictional hostname
# would fail the guard and depend on the host's resolver.
SKILL_HOST = "http://127.0.0.1:9000"


def executor_url(skill_id: str) -> str:
    """The endpoint a test skill is registered at."""
    return f"{SKILL_HOST}/{skill_id}"


class SkillHost:
    """In-process stand-in for the service that a registered skill points at.

    Routing is by URL path, so a test registers a skill at
    ``executor_url("doubler")`` and the handler registered under ``"doubler"``
    answers it. That keeps the mapping between registry row and behaviour
    explicit, the way it is in production: the row names an address, the address
    decides what runs.
    """

    def __init__(self):
        self.handlers: dict[str, object] = {}
        self.calls: list[tuple[str, dict]] = []

    def route(self, skill_id: str, handler) -> None:
        self.handlers[skill_id] = handler

    def client(self):
        return _StubHttpClient(self)

    def handle(self, url: str, arguments: dict):
        skill_id = url.rsplit("/", 1)[-1]
        self.calls.append((url, arguments))
        handler = self.handlers.get(skill_id)
        if handler is None:
            raise ConnectionError(f"no skill host route for {skill_id!r}")
        return handler(arguments)


class _StubHttpClient:
    """Minimal stand-in for httpx.Client, wired to a SkillHost."""

    def __init__(self, host: SkillHost):
        self._host = host

    def post(self, url, json=None):
        host = self._host

        class _Response:
            """Mimics the two things HttpExecutor reads off a response.

            ``.json()`` raises for a non-JSON body rather than inventing a
            structure, because that is how httpx behaves and it is what sends the
            executor down its text fallback -- a real endpoint answering plain
            text is the common case, not an edge case.
            """

            def __init__(self, payload):
                self._payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                if isinstance(self._payload, (dict, list)):
                    return self._payload
                raise ValueError("body is not JSON")

            @property
            def text(self):
                if isinstance(self._payload, str):
                    return self._payload
                return json.dumps(self._payload)

        try:
            payload = host.handle(url, json)
        except ConnectionError as exc:
            # A refused connection becomes an exception on raise_for_status,
            # which is the path a real unreachable endpoint takes into a
            # SkillError the model can recover from.
            class _Failed:
                def raise_for_status(self_inner):
                    raise OSError(str(exc))

            return _Failed()

        return _Response(payload)

    def close(self):
        return None


@pytest.fixture
def host():
    return SkillHost()


@pytest.fixture
def registry():
    """A registry of record backed by SQLite, with the skill tables created."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return Registry(session_factory=factory)


@pytest.fixture
def results():
    return ResultStore(backend="memory", ttl=60)


@pytest.fixture
def permission_store():
    """Persistent consent decisions, against the same in-memory SQLite rig."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return GrantStore(session_factory=factory)


@pytest.fixture
def permissions(permission_store):
    return PermissionManager(permission_store)


@pytest.fixture
def dispatcher(results, host):
    """A dispatcher with the one executor the service has, pointed at the host.

    ``allow_private_targets`` is on because the fake host is on loopback, which
    is also the default in production: internal skill services live on a private
    network.
    """
    return Dispatcher(
        executors={
            "http": HttpExecutor(
                client_factory=host.client,
                allow_private_targets=True,
            ),
        },
        results=results,
    )


@pytest.fixture
def context(registry, results, dispatcher):
    """A run context wired to the in-memory pieces, with fixed discovery."""

    def discover(queries, limit):
        found = []
        for query in queries:
            for record in registry.list():
                haystack = " ".join(
                    [record.name, record.description, *record.examples]
                ).lower()
                if any(word.lower() in haystack for word in query.split()):
                    found.append(record)
        seen = {}
        for record in found:
            seen.setdefault(record.skill_id, record)
        return [_Hit(r.skill_id) for r in list(seen.values())[:limit]]

    return RunContext(
        owner_id="user-1",
        registry=registry,
        dispatcher=dispatcher,
        results=results,
        discover=discover,
        read_chunk=200,
    )


class _Hit:
    def __init__(self, skill_id, score=1.0, matched="", kind="example"):
        self.skill_id = skill_id
        self.score = score
        self.matched = matched or skill_id
        self.kind = kind


# ---- a scripted model -------------------------------------------------------
#
# Shared because both the loop tests and the HTTP tests need to drive a run
# without a provider: the runtime is the thing under test, not the model.


def _tokens(text: str):
    words = (text or "").split(" ")
    for position, word in enumerate(words):
        yield word if position == 0 else " " + word


class ScriptedModel(BaseChatModel):
    """A chat model that replays a fixed script, one message per turn.

    A real ``BaseChatModel`` rather than a stub object, because the loop streams
    it: text has to arrive as chunks and tool calls as ``tool_call_chunks``, the
    same way a provider would deliver them.
    """

    script: List[AIMessage] = []
    seen: List[Any] = []
    bound_tools: Optional[List[str]] = None
    fail_when_tools_bound: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _next(self, messages) -> AIMessage:
        self.seen.append(list(messages))
        if not self.script:
            return AIMessage(content="done")
        return self.script.pop(0)

    def bind_tools(self, tools, **kwargs):
        bound = self.model_copy(deep=True)
        bound.bound_tools = [t.name if hasattr(t, "name") else t for t in tools]
        bound.script = list(self.script)
        bound.seen = self.seen
        return bound

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        if self.bound_tools and self.fail_when_tools_bound:
            raise RuntimeError("this model cannot tool-call")
        message = self._next(messages)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(
        self, messages, stop=None, run_manager: CallbackManagerForLLMRun = None, **kwargs
    ) -> Iterator[ChatGeneration]:
        # A model that cannot tool-call has to say so on the streaming path too:
        # the run is streamed, so refusing only in _generate would leave the
        # degraded retry untested.
        if self.bound_tools and self.fail_when_tools_bound:
            raise RuntimeError("this model cannot tool-call")
        message = self._next(messages)

        # Text first, then any tool call -- the order providers use, and the
        # only way to exercise a turn that both talks and acts.
        for token in _tokens(message.content):
            yield ChatGenerationChunk(message=AIMessageChunk(content=token))

        if message.tool_calls:
            # Mirror how providers deliver a tool call: name and arguments
            # arrive in their own chunks, with an index to key them by.
            for index, call in enumerate(message.tool_calls):
                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content="",
                        tool_call_chunks=[
                            {
                                "name": call["name"],
                                "args": json.dumps(call["args"]),
                                "id": call.get("id", f"c{index}"),
                                "index": index,
                            }
                        ],
                    )
                )

    @property
    def _identifying_params(self):
        return {}


def tool_call(name, args, call_id="c1"):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )
