"""The three fixed tools, exercised as the model would drive them."""

import json

import pytest

from agent_service.results import RESULT_REF_KEY
from agent_service.tools import (
    FETCH_TOOLS,
    INVOKE_TOOL,
    TOOL_RESULT,
    RunContext,
    build_tools,
)
from conftest import executor_url


def call(tool_name, ctx, **kwargs):
    """Invoke a built tool the way LangChain would, returning parsed JSON."""
    tools = {t.name: t for t in build_tools(ctx)}
    return json.loads(tools[tool_name].invoke(kwargs))


@pytest.fixture
def ready(registry, context, host):
    """A registry with one working skill that needs an input."""
    # A real endpoint answers with a body, so these return text rather than the
    # raw object: that is the shape the result store then hands to `tool_result`.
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
        examples=["double a number", "multiply something by two"],
    )
    return registry, context


# ---- <fetch-tools> --------------------------------------------------------


def test_fetch_returns_the_interface_for_a_matching_skill(ready, context):
    _, ctx = ready

    result = call(FETCH_TOOLS, ctx, queries=["double a number"])

    assert [s["skill_id"] for s in result["skills"]] == ["doubler"]
    assert result["skills"][0]["input_schema"]["properties"]["value"] == {"type": "integer"}


def test_fetch_marks_the_skill_as_invokable(ready, context):
    _, ctx = ready
    assert ctx.may_invoke("doubler") is False

    call(FETCH_TOOLS, ctx, queries=["double a number"])

    assert ctx.may_invoke("doubler") is True


def test_fetch_accepts_several_queries_in_one_call(ready, context):
    _, ctx = ready

    result = call(FETCH_TOOLS, ctx, queries=["double a number", "multiply by two"])

    # Both phrasings resolve to the same skill, returned once.
    assert [s["skill_id"] for s in result["skills"]] == ["doubler"]


def _add_tripler(ctx):
    """A second skill that the same query also matches, so a limit has something
    to actually cut. Without it every query resolves to doubler alone and a
    broken limit is invisible."""
    ctx.registry.upsert(
        "tripler",
        "Tripler",
        "Triple a number.",
        executor_url=executor_url("tripler"),
        input_schema={
            "type": "object",
            "properties": {"value": {"type": "integer"}},
            "required": ["value"],
        },
        examples=["multiply something by three"],
    )


def test_an_explicit_limit_is_a_ceiling(ready, context):
    """FetchToolsArgs promises "maximum skills to return". The fetcher used to
    add one per query on top of the requested limit, so asking for 1 across two
    queries returned 2 -- spending context the caller did not agree to. Two
    queries, not one: with a single query the old formula and the fix agree,
    which is what let the bug survive."""
    _, ctx = ready
    _add_tripler(ctx)

    result = call(
        FETCH_TOOLS, ctx, queries=["multiply something", "double a number"], limit=1
    )

    assert len(result["skills"]) <= 1, result


def test_an_omitted_limit_falls_back_to_the_configured_search_limit(ready, context):
    """Returning exactly one skill per query read as "answered" while hiding
    the other capabilities the model asked for, and the model cannot tell that
    apart from Aurora genuinely not having them.

    One query, not two: batched, the old formula coincidentally returned the
    same 2 and the test passed against the very bug it describes.
    """
    _, ctx = ready
    _add_tripler(ctx)
    ctx.search_limit = 5

    result = call(FETCH_TOOLS, ctx, queries=["multiply something"])

    assert len(result["skills"]) == 2, result


def test_the_configured_search_limit_still_caps_an_omitted_limit(ready, context):
    """SKILL_SEARCH_LIMIT is inert if the fetcher ignores it, so assert the
    default is a real ceiling and not just a suggestion. Batched, for the same
    reason as the ceiling test: per-query, the old formula coincidentally
    matched whatever this set."""
    _, ctx = ready
    _add_tripler(ctx)
    ctx.search_limit = 1

    result = call(FETCH_TOOLS, ctx, queries=["multiply something", "double a number"])

    assert len(result["skills"]) == 1, result


def test_fetch_with_no_queries_hints_rather_than_failing(context):
    result = call(FETCH_TOOLS, context, queries=[])

    assert result["skills"] == []
    assert "plain language" in result["hint"]


def test_fetch_with_no_match_says_so_explicitly(context):
    result = call(FETCH_TOOLS, context, queries=["quantum chromodynamics"])

    assert result["skills"] == []
    assert "No registered skill matched" in result["hint"]


def test_fetch_does_not_return_deprecated_skills(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])
    ctx.registry.deprecate("doubler")

    # Still reachable via the index stub, but the registry vetoes it.
    result = call(FETCH_TOOLS, ctx, queries=["double a number"])

    assert result["skills"] == []
    assert "doubler" not in ctx.discovered or ctx.discovered == {"doubler"}


def test_fetch_emits_a_discover_event(ready, context):
    _, ctx = ready

    call(FETCH_TOOLS, ctx, queries=["double a number"])

    assert [e["type"] for e in ctx.events] == ["discover"]
    assert ctx.events[0]["skillIds"] == ["doubler"]


# ---- <invoke-tool> --------------------------------------------------------


def test_invoke_returns_a_handle_not_the_output(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    result = call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 21})

    # The answer itself is absent: no field carries it. Substring-matching the
    # serialised response instead would flake, because result_id is random hex
    # and roughly one handle in 300 contains "42".
    assert "content" not in result
    assert "42" not in [str(value) for value in result.values()]
    # ...but it is one read away.
    assert result["result_id"]
    assert call(TOOL_RESULT, ctx, result_id=result["result_id"])["content"] == "42"


def test_invoke_records_the_skill_as_used(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 1})

    assert ctx.invoked == ["doubler"]


