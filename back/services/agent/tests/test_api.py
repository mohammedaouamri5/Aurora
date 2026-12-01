"""The HTTP surface: registry CRUD, health, and the agent endpoints.

The container is swapped for one backed by SQLite and the in-process result
store, so the routing, validation and ownership rules are exercised without
Postgres, Qdrant, Redis or S3.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from agent_service import container as container_module
from agent_service import db, main
from agent_service.config import settings
from agent_service.db import Base
from agent_service.executor import Dispatcher, HttpExecutor
from agent_service.tools import FETCH_TOOLS, INVOKE_TOOL, RESERVED_SKILL_IDS
from conftest import ScriptedModel, SkillHost, executor_url, tool_call


@pytest.fixture
def host():
    return SkillHost()


@pytest.fixture
def client(registry, results, monkeypatch, host):
    # The app's lifespan calls init_db(), and the workflow endpoints read the
    # module-global db.SessionLocal. Both point at the configured Postgres, which
    # would make this module depend on a live database. Repoint them at SQLite so
    # the module is genuinely hermetic, as its docstring claims: routing,
    # validation and ownership are what is under test, not the database.
    monkeypatch.setattr(main, "init_db", lambda: None)
    workflow_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(workflow_engine)
    monkeypatch.setattr(
        db,
        "SessionLocal",
        sessionmaker(bind=workflow_engine, autoflush=False, autocommit=False),
    )
    dispatcher = Dispatcher(
        executors={"http": HttpExecutor(client_factory=host.client)},
        results=results,
    )
    container_module.set_container(
        container_module.Container(
            registry=registry,
            results=results,
            dispatcher=dispatcher,
            index=None,
        )
    )
    with TestClient(main.app) as test_client:
        yield test_client
    container_module.set_container(None)


def auth(overrides=None):
    headers = {"X-Aurora-User-Id": str(uuid.uuid4())}
    headers.update(overrides or {})
    return headers


# ---- health ---------------------------------------------------------------


def test_health_reports_the_registry_size(client):
    body = client.get("/health").json()

    assert body["status"] == "ok"
    assert body["skills"] == 0
    # No Qdrant in the test container, and that must not be an error state.
    assert body["index_enabled"] is False


# ---- /skills --------------------------------------------------------------


def test_list_skills_is_empty_at_first(client):
    body = client.get("/skills", headers=auth()).json()

    assert body["skills"] == []


def test_register_then_list(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "web-search",
            "name": "Web search",
            "description": "Search the web.",
            "executor_url": executor_url("web-search"),
            "input_schema": {"type": "object", "properties": {}},
            "examples": ["search the web"],
        },
    )

    assert response.status_code == 200
    assert response.json()["skill_id"] == "web-search"

    listed = client.get("/skills", headers=auth()).json()["skills"]
    assert [s["name"] for s in listed] == ["Web search"]


def test_the_list_carries_the_registry_key_not_just_the_label(client):
    """A skill's name is a display label and need not equal its id.

    The client selects skills to pin and sends the chosen values back, and the
    registry resolves them by id -- so the list has to hand out the id. Without
    it, a skill registered as "web-search" / "Web search" is unpinnable from the
    UI even though it is perfectly registered.
    """
    client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "web-search",
            "name": "Web search",
            "description": "Search the web.",
            "executor_url": executor_url("web-search"),
            "examples": ["search the web"],
        },
    )

    listed = client.get("/skills", headers=auth()).json()["skills"]
    entry = next(s for s in listed if s["skill_id"] == "web-search")

    # The label stays for display, the id for selection.
    assert entry["name"] == "Web search"
    assert entry["skill_id"] == "web-search"


def test_register_requires_a_description(client):
    response = client.post("/skills", headers=auth(), json={"skill_id": "x"})

    assert response.status_code == 422


def test_register_rejects_a_reserved_id(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "invoke_tool",
            "description": "d",
            "executor_url": executor_url("invoke_tool"),
        },
    )

    assert response.status_code == 409
    assert "reserved" in response.json()["detail"]


def test_every_reserved_id_is_actually_reserved(client):
    for name in RESERVED_SKILL_IDS:
        assert (
            client.post(
                "/skills",
                headers=auth(),
                json={
                    "skill_id": name,
                    "description": "d",
                    "executor_url": executor_url(name),
                },
            ).status_code
            == 409
        )


def test_register_rejects_an_unknown_runtime_type(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "x",
            "description": "d",
            "runtime_type": "grpc",
            "executor_url": executor_url("x"),
        },
    )

    assert response.status_code == 400


def test_the_builtin_runtime_is_gone(client):
    """Nothing runs in-process any more, so `builtin` is refused rather than
    accepted and left with no executor behind it."""
    response = client.post(
        "/skills",
        headers=auth(),
        json={"skill_id": "x", "description": "d", "runtime_type": "builtin"},
    )

    assert response.status_code == 400
    assert "runtime_type" in response.json()["detail"]


def test_every_skill_needs_a_url(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={"skill_id": "x", "description": "d"},
    )

    assert response.status_code == 400
    assert "executor_url" in response.json()["detail"]


def test_registration_requires_an_identity(client):
    response = client.post("/skills", json={"skill_id": "x", "description": "d"})

    assert response.status_code == 401


def test_skill_detail_includes_the_examples(client):
    client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "a",
            "description": "d",
            "executor_url": executor_url("a"),
            "examples": ["one", "two"],
        },
    )

    body = client.get("/skills/a", headers=auth()).json()

    assert body["examples"] == ["one", "two"]
    assert body["status"] == "active"


def test_unknown_skill_detail_is_404(client):
    assert client.get("/skills/nope", headers=auth()).status_code == 404


def test_deprecating_hides_the_skill_but_keeps_the_row(client):
    client.post(
        "/skills",
        headers=auth(),
        json={"skill_id": "a", "description": "d", "executor_url": executor_url("a")},
    )

    response = client.request("DELETE", "/skills/a", headers=auth())

    assert response.status_code == 200
    assert client.get("/skills", headers=auth()).json()["skills"] == []
    # Still resolvable, so the registry keeps its history.
    assert client.get("/skills/a", headers=auth()).json()["status"] == "deprecated"


def test_deprecating_an_unknown_skill_is_404(client):
    assert client.request("DELETE", "/skills/nope", headers=auth()).status_code == 404


# ---- browsing the index ----------------------------------------------------


def test_browse_reports_the_index_as_unavailable_rather_than_failing(client):
    """No Qdrant in this rig. The browse endpoint must degrade to a readable
    answer, because the page it feeds has to render something either way."""
    body = client.get("/skills/index").json()

    assert body["available"] is False
    assert body["skills"] == []


def test_browse_is_not_read_as_a_skill_id(client):
    """"/skills/index" sits next to "/skills/{skill_id}". Starlette matches in
    declaration order, so a reversed pair would read "index" as a skill id and
    the browse page would 404 forever."""
    response = client.get("/skills/index")

    assert response.status_code == 200
    assert response.json()["available"] is False


def test_browse_never_leaks_the_executor_url(client):
    """The browse page is a developer view of the index, but executor addresses
    still do not belong in it -- they are infrastructure detail."""
    client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "remote",
            "name": "Remote",
            "description": "Runs over HTTP.",
            "executor_url": executor_url("remote"),
            "examples": ["run the remote thing"],
        },
    )

    assert "executor_url" not in client.get("/skills/index").text


def test_reindex_without_qdrant_is_503_not_500(client):
    # The status also proves the route resolved: "reindex" is a static segment
    # declared after "/skills/{skill_id}", so a routing shadow would surface as
    # 404 or 405 rather than the 503 the handler raises.
    response = client.post("/skills/reindex", headers=auth())

    assert response.status_code == 503


# ---- workflows ------------------------------------------------------------


def test_workflow_lifecycle(client):
    identity = auth()
    created = client.post("/workflows", headers=identity, json={"title": "Test"})
    assert created.status_code == 200
    workflow_id = created.json()["workflowId"]

    listed = client.get("/workflows", headers=identity).json()["workflows"]
    assert [w["workflowId"] for w in listed] == [workflow_id]

    assert client.delete(f"/workflows/{workflow_id}", headers=identity).status_code == 200
    assert client.get(f"/workflows/{workflow_id}/turns", headers=identity).status_code == 404


def test_workflows_are_scoped_per_user(client):
    created = client.post("/workflows", headers=auth(), json={"title": "Mine"})

    other = client.get("/workflows", headers=auth({"X-Aurora-User-Id": str(uuid.uuid4())}))

    assert other.json()["workflows"] == []
    assert created.status_code == 200


def test_a_bad_workflow_id_is_400(client):
    assert client.get("/workflows/not-a-uuid/turns", headers=auth()).status_code == 400


def test_every_agent_endpoint_needs_an_identity(client):
    for path, body in (
        ("/workflows", {"title": "x"}),
        ("/agent/invoke", {"messages": [{"role": "user", "content": "hi"}]}),
        ("/agent/stream", {"text": "hi"}),
    ):
        assert client.post(path, json=body).status_code == 401


# ---- agent endpoints ------------------------------------------------------


def test_invoke_without_a_provider_is_503(client, monkeypatch):
    def explode(_model=None):
        raise ConnectionError("ollama is down")

    monkeypatch.setattr(main, "build_chat_model", explode)

    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "hi"}]},
    )

    # A provider outage must surface as a clear, retryable status rather than a
    # stack trace.
    assert response.status_code == 503
    assert response.json()["detail"] == "LLM provider unavailable"


def test_stream_without_a_provider_is_503(client, monkeypatch):
    def explode(_model=None):
        raise ConnectionError("ollama is down")

    monkeypatch.setattr(main, "build_chat_model", explode)

    response = client.post("/agent/stream", headers=auth(), json={"text": "hi"})

    assert response.status_code == 503


def test_invoke_rejects_an_unknown_model(client):
    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "hi"}], "model": "not-real"},
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "not-real" in detail
    # The usable ids have to be in the message, or the picker is a dead end.
    assert settings.available_models[0] in detail


def test_stream_rejects_an_unknown_model(client):
    response = client.post(
        "/agent/stream", headers=auth(), json={"text": "hi", "model": "not-real"}
    )

    assert response.status_code == 400
    assert "not-real" in response.json()["detail"]


def test_models_lists_the_allowlist_and_the_default(client):
    response = client.get("/models", headers=auth())

    assert response.status_code == 200
    body = response.json()
    assert body["models"] == list(settings.available_models)
    assert body["default"] == settings.ollama_model
    # A picker with nothing in it is worse than no picker.
    assert body["models"]


def test_the_chosen_model_reaches_the_provider(client, monkeypatch):
    seen = {}

    def record(model=None):
        seen["model"] = model
        return ScriptedModel(script=[AIMessage(content="ok")])

    monkeypatch.setattr(main, "build_chat_model", record)
    wanted = settings.available_models[0]

    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "hi"}], "model": wanted},
    )

    assert response.status_code == 200
    assert seen["model"] == wanted


def test_no_model_means_the_configured_default(client, monkeypatch):
    seen = {}

    def record(model=None):
        seen["model"] = model
        return ScriptedModel(script=[AIMessage(content="ok")])

    monkeypatch.setattr(main, "build_chat_model", record)

    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "hi"}]},
    )

    assert response.status_code == 200
    assert seen["model"] == settings.ollama_model


def test_invoke_runs_the_loop_and_names_the_skill(client, host, monkeypatch):
    """The non-streaming endpoint has to drive the same loop as /agent/stream.

    It is a separate entry point with its own transcript handling, so covering
    only the streaming side would leave the whole ``run_agent`` path unexercised.
    """
    host.route("doubler", lambda args: str(args["value"] * 2))
    client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "doubler",
            "description": "Double a number.",
            "executor_url": executor_url("doubler"),
            "input_schema": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
            },
            "examples": ["double a number"],
        },
    )

    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 4}}, "c2"),
            AIMessage(content="It is 8."),
        ]
    )
    monkeypatch.setattr(main, "build_chat_model", lambda _model=None: llm)

    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "double 4"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["content"] == "It is 8."
    # The skill that ran, not the meta-tool that was called.
    assert body["skills_used"] == ["doubler"]


def test_invoke_reports_a_failed_tool_call_as_a_recoverable_answer(client, host, monkeypatch):
    """A refused skill call must not take the request down with it."""
    host.route("doubler", lambda args: str(args["value"] * 2))
    llm = ScriptedModel(
        script=[
            # No discovery first, so the model has to be told to look first.
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 1}}, "c1"),
            AIMessage(content="Sorry, let me look for that."),
        ]
    )
    monkeypatch.setattr(main, "build_chat_model", lambda _model=None: llm)

    response = client.post(
        "/agent/invoke",
        headers=auth(),
        json={"messages": [{"role": "user", "content": "double 1"}]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["content"] == "Sorry, let me look for that."
    # No skill ran, and that is what the answer has to convey: the endpoint
    # reports the refused call rather than the discovery tool it asked for.
    assert "doubler" not in body["skills_used"]


def test_stream_requires_text(client):
    response = client.post("/agent/stream", headers=auth(), json={"text": "   "})

    assert response.status_code == 400


def test_stream_rejects_an_unknown_workflow(client):
    response = client.post(
        "/agent/stream",
        headers=auth(),
        json={"workflowId": str(uuid.uuid4()), "text": "hello"},
    )

    assert response.status_code == 404


def test_stream_rejects_a_malformed_workflow_id(client):
    response = client.post(
        "/agent/stream", headers=auth(), json={"workflowId": "nope", "text": "hello"}
    )

    assert response.status_code == 400


# ---- the trace -------------------------------------------------------------
#
# The trace exists so a run can be taken apart after the fact: every model call,
# every tool call, every result written to the store. These cover what has to be
# in it and, more importantly, what must not be reachable through it.


def _run_a_skill(client, host, monkeypatch, user_headers=None):
    """Drive one streaming run that discovers and invokes a skill."""
    host.route("doubler", lambda args: str(args["value"] * 2))
    client.post(
        "/skills",
        headers=user_headers or auth(),
        json={
            "skill_id": "doubler",
            "description": "Double a number.",
            "executor_url": executor_url("doubler"),
            "input_schema": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
            },
            "examples": ["double a number"],
        },
    )
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 4}}, "c2"),
            AIMessage(content="It is 8."),
        ]
    )
    monkeypatch.setattr(main, "build_chat_model", lambda _model=None: llm)

    headers = user_headers or auth()
    created = client.post("/workflows", headers=headers, json={"title": "Traced"}).json()
    response = client.post(
        "/agent/stream",
        headers=headers,
        json={"workflowId": created["workflowId"], "text": "double 4"},
    )
    assert response.status_code == 200
    assert "event: done" in response.text
    return created["workflowId"], headers


def test_the_trace_records_the_whole_run(client, host, monkeypatch):
    workflow_id, headers = _run_a_skill(client, host, monkeypatch)

    body = client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()

    kinds = [e["kind"] for e in body["events"]]
    # The run, the model calls that drove it, the tools it called, the discovery
    # and the invocation with the stored result, then the end of the run.
    for expected in ("run_start", "llm_call", "tool_call", "discover", "invoke", "run_end"):
        assert expected in kinds, f"{expected} missing from {kinds}"
    # Insertion order, not timestamp order: a trace read out of sequence is a
    # list of facts rather than a story.
    seqs = [e["seq"] for e in body["events"]]
    assert seqs == sorted(seqs)
    assert kinds[0] == "run_start"
    assert kinds[-1] == "run_end"

    invocation = next(e for e in body["events"] if e["kind"] == "invoke")
    assert invocation["name"] == "doubler"
    # The result store is the one step that leaves no trace anywhere else, so the
    # id, the size and where the body went all have to be here.
    assert invocation["detail"]["resultId"]
    assert invocation["detail"]["sizeBytes"] == len("8")
    assert invocation["detail"]["storage"] in ("inline", "blob", "memory")

    tool = next(e for e in body["events"] if e["kind"] == "tool_call")
    assert tool["name"] in (FETCH_TOOLS, INVOKE_TOOL)
    assert tool["detail"]["arguments"]
    assert tool["durationMs"] is not None


def test_the_trace_summarises_what_the_run_cost(client, host, monkeypatch):
    workflow_id, headers = _run_a_skill(client, host, monkeypatch)

    summary = client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()["summary"]

    assert summary["runs"] == 1
    # Three model turns in the script: discover, invoke, answer.
    assert summary["llmCalls"] == 3
    assert summary["toolCalls"] == 2
    assert summary["skills"] == ["doubler"]
    assert summary["results"] == 1
    assert summary["bytesStored"] == len("8")
    assert summary["errors"] == 0
    # Every event hangs off the user turn that caused it, so the history can be
    # read per prompt rather than as one list.
    trace = client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()
    turn_ids = {t["id"] for t in client.get(f"/workflows/{workflow_id}/turns", headers=headers).json()["turns"]}
    assert {e["turnId"] for e in trace["events"]} <= turn_ids
    assert len({e["turnId"] for e in trace["events"]}) == 1


def test_a_failed_tool_call_is_recorded_as_an_error(client, host, monkeypatch):
    """The failed call is the interesting one: it is the step that explains why
    the run went the way it did."""
    llm = ScriptedModel(
        script=[
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 1}}, "c1"),
            AIMessage(content="Let me look for that skill first."),
        ]
    )
    monkeypatch.setattr(main, "build_chat_model", lambda _model=None: llm)
    headers = auth()
    created = client.post("/workflows", headers=headers, json={"title": "Failed"}).json()

    client.post(
        "/agent/stream",
        headers=headers,
        json={"workflowId": created["workflowId"], "text": "double 1"},
    )

    body = client.get(f"/workflows/{created['workflowId']}/trace", headers=headers).json()
    failed = [e for e in body["events"] if e["status"] == "error"]
    assert failed, [e["kind"] for e in body["events"]]
    assert failed[0]["name"] == INVOKE_TOOL
    assert body["summary"]["errors"] == 1


def test_a_run_that_never_happens_is_reported_as_missing(client):
    """An untraced prompt and an unrun one look the same otherwise: both show an
    empty trace. Which one it is has to be visible."""
    headers = auth()
    created = client.post("/workflows", headers=headers, json={"title": "Never run"}).json()
    workflow_id = created["workflowId"]
    # A user turn with no run behind it, as a client that was stopped leaves.
    db.add_turn(uuid.UUID(workflow_id), "user", "hello")

    body = client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()

    assert body["events"] == []
    assert body["summary"]["runs"] == 0
    assert body["summary"]["missingRuns"] == 1


def test_the_trace_is_scoped_to_its_owner(client, host, monkeypatch):
    workflow_id, _ = _run_a_skill(client, host, monkeypatch)

    response = client.get(
        f"/workflows/{workflow_id}/trace", headers=auth({"X-Aurora-User-Id": str(uuid.uuid4())})
    )

    # Another user's trace is a 404, not an empty one: an empty body would be
    # indistinguishable from a workflow that never ran.
    assert response.status_code == 404


def test_a_trace_needs_an_identity(client):
    workflow_id = client.post("/workflows", headers=auth(), json={"title": "x"}).json()["workflowId"]

    assert client.get(f"/workflows/{workflow_id}/trace").status_code == 401


def test_a_stored_result_can_be_read_back_through_its_workflow(client, host, monkeypatch):
    workflow_id, headers = _run_a_skill(client, host, monkeypatch)
    result_id = next(
        e["detail"]["resultId"]
        for e in client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()["events"]
        if e["kind"] == "invoke"
    )

    body = client.get(
        f"/workflows/{workflow_id}/results/{result_id}", headers=headers
    ).json()

    assert body["available"] is True
    assert body["content"] == "8"
    assert body["skillId"] == "doubler"
    assert body["truncated"] is False


def test_a_result_from_another_workflow_is_not_readable_through_this_one(
    client, host, monkeypatch
):
    """The result id has to belong to the workflow it is asked for. Ownership of
    the store is not the whole boundary: this route must not become a way to
    read a result through a workflow that merely exists."""
    first_id, headers = _run_a_skill(client, host, monkeypatch)
    result_id = next(
        e["detail"]["resultId"]
        for e in client.get(f"/workflows/{first_id}/trace", headers=headers).json()["events"]
        if e["kind"] == "invoke"
    )
    other = client.post("/workflows", headers=headers, json={"title": "Other"}).json()

    response = client.get(
        f"/workflows/{other['workflowId']}/results/{result_id}", headers=headers
    )

    assert response.status_code == 404


def test_an_expired_result_reports_itself_as_unavailable(client, host, monkeypatch):
    """Results are temporary. The trace outlives them, and says so rather than
    returning an empty body that reads like an empty result."""
    workflow_id, headers = _run_a_skill(client, host, monkeypatch)
    trace = client.get(f"/workflows/{workflow_id}/trace", headers=headers).json()
    result_id = next(
        e["detail"]["resultId"] for e in trace["events"] if e["kind"] == "invoke"
    )
    # The store forgets it; the trace row does not.
    container_module.container().results._memory.clear()

    body = client.get(
        f"/workflows/{workflow_id}/results/{result_id}", headers=headers
    ).json()

    assert body["available"] is False
    assert body["content"] is None
    assert result_id in client.get(f"/workflows/{workflow_id}/trace", headers=headers).text
