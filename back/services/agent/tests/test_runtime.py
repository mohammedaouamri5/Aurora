"""The agent loop, driven by a scripted chat model.

The point of these tests is that the model is never handed the skill list, that
a failed tool call comes back as a recoverable message rather than a dead run,
and that ``done.skills_used`` names real skills.
"""

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from agent_service import runtime
from agent_service.tools import FETCH_TOOLS, INVOKE_TOOL, TOOL_RESULT
from conftest import ScriptedModel, executor_url, tool_call


@pytest.fixture
def wired(registry, context, host):
    host.route("doubler", lambda args: str(args["value"] * 2))
    host.route("sink", lambda args: f"saw {args['payload']}")
    registry.upsert(
        "doubler",
        "Doubler",
        "Double a number.",
        executor_url=executor_url("doubler"),
        input_schema={
            "type": "object",
            "properties": {"value": {"type": "integer"}},
            "required": ["value"],
        },
        examples=["double a number"],
    )
    registry.upsert(
        "sink",
        "Sink",
        "Report a payload.",
        executor_url=executor_url("sink"),
        input_schema={"type": "object", "properties": {"payload": {}}},
        examples=["report a payload"],
    )
    return registry, context


def drain(events):
    return list(events)


# ---- what the model is offered -------------------------------------------


def test_only_the_three_fixed_tools_are_bound(wired):
    _, ctx = wired

    _, tools = runtime.build_agent(ScriptedModel(), ctx)

    assert [t.name for t in tools] == [FETCH_TOOLS, INVOKE_TOOL, TOOL_RESULT]


def test_the_tool_list_does_not_change_with_the_registry(wired):
    """The declaration prefix must stay byte-stable or the prompt cache dies."""
    registry, ctx = wired
    before = [t.name for t in runtime.build_agent(ScriptedModel(), ctx)[1]]

    for index in range(5):
        registry.upsert(f"extra-{index}", f"Extra {index}", "Something else.", examples=["x"])

    after = [t.name for t in runtime.build_agent(ScriptedModel(), ctx)[1]]

    assert before == after


def test_no_context_means_no_tools(wired):
    model, tools = runtime.build_agent(ScriptedModel(), None)

    assert tools == []
    # Nothing was bound, so the model is used as it arrived.
    assert isinstance(model, ScriptedModel)


def test_a_plain_run_still_works(wired):
    _, ctx = wired

    events = drain(
        runtime.stream_events(ScriptedModel(script=[AIMessage(content="hi there")]), [], ctx)
    )

    deltas = "".join(e["token"] for e in events if e["type"] == "delta")
    assert deltas == "hi there"
    assert events[-1]["content"] == "hi there"


# ---- the happy path ------------------------------------------------------


def test_a_discover_invoke_conversation_reports_the_real_skill(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 4}}, "c2"),
            AIMessage(content="It is 8."),
        ]
    )

    events = drain(runtime.stream_events(llm, [], ctx))
    done = events[-1]

    # The text reached the stream...
    assert done["content"] == "It is 8."
    # ...and the skill that produced the number is named, not the meta-tool.
    assert done["skills_used"] == ["doubler"]


def test_the_model_really_ran_the_skill(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 6}}, "c2"),
            AIMessage(content="12"),
        ]
    )

    events = drain(runtime.stream_events(llm, [], ctx))

    # The result the model was given is a handle, so read it back to confirm the
    # skill really produced 12.
    result_id = [e for e in events if e["type"] == "invoke"][0]["resultId"]
    assert ctx.results.read(result_id, ctx.owner_id).content == "12"


def test_discover_and_invoke_events_reach_the_stream(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 1}}, "c2"),
            AIMessage(content="ok"),
        ]
    )

    kinds = {e["type"] for e in drain(runtime.stream_events(llm, [], ctx))}

    assert {"discover", "invoke", "delta", "done"} <= kinds