def test_invoke_does_not_double_count_a_repeated_skill(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])
    call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 1})
    call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 2})

    assert ctx.invoked == ["doubler"]


def test_invoke_before_fetch_is_refused_with_a_recovery_hint(context):
    with pytest.raises(Exception) as excinfo:
        call(INVOKE_TOOL, context, skill_id="doubler", arguments={})

    message = str(excinfo.value)
    assert "have not discovered" in message
    # The error must point back at the tool that fixes it.
    assert FETCH_TOOLS in message


def test_invoke_of_an_invented_skill_id_is_refused(context):
    call(FETCH_TOOLS, context, queries=["double a number"])

    with pytest.raises(Exception, match="have not discovered"):
        call(INVOKE_TOOL, context, skill_id="definitely-not-real", arguments={})


def test_invoke_cannot_impersonate_a_meta_tool(context):
    for name in (FETCH_TOOLS, INVOKE_TOOL, TOOL_RESULT):
        with pytest.raises(Exception, match="fixed meta-tool"):
            call(INVOKE_TOOL, context, skill_id=name, arguments={})


def test_invoke_surfaces_a_bad_argument_as_a_tool_error(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    with pytest.raises(Exception, match="missing required argument"):
        call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={})


def test_invoke_tells_the_model_how_to_pass_the_result_on(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    result = call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 1})

    assert RESULT_REF_KEY in result["reference"]
    assert result["result_id"] in result["reference"]


def test_invoke_emits_an_invoke_event(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 1})

    events = {e["type"]: e for e in ctx.events}
    assert events["invoke"]["skillId"] == "doubler"
    assert events["invoke"]["resultId"]
    assert events["invoke"]["durationMs"] >= 0


def test_preview_is_opt_in_and_off_by_default(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])

    without = call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 21})
    with_preview = call(
        INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 21}, preview=True
    )

    assert "preview" not in without
    assert with_preview["preview"] == "42"


# ---- <tool-result> --------------------------------------------------------


def test_read_of_an_unknown_result_explains_expiry(ready, context):
    _, ctx = ready

    with pytest.raises(Exception, match="temporary"):
        call(TOOL_RESULT, ctx, result_id="nope")


def test_read_of_another_users_result_is_refused(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])
    result = call(INVOKE_TOOL, ctx, skill_id="doubler", arguments={"value": 1})

    ctx.owner_id = "someone-else"
    with pytest.raises(Exception, match="No result"):
        call(TOOL_RESULT, ctx, result_id=result["result_id"])


def test_read_pagination_reports_where_to_continue(ready, context):
    _, ctx = ready
    call(FETCH_TOOLS, ctx, queries=["double a number"])
    big = ctx.results.put("y" * 1000, skill_id="fetch", owner_id=ctx.owner_id)

    first = call(TOOL_RESULT, ctx, result_id=big.result_id, limit=100)

    assert len(first["content"]) == 100
    assert first["truncated"] is True
    assert first["total_size"] == 1000
    assert "offset=100" in first["hint"]


def test_grep_mode_returns_matches_not_the_body(ready, context):
    _, ctx = ready
    stored = ctx.results.put(
        "alpha\nNEEDLE here\nomega", skill_id="fetch", owner_id=ctx.owner_id
    )

    result = call(TOOL_RESULT, ctx, result_id=stored.result_id, query="needle")

    assert result["mode"] == "grep"
    assert result["match_count"] == 1
    assert result["matches"][0]["line"] == 2
    assert "content" not in result


# ---- the pipeline the design exists for -----------------------------------


def test_a_result_flows_between_two_skills_without_entering_the_context(
    ready, context
):
    """fetch -> pass handle -> invoke: the payload never becomes a tool result."""
    _, ctx = ready
    ctx.registry.upsert(
        "sink",
        "Sink",
        "Report what it was given.",
        executor_url=executor_url("sink"),
        input_schema={"type": "object", "properties": {"payload": {}}},
        examples=["report a payload", "describe the data"],
    )

    # Step 1: produce a large result.
    source = ctx.results.put("z" * 5000, skill_id="doubler", owner_id=ctx.owner_id)

    # Step 2: hand it to another skill by reference.
    call(FETCH_TOOLS, ctx, queries=["report a payload"])
    downstream = call(
        INVOKE_TOOL, ctx, skill_id="sink", arguments={"payload": {RESULT_REF_KEY: source.result_id}}
    )

    # Step 3: the downstream skill really did receive the whole payload.
    seen = call(TOOL_RESULT, ctx, result_id=downstream["result_id"], limit=100)
    assert "zzzz" in seen["content"]
    assert "z" * 5000 == ctx.results.read(source.result_id, ctx.owner_id).content


# ---- tool surface ---------------------------------------------------------


def test_exactly_three_tools_are_exposed(context):
    assert [t.name for t in build_tools(context)] == [
        FETCH_TOOLS,
        INVOKE_TOOL,
        TOOL_RESULT,
    ]


def test_tool_order_is_stable(context):
    # A fixed declaration order is what keeps the provider prompt cache warm.
    assert [t.name for t in build_tools(context)] == [t.name for t in build_tools(context)]


def test_every_tool_explains_itself(context):
    for tool in build_tools(context):
        assert len(tool.description) > 80
        assert tool.args_schema is not None


def test_two_runs_do_not_share_discovered_state(registry, results, dispatcher):
    def make_ctx():
        return RunContext(
            owner_id="u",
            registry=registry,
            dispatcher=dispatcher,
            results=results,
            discover=lambda q, limit: [],
        )

    first, second = make_ctx(), make_ctx()
    first.discovered.add("doubler")

    # Run-scoped state is the whole point: a new turn starts from nothing.
    assert second.discovered == set()
