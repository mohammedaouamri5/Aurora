"""The agent loop, in plain LangChain.

What is bound to the model is always the same three fixed tools, never the skill
list. Skills are discovered at call time by ``<fetch-tools>``, so:

* the tool declaration prefix is identical on every turn, which keeps the
  provider's prompt cache warm;
* the model never has to hold every capability's schema in context;
* adding a skill changes a database row, not this file.

The loop is the whole of the orchestration: call the model, run whatever tools it
asked for, feed the results back, repeat until it answers. There is no graph and
no state object between the model and the tools, because there is nothing for one
to do here -- a turn is either an answer or a list of tool calls, and both cases
are a handful of lines. The consequence is that the event stream the SSE client
depends on is produced directly instead of adapted out of a graph stream mode,
so ``delta``/``skill``/``discover``/``invoke``/``done`` are stated here rather
than inferred from a framework's chunk objects.

The tools are still built per run, because they are closures over a per-request
:class:`~agent_service.tools.RunContext`.
"""

import json
import logging
import time
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from .tools import RunContext, build_tools

log = logging.getLogger("aurora-agent.runtime")

# Ceiling on model calls in one run. A model that keeps asking for tools forever
# would otherwise stream until the client gave up; the failure is reported rather
# than swallowed so it is visible in the transcript as an error.
MAX_TURNS = 25


def build_agent(llm, ctx: RunContext | None = None):
    """Bind the fixed tools to the model.

    With no context the model is bound to nothing, which is the degraded path
    used when a provider cannot do tool calls at all.
    """
    tools = build_tools(ctx) if ctx is not None else []
    return (llm.bind_tools(tools) if tools else llm), tools


def _clip(value: Any, limit: int = 400) -> str:
    """A short, printable rendering of an argument or a tool payload.

    Tool arguments and results are arbitrary JSON, so they are recorded as text:
    a trace row is a log, not a second copy of every payload. Clipped because a
    single result can be megabytes and the point of the trace is the shape of
    the run, not a second store of its data.
    """
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return (
        text
        if len(text) <= limit
        else text[:limit] + f"... (+{len(text) - limit} chars)"
    )


def _tool_payload(content: str) -> dict:
    """Parse a tool's JSON result so the trace keeps the interesting fields.

    Best effort by design: a tool that fails still has to be traced, and its
    payload is the error string rather than JSON.
    """
    try:
        parsed = json.loads(content)
    except (TypeError, ValueError):
        return {"returned": content}
    return parsed if isinstance(parsed, dict) else {"returned": content}


def _trace(
    ctx: RunContext | None,
    kind: str,
    name: str,
    *,
    status: str = "ok",
    duration_ms: int | None = None,
    **detail: Any,
) -> None:
    """Record one step of the run for the trace, and only for the trace.

    These events are persisted against the workflow, never streamed to the
    client: a caller watching a run cares about the answer, and the client
    reads the trace afterwards instead of re-parsing it out of the SSE stream.
    """
    if ctx is None:
        return
    ctx.emit(
        {
            "type": "trace",
            "kind": kind,
            "name": name,
            "status": status,
            "durationMs": duration_ms,
            "detail": detail or None,
        }
    )


def _tool_message(call: dict, content: str) -> ToolMessage:
    return ToolMessage(
        content=content,
        tool_call_id=call.get("id") or "",
        name=call.get("name") or "",
    )


def _run_tool_calls(
    calls: list[dict], tools: dict[str, Any], ctx: RunContext | None = None
) -> list[BaseMessage]:
    """Run the tools the model asked for, one ToolMessage back per call.

    Any failure becomes a message the model can read and recover from rather
    than an exception. The usual failures are the model's own mistakes (an
    undiscovered ``skill_id``, a missing argument) and the fix is always another
    tool call, so the run has to survive long enough for the model to make it.

    ``ctx`` is only there to record the call in the trace; passing None records
    nothing, which is the honest default for a loop with nowhere to write.
    """
    messages: list[BaseMessage] = []
    for call in calls:
        name = call.get("name") or ""
        args = call.get("args") or {}
        started = time.monotonic()
        tool = tools.get(name)
        if tool is None:
            _trace(
                ctx,
                "tool_call",
                name,
                status="error",
                arguments=_clip(args),
                error=f"no tool named {name!r}",
                outcome="rejected",
            )
            messages.append(
                _tool_message(call, _tool_error(f"no tool named {call.get('name')!r}"))
            )
            continue
        try:
            content = tool.invoke(args)
            status, error = "ok", None
        except Exception as exc:
            # A tool failure is a message the model recovers from, not a failed
            # run, so it is recorded as an errored call and the loop continues.
            content, status, error = _tool_error(exc), "error", str(exc)
        _trace(
            ctx,
            "tool_call",
            name,
            status=status,
            duration_ms=int((time.monotonic() - started) * 1000),
            arguments=_clip(args),
            result=_clip(_tool_payload(content)),
            error=error,
        )
        messages.append(_tool_message(call, content))
    return messages