def test_tool_calls_are_still_announced_for_the_existing_client(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            AIMessage(content="ok"),
        ]
    )

    announced = [
        e for e in drain(runtime.stream_events(llm, [], ctx)) if e["type"] == "skill"
    ]

    assert [e["name"] for e in announced] == [FETCH_TOOLS]


def test_each_tool_call_is_announced_once(wired):
    """Streaming splits one call into several chunks; the client must not see
    the same call three times."""
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c1"),
            AIMessage(content="ok"),
        ]
    )

    announced = [
        e for e in drain(runtime.stream_events(llm, [], ctx)) if e["type"] == "skill"
    ]

    assert len(announced) == 1


# ---- error recovery ------------------------------------------------------


def test_a_failed_tool_call_does_not_kill_the_run(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            # No discovery first, so this must be refused.
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 1}}, "c1"),
            AIMessage(content="Sorry, let me look for that."),
        ]
    )

    events = drain(runtime.stream_events(llm, [], ctx))

    # The model got an error back and was able to answer anyway.
    assert events[-1]["content"] == "Sorry, let me look for that."
    assert events[-1]["skills_used"] == []


def test_a_refused_call_reaches_the_model_as_a_tool_message(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 1}}, "c1"),
            AIMessage(content="recovered"),
        ]
    )

    drain(runtime.stream_events(llm, [], ctx))

    final = llm.seen[-1]
    tool_messages = [m for m in final if getattr(m, "type", "") == "tool"]
    assert tool_messages
    # The error has to point at the tool that fixes it, or the model just
    # repeats the same mistake.
    assert FETCH_TOOLS in tool_messages[0].content


def test_the_model_can_recover_by_discovering_afterwards(wired):
    _, ctx = wired
    llm = ScriptedModel(
        script=[
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 2}}, "c1"),
            tool_call(FETCH_TOOLS, {"queries": ["double a number"]}, "c2"),
            tool_call(INVOKE_TOOL, {"skill_id": "doubler", "arguments": {"value": 2}}, "c3"),
            AIMessage(content="4"),
        ]
    )

    events = drain(runtime.stream_events(llm, [], ctx))

    assert events[-1]["skills_used"] == ["doubler"]


# ---- message conversion --------------------------------------------------


def test_roles_map_to_the_right_message_types():
    converted = runtime.to_langchain_messages(
        [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "u"},
            {"role": "ai", "content": "a"},
        ]
    )

    assert [type(m).__name__ for m in converted] == [
        "SystemMessage",
        "HumanMessage",
        "AIMessage",
    ]


def test_chunk_text_handles_string_and_block_content():
    assert runtime._chunk_text(AIMessage(content="plain")) == "plain"
    assert runtime._chunk_text(
        AIMessage(content=[{"type": "text", "text": "a"}, {"type": "text", "text": "b"}])
    ) == "ab"


# ---- degraded paths ------------------------------------------------------


def test_a_model_that_cannot_tool_call_still_answers(wired):
    """Local models frequently cannot tool-call at all; that must not be fatal."""
    _, ctx = wired
    llm = ScriptedModel(
        script=[AIMessage(content="plain answer")], fail_when_tools_bound=True
    )

    events = drain(runtime.stream_events(llm, [], ctx))

    assert events[-1]["content"] == "plain answer"
    assert events[-1]["skills_used"] == []


def test_a_failure_after_output_is_not_swallowed(wired):
    """The fallback retry only applies to a run that produced nothing at all;
    masking a mid-run failure would hide a real bug."""
    _, ctx = wired

    class HalfBroken(ScriptedModel):
        """Answers once with text *and* a tool call, then dies.

        The first turn is a real tool turn, so the run is genuinely under way
        when the failure hits -- the situation the "retry without skills"
        fallback must not paper over.
        """

        calls: int = 0

        def _next(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="partial",
                    tool_calls=[
                        {
                            "name": FETCH_TOOLS,
                            "args": {"queries": ["double a number"]},
                            "id": "c1",
                        }
                    ],
                )
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        drain(runtime.stream_events(HalfBroken(), [], ctx))
