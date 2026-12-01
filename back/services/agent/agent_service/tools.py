"""The three fixed tools. This is the whole tool surface the model ever sees.

``<fetch-tools>``  describe what you need in plain language -> get back the
                   interfaces of the skills that fit, chosen by intent.
``<invoke-tool>``  run one of those skills by ``skill_id``. Returns a short
                   handle, never the output.
``<tool-result>``  read a slice of, or grep inside, a previous result.

The model never holds a skill's output in context. It holds a result id, and
passes ``{"$result": "id"}`` to a later skill to hand the data straight over.
That is what makes a search -> summarise -> format pipeline possible without
the intermediate payloads ever entering the conversation.

Only these three are bound, in a fixed order, on every turn. Keeping the
declaration prefix byte-stable is deliberate: the provider's prompt cache
survives between turns, and the model does not see a tool list that changes
shape as capabilities come and go.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .executor import Dispatcher, SkillError
from .index import SearchHit
from .permissions import PermissionDenied, PermissionRequired
from .results.store import RESULT_REF_KEY, ResultNotFound, ResultStore, normalise

log = logging.getLogger("aurora-agent.tools")

FETCH_TOOLS = "fetch_tools"
INVOKE_TOOL = "invoke_tool"
TOOL_RESULT = "tool_result"

# Names reserved for the fixed meta-tools. A registered skill may not claim
# one, otherwise a skill could shadow the discovery mechanism.
RESERVED_SKILL_IDS = frozenset({FETCH_TOOLS, INVOKE_TOOL, TOOL_RESULT})


# Explicit argument schemas. Declaring these by hand is what puts a stable,
# provider-friendly contract in front of the model, and it means the model
# cannot be talked into passing an argument the tool will silently ignore.
class FetchToolsArgs(BaseModel):
    queries: list[str] = Field(
        ...,
        description=(
            "One plain-language description per capability needed, e.g. "
            "'search the web for a topic'."
        ),
    )
    limit: int = Field(
        default=0,
        description="Maximum skills to return. 0 uses the configured default.",
    )


class InvokeToolArgs(BaseModel):
    skill_id: str = Field(..., description="A skill_id returned by fetch_tools.")
    arguments: dict = Field(
        default_factory=dict,
        description=(
            "The skill's inputs, matching its input_schema. Pass "
            f'{{"{RESULT_REF_KEY}": "<result_id>"}} as any value to hand a '
            "previous result straight to this skill."
        ),
    )
    preview: bool = Field(
        default=False,
        description=(
            "Include a short excerpt of the output. Off by default: the point "
            "of the handle is that the output stays out of the context."
        ),
    )


class ToolResultArgs(BaseModel):
    result_id: str = Field(..., description="The result_id from invoke_tool.")
    offset: int = Field(
        default=0, description="Character offset to start reading from."
    )
    limit: int = Field(
        default=0, description="Characters to read. 0 uses the configured default."
    )
    query: str = Field(
        default="",
        description=(
            "Return only the lines containing this string, instead of a slice. "
            "Prefer this for large results."
        ),
    )


@dataclass
class RunContext:
    """Per-run state. One of these is created per request.

    ``discovered`` is the loop closer: a skill the model did not fetch this
    turn cannot be invoked, which is what stops it inventing a ``skill_id``
    that looks plausible but does not exist.
    """

    owner_id: str
    registry: Any
    dispatcher: Dispatcher
    results: ResultStore
    discover: Callable[[list[str], int], list[SearchHit]]
    read_chunk: int = 2000
    search_limit: int = 5
    discovered: set[str] = field(default_factory=set)
    invoked: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)

    def emit(self, event: dict) -> None:
        self.events.append(event)

    def may_invoke(self, skill_id: str) -> bool:
        return skill_id in self.discovered


# ---- <fetch-tools> --------------------------------------------------------


def _fetch_tools(ctx: RunContext, queries: list[str], limit: int = 0) -> dict:
    """Find skills by describing the capability in natural language.

    Takes a list so one call can cover a multi-part task: "find the current
    president and divide by two" needs both a search skill and arithmetic, and
    batching them costs one round trip instead of two.
    """
    queries = queries or []
    cleaned = [q.strip() for q in queries if q and q.strip() ]
    if not cleaned:
        return {
            "skills": [],
            "hint": "Describe what you need in plain language, e.g. 'search the web'.",
        }

    # FetchToolsArgs promises a ceiling and a configured default; this is where
    # both are honoured. An explicit limit is a ceiling and is never exceeded --
    # the old formula added len(queries) on top of it, so asking for 1 with two
    # queries returned 2. When the model omits the limit, fall back to
    # search_limit rather than to len(queries): one skill per query reads as
    # "answered" while silently hiding the capabilities the other queries asked
    # for, and the model has no way to tell that from a genuine absence.
    limit = limit or ctx.search_limit
    hits = ctx.discover(cleaned, limit)

    skills: list[dict] = []
    resolved: list[str] = []
    for hit in hits:
        record = ctx.registry.get(hit.skill_id)
        if record is None or not record.active:
            # The index can briefly outlive a deprecation; never hand the model
            # a skill the dispatcher would refuse to run.
            continue
        ctx.discovered.add(record.skill_id)
        resolved.append(record.skill_id)
        entry = record.to_schema()
        entry["matched_your_query"] = hit.matched
        skills.append(entry)

    ctx.emit({"type": "discover", "queries": cleaned, "skillIds": resolved})
    if not skills:
        return {
            "skills": [],
            "hint": (
                "No registered skill matched. Either no capability like that is "
                "installed, or rephrase the request using different words."
            ),
        }
    return {"skills": skills}


# ---- <invoke-tool> --------------------------------------------------------


def _invoke_tool(
    ctx: RunContext,
    skill_id: str,
    arguments: dict | None = None,
    preview: bool = False,
) -> dict:
    """Run a discovered skill and return a handle to its output.

    ``preview`` is opt-in and off by default: the point of the handle is that
    the output does not enter the context window. Turn it on only when the
    model genuinely needs a taste of the result.
    """
    skill_id = (skill_id or "").strip()
    if not skill_id:
        raise SkillError(f"{INVOKE_TOOL} needs a skill_id")
    if skill_id in RESERVED_SKILL_IDS:
        raise SkillError(
            f"{skill_id!r} is a fixed meta-tool, not a skill. "
            f"Use {FETCH_TOOLS} to discover skills and {INVOKE_TOOL} to run one."
        )
    if not ctx.may_invoke(skill_id):
        raise SkillError(
            f"You have not discovered a skill called {skill_id!r} yet. "
            f"Call {FETCH_TOOLS} first with a description of the capability you "
            f"need, then use one of the skill_id values it returns."
        )

    record = ctx.registry.get(skill_id)
    if record is None or not record.active:
        raise SkillError(
            f"Skill {skill_id!r} is not available (missing or deprecated). "
            f"Call {FETCH_TOOLS} again to see what is currently available."
        )

    try:
        outcome = ctx.dispatcher.execute(record, arguments or {}, ctx.owner_id)
    except PermissionRequired as exc:
        # Not an error: the model is told, in the same shape as any other tool
        # result, that the user must decide before this skill can run. It is
        # surfaced to the client as a `permission` event so the UI can prompt.
        ctx.emit(
            {
                "type": "permission",
                "skillId": skill_id,
                "requestId": exc.request_id,
                "status": "required",
                "permissions": exc.permissions,
            }
        )
        return {
            "status": "permission_required",
            "skill_id": skill_id,
            "request_id": exc.request_id,
            "permissions": exc.permissions,
            "message": (
                f"{skill_id} needs permission before it can run. Ask the user to "
                f"review and allow it, then call invoke_tool again."
            ),
        }
    except PermissionDenied as exc:
        ctx.emit(
            {
                "type": "permission",
                "skillId": skill_id,
                "status": "denied",
                "permission": exc.permission,
                "reason": exc.reason,
            }
        )
        return {
            "status": "permission_denied",
            "skill_id": skill_id,
            "permission": exc.permission,
            "reason": exc.reason,
            "message": exc.message,
        }

    parent_id = None
    try:
        parent_id = ctx.results.find_parent(arguments or {})
    except Exception:  # lineage is best-effort, never fatal
        pass
    meta = ctx.results.put(
        outcome.content,
        skill_id=skill_id,
        owner_id=ctx.owner_id,
        parent_id=parent_id,
        input_summary=_summarise_input(arguments or {}),
    )

    if skill_id not in ctx.invoked:
        ctx.invoked.append(skill_id)
    ctx.emit(
        {
            "type": "invoke",
            "skillId": skill_id,
            "resultId": meta.result_id,
            "size": meta.size,
            "durationMs": outcome.duration_ms,
            # Lineage and tier: which result this one was handed from, and where
            # the body went. Without these the store is the one invisible step of
            # a run -- the model sees a handle and nothing else happened.
            "parentId": parent_id,
            "contentType": meta.content_type,
            "storage": meta.storage,
        }
    )

    payload = {
        "result_id": meta.result_id,
        "skill_id": skill_id,
        "content_type": meta.content_type,
        "size_bytes": meta.size,
        "reference": f'Pass {{"{RESULT_REF_KEY}": "{meta.result_id}"}} as an argument '
        f"to another skill to hand it this result directly, or call "
        f"{TOOL_RESULT} to read part of it.",
    }
    if preview:
        text, _ = normalise(outcome.content)
        payload["preview"] = text[: ctx.read_chunk]
    if outcome.notices:
        # The skill ran, but without an optional capability the user did not
        # grant. Say so plainly rather than letting the model assume it had it.
        payload["permission_notices"] = list(outcome.notices)
    return payload


def _summarise_input(arguments: dict) -> str:
    """A short, log-safe rendering of what a skill was asked to do."""
    parts: list[str] = []
    for key, value in arguments.items():
        if key == RESULT_REF_KEY:
            parts.append(f"{key}={value}")
        elif isinstance(value, str):
            parts.append(f"{key}={value[:60]}")
        elif isinstance(value, (int, float, bool)) or value is None:
            parts.append(f"{key}={value}")
        else:
            parts.append(f"{key}=<{type(value).__name__}>")
    return ", ".join(parts)[:200]


# ---- <tool-result> --------------------------------------------------------


def _tool_result(
    ctx: RunContext,
    result_id: str,
    offset: int = 0,
    limit: int = 0,
    query: str = "",
) -> dict:
    """Read part of a stored result.

    Paged and greppable on purpose: an unpaged read would just move the
    context problem from the skill's output to this call.
    """
    result_id = (result_id or "").strip()
    if not result_id:
        raise SkillError(f"{TOOL_RESULT} needs a result_id")

    try:
        if query and query.strip():
            hits = ctx.results.grep(result_id, ctx.owner_id, query.strip())
            return {
                "result_id": result_id,
                "mode": "grep",
                "query": query.strip(),
                "match_count": len(hits),
                "matches": hits,
            }
        chunk = limit or ctx.read_chunk
        result = ctx.results.read(result_id, ctx.owner_id, offset=offset, limit=chunk)
        payload = result.to_payload()
        payload["mode"] = "read"
        if result.next_offset is not None:
            payload["hint"] = (
                f"More remains. Call {TOOL_RESULT} again with "
                f"offset={result.next_offset}, or narrow it down with the "
                f"query parameter."
            )
        return payload
    except ResultNotFound as exc:
        raise SkillError(
            f"No result {result_id!r} for this user. It may have expired "
            f"(results are temporary) -- re-run the skill that produced it."
        ) from exc


# ---- assembly -------------------------------------------------------------


def _as_json(func) -> Callable[..., str]:
    """Tool results are handed to the model as text.

    Returning the raw dict would make LangChain stringify it as a Python repr,
    which is both noisier for the model and a worse thing to read in a
    transcript.
    """

    def wrapper(*args, **kwargs) -> str:
        return json.dumps(func(*args, **kwargs), ensure_ascii=False, default=str)

    return wrapper


def build_tools(ctx: RunContext) -> list[StructuredTool]:
    """The three fixed tools, bound to this run's context."""
    return [
        StructuredTool(
            name=FETCH_TOOLS,
            description=(
                "Find registered skills by describing the capability you need in "
                "plain language (for example 'search the web for something' or "
                "'do arithmetic'). Pass one entry per capability you need so a "
                "multi-part task takes a single call. Returns each matching "
                "skill's skill_id, description and input schema. Always call "
                "this before invoking a skill you have not used this turn."
            ),
            args_schema=FetchToolsArgs,
            func=_as_json(lambda queries, limit=0: _fetch_tools(ctx, queries, limit)),
        ),
        StructuredTool(
            name=INVOKE_TOOL,
            description=(
                "Run a skill discovered with fetch_tools. Takes the skill's "
                "skill_id and its arguments. The output is NOT returned: you get "
                f"a result_id back. To hand that result to another skill, pass "
                f'{{"{RESULT_REF_KEY}": "the result_id"}} in that skill\'s '
                f"arguments. Use tool_result if you need to read the data "
                f"yourself."
            ),
            args_schema=InvokeToolArgs,
            func=_as_json(
                lambda skill_id, arguments=None, preview=False: _invoke_tool(
                    ctx, skill_id, arguments, preview
                )
            ),
        ),
        StructuredTool(
            name=TOOL_RESULT,
            description=(
                "Read part of a result produced by invoke_tool. Paged, so read "
                "only what you need: pass offset to continue, limit to size the "
                "read, or query to grep for lines containing a string. Prefer "
                "query when you know what you are looking for in a large result."
            ),
            args_schema=ToolResultArgs,
            func=_as_json(
                lambda result_id, offset=0, limit=0, query="": _tool_result(
                    ctx, result_id, offset, limit, query
                )
            ),
        ),
    ]


__all__ = [
    "FETCH_TOOLS",
    "INVOKE_TOOL",
    "RESERVED_SKILL_IDS",
    "TOOL_RESULT",
    "RunContext",
    "build_tools",
]