def run_agent(llm, messages: list, ctx: RunContext | None = None) -> list:
    """Run the loop to a final answer and return the whole conversation.

    The transcript is returned rather than just the text because the caller may
    need the tool messages to work out which skills ran.
    """
    model, tools = build_agent(llm, ctx)
    by_name = {tool.name: tool for tool in tools}
    conversation = list(messages)

    for iteration in range(MAX_TURNS):
        started = time.monotonic()
        try:
            answer = model.invoke(conversation)
        except Exception as exc:
            _trace(
                ctx,
                "llm_call",
                getattr(model, "model_name", "") or "",
                status="error",
                duration_ms=int((time.monotonic() - started) * 1000),
                iteration=iteration,
                error=str(exc),
            )
            raise
        conversation.append(answer)
        calls = getattr(answer, "tool_calls", None)
        _trace(
            ctx,
            "llm_call",
            getattr(model, "model_name", "") or "",
            duration_ms=int((time.monotonic() - started) * 1000),
            iteration=iteration,
            messages=len(conversation),
            toolCalls=[c.get("name") for c in calls or []],
            outputChars=len(_message_text(answer)),
            usage=_usage(answer),
        )
        if not calls:
            return conversation
        conversation.extend(_run_tool_calls(calls, by_name, ctx))
    raise RuntimeError(f"agent exceeded {MAX_TURNS} model calls without answering")


def to_langchain_messages(raw: list[dict]) -> list:
    kinds = {"system": SystemMessage, "user": HumanMessage, "ai": AIMessage}
    return [kinds[m["role"]](content=m["content"]) for m in raw]


def _message_text(message) -> str:
    """The text of a whole message, same shape handling as a streamed chunk."""
    return _chunk_text(message)


def _usage(message) -> dict | None:
    """Token accounting, when the provider reported it.

    Not every provider does, so this returns None rather than zeros: a trace
    showing 0 tokens for every call would read as "the model was free" rather
    than "nobody told us".
    """
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict) and usage:
        return {str(k): v for k, v in usage.items() if isinstance(v, (int, float))}
    return None


def _chunk_text(chunk) -> str:
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", "") or "")
        return "".join(parts)
    return ""


def _tool_error(error: Exception | str) -> str:
    """Render a tool failure as something the model can act on.

    The message has to be recoverable rather than a stack trace: the usual
    failures are the model's own mistakes (an undiscovered ``skill_id``, a
    missing argument), and the fix is always another tool call.
    """
    return f"Error: {error}. Fix the call and try again."


def stream_events(llm, messages: list, ctx: RunContext | None = None):
    """Stream a run, surfacing tool activity alongside the text.

    Yields ``delta`` for model text, ``skill`` for each tool call (kept for the
    existing client), the ``discover``/``invoke`` events the tools emitted, and
    a final ``done`` whose ``skills_used`` lists the skills that actually ran
    rather than the meta-tools that were called.
    """
    model, tools = build_agent(llm, ctx)
    by_name = {tool.name: tool for tool in tools}
    # Keyed by tool_call id where the provider gives one, so a retry of the same
    # logical call is announced once even though it is re-streamed.
    seen_tools: set[tuple[str | None, Any]] = set()
    content = ""
    emitted = 0

    def run(bound):
        """Stream the loop over a fresh copy of the conversation.

        ``bound`` False is the degraded pass: the same model with no tools
        bound, which answers in one call because it cannot ask for any.
        """
        conversation = list(messages)
        current = model if bound else llm
        current_tools = by_name if bound else {}
        for iteration in range(MAX_TURNS):
            answer = None
            started = time.monotonic()
            try:
                for chunk in current.stream(conversation):
                    answer = chunk if answer is None else answer + chunk
                    yield chunk
            except Exception as exc:
                # Recorded against the model call that raised, then re-raised: the
                # retry below is a property of the loop, not a detail that should
                # hide which call failed.
                _trace(
                    ctx,
                    "llm_call",
                    getattr(current, "model_name", "") or "",
                    status="error",
                    duration_ms=int((time.monotonic() - started) * 1000),
                    iteration=iteration,
                    toolsBound=bound,
                    error=str(exc),
                )
                raise
            if answer is None:
                return
            conversation.append(answer)
            calls = getattr(answer, "tool_calls", None)
            _trace(
                ctx,
                "llm_call",
                getattr(current, "model_name", "") or "",
                duration_ms=int((time.monotonic() - started) * 1000),
                iteration=iteration,
                toolsBound=bound,
                messages=len(conversation),
                toolCalls=[c.get("name") for c in calls or []],
                outputChars=len(_message_text(answer)),
                usage=_usage(answer),
            )
            if not calls:
                return
            conversation.extend(_run_tool_calls(calls, current_tools, ctx))

    def consume(chunks):
        nonlocal content, emitted
        for chunk in chunks:
            if ctx is not None and ctx.events:
                # Drain first: a tool that just ran should surface before the
                # model's follow-on text, not after the stream ends.
                for event in ctx.events:
                    yield event
                ctx.events.clear()
            if not isinstance(chunk, AIMessageChunk):
                continue
            for tc in chunk.tool_call_chunks or []:
                name = tc.get("name") or ""
                if not name:
                    # Providers split a call across chunks: the name usually
                    # arrives first and the arguments stream after it. Announcing
                    # on the name chunk is enough, and re-announcing per chunk is
                    # what would otherwise spam the client.
                    continue
                key = (tc.get("id") or name, tc.get("index"))
                if key in seen_tools:
                    continue
                seen_tools.add(key)
                yield {
                    "type": "skill",
                    "name": name,
                    "arguments": tc.get("args") or "",
                }
            token = _chunk_text(chunk)
            if token:
                content += token
                emitted += 1
                yield {"type": "delta", "token": token}

    try:
        yield from consume(run(bool(tools)))
    except Exception:
        if tools and emitted == 0:
            log.exception(
                "tools-bound run failed before any output; retrying without skills"
            )
            yield from consume(run(False))
        else:
            raise

    if ctx is not None and ctx.events:
        for event in ctx.events:
            yield event
        ctx.events.clear()

    skills_used = list(ctx.invoked) if ctx is not None and ctx.invoked else []
    yield {"type": "done", "content": content, "skills_used": skills_used}
