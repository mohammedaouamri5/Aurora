"""The registry of record, and the executor that resolves a skill_id to a run."""

import pytest

from conftest import executor_url

from agent_service.executor import Dispatcher, HttpExecutor, SkillError
from agent_service.registry import (
    RUNTIME_HTTP,
    STATUS_DEPRECATED,
)
from agent_service.registry.store import SkillRecord
from agent_service.results import RESULT_REF_KEY


# ---- registry -------------------------------------------------------------


def test_upsert_then_read_back(registry):
    registry.upsert(
        "web-search",
        "Web search",
        "Search the web and return ranked results.",
        purpose="Look up current information.",
        executor_url=executor_url("web-search"),
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        tags=["research"],
        examples=["search the web for a topic", "look up current information"],
    )

    record = registry.get("web-search")

    assert record.name == "Web search"
    assert record.executor_url == executor_url("web-search")
    assert record.examples == ["search the web for a topic", "look up current information"]
    assert record.active is True


def test_a_skill_is_http_by_default(registry):
    """There is no in-process runtime any more, so an unlabelled row is an
    endpoint. Anything else would have to be spelled out and registered."""
    record = registry.upsert("a", "A", "d")

    assert record.runtime_type == RUNTIME_HTTP


def test_upsert_bumps_the_version(registry):
    registry.upsert("a", "A", "first")
    assert registry.get("a").version == 1

    record = registry.upsert("a", "A", "second")

    assert record.version == 2
    assert record.description == "second"


def test_upsert_replaces_examples_and_drops_duplicates(registry):
    registry.upsert("a", "A", "d", examples=["one", "two", "one", "  ", ""])

    assert registry.get("a").examples == ["one", "two"]


def test_unknown_runtime_type_is_rejected(registry):
    with pytest.raises(ValueError):
        registry.upsert("a", "A", "d", runtime_type="grpc")


def test_deprecate_keeps_the_row_but_hides_it(registry):
    registry.upsert("a", "A", "d")

    assert registry.deprecate("a") is True

    record = registry.get("a")
    # The row survives for audit...
    assert record is not None
    assert record.status == STATUS_DEPRECATED
    # ...but it must not be discoverable or runnable.
    assert record.active is False
    assert registry.list() == []


def test_invisible_skill_is_hidden_from_the_list(registry):
    registry.upsert("hidden", "H", "d", visible=False)

    assert registry.list() == []
    assert [r.skill_id for r in registry.list(visible_only=False)] == ["hidden"]


def test_capability_text_combines_the_metadata(registry):
    registry.upsert(
        "a",
        "A",
        "Does a thing.",
        purpose="So that another thing happens.",
        tags=["x"],
    )

    text = registry.get("a").capability_text()

    assert "A" in text and "Does a thing." in text and "So that" in text and "x" in text


def test_to_schema_exposes_the_interface_not_the_implementation(registry):
    registry.upsert(
        "a", "A", "d", executor_url=executor_url("a"), examples=["x"]
    )

    schema = registry.get("a").to_schema()

    assert set(schema) == {"skill_id", "name", "description", "input_schema"}
    assert "executor_url" not in schema
    assert "examples" not in schema


def test_examples_returns_every_pair(registry):
    registry.upsert("a", "A", "d", examples=["one", "two"])
    registry.upsert("b", "B", "d", examples=["three"])

    assert sorted(registry.examples()) == [("a", "one"), ("a", "two"), ("b", "three")]


def test_deprecated_skill_examples_are_not_indexed(registry):
    registry.upsert("a", "A", "d", examples=["one"])
    registry.deprecate("a")

    assert registry.examples() == []


# ---- executor ------------------------------------------------------------


def _record(**overrides) -> SkillRecord:
    base = dict(
        skill_id="doubler",
        name="Doubler",
        description="Doubles a number.",
        purpose=None,
        runtime_type=RUNTIME_HTTP,
        executor_url=executor_url("doubler"),
        input_schema={
            "type": "object",
            "properties": {"value": {"type": "integer"}},
            "required": ["value"],
        },
        output_schema=None,
    )
    base.update(overrides)
    return SkillRecord(**base)


def test_the_executor_posts_to_the_registered_url(dispatcher, host):
    host.route("doubler", lambda args: {"value": args["value"] * 2})

    outcome = dispatcher.execute(_record(), {"value": 21}, "user-1")

    assert outcome.content == {"value": 42}
    assert outcome.skill_id == "doubler"
    assert outcome.duration_ms >= 0
    # The row's address is what decides, so the request went there.
    assert host.calls[-1][0] == executor_url("doubler")


def test_the_arguments_are_posted_verbatim(results, registry):
    record = _record(executor_url=executor_url("run"))
    http = HttpExecutor(client_factory=_RecordingClient)
    dispatcher = Dispatcher(executors={RUNTIME_HTTP: http}, results=results)

    outcome = dispatcher.execute(record, {"value": 1}, "user-1")

    assert outcome.content["echoed"] == {"value": 1}
    assert _RecordingClient.last_url == executor_url("run")


def test_a_skill_without_a_url_fails_clearly(results):
    record = _record(executor_url=None)
    dispatcher = Dispatcher(executors={RUNTIME_HTTP: HttpExecutor()}, results=results)

    with pytest.raises(SkillError, match="executor_url"):
        dispatcher.execute(record, {"value": 1}, "user-1")


def test_unknown_runtime_type_is_refused_not_guessed(results):
    # A row that names a runtime the agent does not implement -- a hand-edited
    # row, or one written by an older version -- must fail loudly rather than
    # falling back to the one executor that exists.
    record = _record(runtime_type="wasm")
    dispatcher = Dispatcher(executors={RUNTIME_HTTP: HttpExecutor()}, results=results)

    with pytest.raises(SkillError, match="no executor for runtime_type"):
        dispatcher.execute(record, {"value": 1}, "user-1")


def test_missing_required_argument_is_reported(dispatcher):
    with pytest.raises(SkillError, match="missing required argument"):
        dispatcher.execute(_record(), {}, "user-1")


def test_wrong_argument_type_is_reported(dispatcher):
    with pytest.raises(SkillError, match="should be integer"):
        dispatcher.execute(_record(), {"value": "twenty"}, "user-1")


def test_executor_expands_a_result_reference_before_running(results, host):
    """The skill receives the data; the model only ever wrote the handle."""
    host.route("sink", lambda args: f"saw {type(args['payload']).__name__}: {args['payload']}")
    source = results.put([4, 5, 6], skill_id="fetch", owner_id="user-1")
    record = _record(
        skill_id="sink",
        executor_url=executor_url("sink"),
        input_schema={"type": "object", "properties": {"payload": {}}},
    )
    dispatcher = Dispatcher(
        executors={RUNTIME_HTTP: HttpExecutor(client_factory=host.client)},
        results=results,
    )

    outcome = dispatcher.execute(
        record, {"payload": {RESULT_REF_KEY: source.result_id}}, "user-1"
    )

    assert outcome.content == "saw list: [4, 5, 6]"
    assert outcome.resolved_refs == 1
    # What the skill received was the payload, never the handle.
    assert host.calls[-1][1] == {"payload": [4, 5, 6]}


def test_reference_expansion_happens_before_validation_of_the_skill(results, host):
    host.route("sink", lambda args: f"saw {type(args['payload']).__name__}: {args['payload']}")
    source = results.put("hello", skill_id="fetch", owner_id="user-1")
    record = _record(
        skill_id="sink",
        executor_url=executor_url("sink"),
        input_schema={
            "type": "object",
            "properties": {"payload": {"type": "string"}},
        },
    )
    dispatcher = Dispatcher(
        executors={RUNTIME_HTTP: HttpExecutor(client_factory=host.client)},
        results=results,
    )

    # The marker is a dict, but the skill declares a string -- so validation
    # must run after expansion, or every reference would be a type error.
    outcome = dispatcher.execute(
        record, {"payload": {RESULT_REF_KEY: source.result_id}}, "user-1"
    )

    assert outcome.content == "saw str: hello"


class _RecordingClient:
    last_url = None

    def post(self, url, json=None):
        _RecordingClient.last_url = url

        class _Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"url": url, "echoed": json}

        return _Response()

    def close(self):
        return None


def test_an_unreachable_endpoint_is_reported_as_a_skill_error(results, host):
    """A skill that is registered but not answering is an error the model can
    recover from, not a dead run."""
    record = _record(executor_url=executor_url("nowhere"))
    dispatcher = Dispatcher(
        executors={RUNTIME_HTTP: HttpExecutor(client_factory=host.client)},
        results=results,
    )

    with pytest.raises(SkillError, match="endpoint failed"):
        dispatcher.execute(record, {"value": 1}, "user-1")
