import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

from . import runtime
from .config import settings
from .container import container
from .db import (
    add_trace_event,
    add_turn,
    create_workflow,
    delete_workflow,
    get_workflow,
    init_db,
    list_trace_events,
    list_turns,
    list_workflows,
    touch_workflow,
)
from .executor import ExecutorUrlRejected, check_executor_url, validate_entrypoint
from .llm import ModelSelectionError, build_chat_model, resolve_model
from .models import (
    AgentRequest,
    AgentResponse,
    CreateWorkflowRequest,
    DecidePermissionRequest,
    DecidePermissionResponse,
    HealthResponse,
    IndexBrowseResponse,
    ModelsResponse,
    PermissionView,
    ReindexResponse,
    RegisterSkillRequest,
    ResultPeekResponse,
    SkillDetail,
    SkillInfo,
    SkillPermissionsResponse,
    SkillsResponse,
    StreamRequest,
    TraceEventOut,
    TraceResponse,
    TraceSummary,
    TurnOut,
    TurnsResponse,
    WorkflowOut,
    WorkflowsResponse,
)
from .permissions import PermissionManifestError, validate_permissions
from .registry import PROCESS_RUNTIME_TYPES, RUNTIME_TYPES
from .results.store import ResultNotFound
from .tools import RESERVED_SKILL_IDS, RunContext

log = logging.getLogger("aurora-agent")

# The protocol is the whole contract, so it is stated explicitly rather than
# left for the model to infer from the tool descriptions.
_SYSTEM_PROMPT = (
    "You are an agentic assistant running inside the Aurora agent studio.\n\n"
    "You do not have capabilities of your own. Aurora's capabilities live in a "
    "registry, and you reach them through three fixed tools.\n\n"
    "1. fetch_tools(queries) - describe what you need in the user's own words "
    "and it returns the skill_id, description and input schema of every skill "
    "that fits. Pass several queries at once when a task needs more than one "
    "capability. You must call this before invoking any skill you have not "
    "already discovered in this turn. Never guess a skill_id: only use ids "
    "that fetch_tools returned to you.\n\n"
    "2. invoke_tool(skill_id, arguments) - runs the skill. Its output is NOT "
    "returned to you. You get a result_id back, which is a handle, not data.\n\n"
    "3. tool_result(result_id, ...) - reads part of a result, or greps inside "
    "it. Page it with offset/limit rather than reading a large result whole.\n\n"
    "Chaining skills: to give one skill the output of another, pass "
    "{\"$result\": \"the result_id\"} in its arguments. The data goes straight "
    "from the result store into that skill without passing through you, so a "
    "search feeding a summariser feeding a formatter costs you three small "
    "tool results instead of three large ones.\n\n"
    "So: discover, invoke, and only read a result yourself when you actually "
    "need to reason about its contents."
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # ``container`` is imported at module scope, which is what registers the
    # skill tables on the shared metadata before init_db runs.
    init_db()
    try:
        container()
    except Exception as exc:
        log.error("agent container failed to start: %s", exc)
    yield


app = FastAPI(title="Aurora agent", lifespan=lifespan, docs_url=None, redoc_url=None)


def _user_id(request: Request) -> uuid.UUID:
    raw = request.headers.get("X-Aurora-User-Id", "")
    try:
        return uuid.UUID(raw)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=401, detail="user identity required")


def _date(ts) -> str | None:
    if ts is None:
        return None
    return ts.isoformat()


def _new_context(request: Request) -> RunContext:
    """A per-request context: discovery, execution and result state are run-scoped."""
    c = container()
    return RunContext(
        owner_id=str(_user_id(request)),
        registry=c.registry,
        dispatcher=c.dispatcher,
        results=c.results,
        discover=c.discover,
        read_chunk=settings.result_read_chunk,
        search_limit=settings.skill_search_limit,
    )


def _detail(record) -> SkillDetail:
    return SkillDetail(
        skill_id=record.skill_id,
        name=record.name,
        description=record.description,
        purpose=record.purpose,
        runtime_type=record.runtime_type,
        executor_url=record.executor_url,
        entrypoint=record.entrypoint,
        timeout_seconds=record.timeout_seconds,
        permissions=record.permissions or {},
        input_schema=record.input_schema or {},
        output_schema=record.output_schema,
        tags=list(record.tags),
        status=record.status,
        version=record.version,
        visible=record.visible,
        examples=list(record.examples),
    )


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    try:
        info = container().health()
    except Exception as exc:
        return HealthResponse(
            status="degraded", skills=0, index_points=0, index_enabled=False
        )
    return HealthResponse(status="ok", **info)


@app.get("/models", response_model=ModelsResponse)
def list_models() -> ModelsResponse:
    """The chat models a run may name.

    Served straight from config rather than from a live query of Ollama: only
    models that support tool calling may be offered, and Ollama cannot tell us
    that. Reading config also means the picker still works while Ollama is down.
    """
    return ModelsResponse(
        models=list(settings.available_models), default=settings.ollama_model
    )


@app.get("/skills", response_model=SkillsResponse)
def list_skills() -> SkillsResponse:
    try:
        records = container().registry.list()
    except Exception as exc:
        log.warning("registry unavailable for /skills: %s", exc)
        return SkillsResponse(skills=[])
    return SkillsResponse(
        skills=[
            SkillInfo(
                skill_id=r.skill_id,
                name=r.name or r.skill_id,
                description=r.description,
                tags=list(r.tags),
            )
            for r in records
        ]
    )


@app.get("/skills/index", response_model=IndexBrowseResponse)
def browse_index() -> IndexBrowseResponse:
    """What Qdrant holds, grouped by skill.

    Declared before "/skills/{skill_id}" on purpose: Starlette matches routes in
    declaration order, so the reverse order would read "index" as a skill id and
    every browse would 404.
    """
    try:
        return IndexBrowseResponse(**container().browse_index())
    except Exception as exc:
        # A browse failure is a degraded view, not an outage: the registry
        # endpoints above must keep working with Qdrant down.
        log.warning("index browse failed: %s", exc)
        return IndexBrowseResponse(available=False)


@app.get("/skills/{skill_id}", response_model=SkillDetail)
def skill_detail(skill_id: str) -> SkillDetail:
    record = container().registry.get(skill_id)
    if record is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return _detail(record)


@app.post("/skills", response_model=SkillDetail)
def register_skill(req: RegisterSkillRequest, request: Request) -> SkillDetail:
    _user_id(request)
    if req.skill_id in RESERVED_SKILL_IDS:
        raise HTTPException(
            status_code=409,
            detail=f"{req.skill_id!r} is reserved for a fixed meta-tool",
        )
    if req.runtime_type not in RUNTIME_TYPES:
        raise HTTPException(
            status_code=400, detail=f"runtime_type must be one of {RUNTIME_TYPES}"
        )

    is_process = req.runtime_type in PROCESS_RUNTIME_TYPES
    if not is_process:
        if not req.executor_url:
            raise HTTPException(status_code=400, detail="http skills need an executor_url")
        if req.entrypoint:
            raise HTTPException(
                status_code=400, detail="entrypoint is only for process runtimes"
            )
        # Registering an http skill is choosing where the agent service will send
        # requests, so the target is checked before it is ever stored.
        try:
            check_executor_url(
                req.executor_url, strict=not settings.http_allow_private_targets
            )
        except ExecutorUrlRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        if req.executor_url:
            raise HTTPException(
                status_code=400, detail="executor_url is only for http skills"
            )
        if not req.entrypoint:
            raise HTTPException(
                status_code=400, detail="process skills need an entrypoint"
            )
        # Registration is where the manifest is checked for the last time before
        # it is stored: a declaration the executor cannot interpret must not
        # become a row the model can discover.
        try:
            validate_permissions(req.permissions, require=True)
        except PermissionManifestError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        skill_dir = Path(settings.skill_exec_base) / req.skill_id
        try:
            validate_entrypoint(
                req.entrypoint, skill_dir, runtime_type=req.runtime_type
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"entrypoint: {exc}") from exc

    if not req.examples:
        # A skill with no phrasings is only reachable via its metadata text.
        log.warning("skill %s registered with no examples", req.skill_id)

    try:
        record = container().registry.upsert(
            skill_id=req.skill_id,
            name=req.name or req.skill_id,
            description=req.description,
            purpose=req.purpose,
            runtime_type=req.runtime_type,
            executor_url=req.executor_url,
            entrypoint=req.entrypoint,
            timeout_seconds=req.timeout_seconds,
            permissions=req.permissions,
            input_schema=req.input_schema,
            output_schema=req.output_schema,
            tags=req.tags,
            examples=req.examples,
            visible=req.visible,
        )
    except PermissionManifestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Keep the derived index in step with the registry.
    try:
        container().reindex_skill(req.skill_id)
    except Exception as exc:
        log.warning("index refresh failed for %s: %s", req.skill_id, exc)
    return _detail(record)


@app.delete("/skills/{skill_id}")
def deprecate_skill(skill_id: str, request: Request) -> dict:
    _user_id(request)
    c = container()
    if not c.registry.deprecate(skill_id):
        raise HTTPException(status_code=404, detail="skill not found")
    # Soft-deleted: the row stays for audit, but nothing should still retrieve it.
    try:
        c.drop_from_index(skill_id)
    except Exception as exc:
        log.warning("index cleanup failed for %s: %s", skill_id, exc)
    return {"deprecated": True, "skill_id": skill_id}


def _permission_manager():
    manager = container().permissions
    if manager is None:
        raise HTTPException(status_code=503, detail="permission manager unavailable")
    return manager


@app.get("/skills/{skill_id}/permissions", response_model=SkillPermissionsResponse)
def list_skill_permissions(skill_id: str, request: Request) -> SkillPermissionsResponse:
    """What the skill declares, and this user's decision for each entry.

    Declarations come from the registry; decisions are per user, per skill. A
    ``status`` of ``stale`` means the skill was re-registered with a different
    permission block and the old decision no longer applies.
    """
    owner_id = str(_user_id(request))
    record = container().registry.get(skill_id)
    if record is None:
        raise HTTPException(status_code=404, detail="skill not found")
    views = _permission_manager().decisions_for(record, owner_id)
    return SkillPermissionsResponse(
        skill_id=skill_id, permissions=[PermissionView(**v) for v in views]
    )


@app.post(
    "/skills/{skill_id}/permissions/decide",
    response_model=DecidePermissionResponse,
)
def decide_skill_permission(
    skill_id: str, req: DecidePermissionRequest, request: Request
) -> DecidePermissionResponse:
    """Record one user's decision about one declared permission."""
    owner_id = str(_user_id(request))
    record = container().registry.get(skill_id)
    if record is None:
        raise HTTPException(status_code=404, detail="skill not found")
    try:
        decision = _permission_manager().decide(
            record,
            owner_id,
            req.permission,
            decision=req.decision,
            duration=req.duration,
            scope=req.scope,
        )
    except PermissionManifestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DecidePermissionResponse(
        skill_id=skill_id,
        permission=decision.permission,
        decision=decision.decision,
        duration=decision.duration,
        scope=decision.scope,
    )


@app.delete("/skills/{skill_id}/permissions")
def revoke_skill_permissions(skill_id: str, request: Request) -> dict:
    """Revoke every decision this user has for the skill (or one permission)."""
    owner_id = str(_user_id(request))
    record = container().registry.get(skill_id)
    if record is None:
        raise HTTPException(status_code=404, detail="skill not found")
    removed = _permission_manager().revoke(record, owner_id)
    return {"revoked": removed, "skill_id": skill_id}


@app.post("/skills/reindex", response_model=ReindexResponse)
def reindex(request: Request) -> ReindexResponse:
    _user_id(request)
    c = container()
    if c.index is None:
        raise HTTPException(status_code=503, detail="skill index unavailable")
    try:
        return ReindexResponse(points=c.rebuild_index())
    except Exception as exc:
        log.exception("index rebuild failed")
        raise HTTPException(status_code=502, detail=f"reindex failed: {exc}") from exc


@app.post("/workflows", response_model=WorkflowOut)
def create_workflow_endpoint(req: CreateWorkflowRequest, request: Request) -> WorkflowOut:
    user_id = _user_id(request)
    wf = create_workflow(user_id, req.title or "New Workflow")
    return WorkflowOut(workflowId=str(wf.workflow_id), title=wf.title, createdAt=_date(wf.created_at))


@app.get("/workflows", response_model=WorkflowsResponse)
def workflows_list(request: Request) -> WorkflowsResponse:
    user_id = _user_id(request)
    workflows = [
        WorkflowOut(workflowId=str(w.workflow_id), title=w.title, createdAt=_date(w.created_at))
        for w in list_workflows(user_id)
    ]
    return WorkflowsResponse(workflows=workflows)


def _owned_workflow(request: Request, workflow_id: str):
    """The workflow, or a 4xx.

    Ownership is part of the lookup rather than a check made afterwards: there is
    no path here that returns a row the caller does not own.
    """
    user_id = _user_id(request)
    try:
        wf_uuid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid workflow id")
    wf = get_workflow(user_id, wf_uuid)
    if wf is None:
        raise HTTPException(status_code=404, detail="workflow not found")
    return wf


@app.get("/workflows/{workflow_id}/turns", response_model=TurnsResponse)
def turns_endpoint(workflow_id: str, request: Request) -> TurnsResponse:
    wf = _owned_workflow(request, workflow_id)
    turns = [
        TurnOut(
            id=str(t.turn_id),
            role=t.role,
            content=t.content,
            skills=t.skills or [],
            createdAt=_date(t.created_at),
        )
        for t in list_turns(wf.workflow_id)
    ]
    return TurnsResponse(turns=turns)


@app.delete("/workflows/{workflow_id}")
def workflow_delete(workflow_id: str, request: Request) -> dict:
    user_id = _user_id(request)
    try:
        wf_uuid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid workflow id")
    if not delete_workflow(user_id, wf_uuid):
        raise HTTPException(status_code=404, detail="workflow not found")
    return {"deleted": True}


@app.get("/workflows/{workflow_id}/trace", response_model=TraceResponse)
def workflow_trace(workflow_id: str, request: Request) -> TraceResponse:
    """Everything a run did, in order.

    The transcript says what the model answered; this says what it took to get
    there -- every model call, every tool call, every result written to the
    store, and what failed on the way.
    """
    wf = _owned_workflow(request, workflow_id)
    rows = list_trace_events(wf.workflow_id)
    events = [
        TraceEventOut(
            id=str(r.event_id),
            seq=r.event_id,
            turnId=str(r.turn_id) if r.turn_id else None,
            kind=r.kind,
            name=r.name or "",
            status=r.status or "ok",
            durationMs=r.duration_ms,
            detail=r.detail,
            createdAt=_date(r.created_at),
        )
        for r in rows
    ]
    return TraceResponse(
        workflowId=str(wf.workflow_id),
        title=wf.title,
        events=events,
        summary=_summarise_trace(rows, list_turns(wf.workflow_id)),
    )


@app.get(
    "/workflows/{workflow_id}/results/{result_id}", response_model=ResultPeekResponse
)
def workflow_result(workflow_id: str, result_id: str, request: Request) -> ResultPeekResponse:
    """Read back a result the run produced, if it is still in the store.

    Scoped to results this workflow actually created: the id has to appear in
    the workflow's own trace, so a result id from elsewhere cannot be used to
    read data through this route. Availability is the store's answer, not a
    guess -- results expire, and the trace is what outlives them.
    """
    wf = _owned_workflow(request, workflow_id)
    result_id = (result_id or "").strip()
    stored_here = any(
        (r.detail or {}).get("resultId") == result_id
        for r in list_trace_events(wf.workflow_id)
        if r.kind == "invoke"
    )
    if not result_id or not stored_here:
        raise HTTPException(status_code=404, detail="result not part of this workflow")

    owner_id = str(wf.user_id)
    try:
        meta = container().results.meta(result_id, owner_id)
    except ResultNotFound:
        return ResultPeekResponse(resultId=result_id, available=False)

    # Read a bounded window rather than the whole body: this endpoint exists to
    # show what was stored, and a multi-megabyte payload in a JSON response is
    # the same mistake the result store exists to avoid.
    window = min(settings.result_read_chunk * 20, 200_000)
    try:
        text = container().results.read(result_id, owner_id, offset=0, limit=window).content
        truncated = len(text.encode("utf-8")) >= window
    except ResultNotFound:
        # The index entry outlived the body (or the blob went with it). Say the
        # result is unavailable rather than returning a truncated body as if it
        # were the whole thing.
        return ResultPeekResponse(resultId=result_id, available=False)

    return ResultPeekResponse(
        resultId=result_id,
        available=True,
        skillId=meta.skill_id,
        contentType=meta.content_type,
        size=meta.size,
        storage=meta.storage,
        parentId=meta.parent_id,
        inputSummary=meta.input_summary,
        content=text,
        truncated=truncated,
    )


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _record(
    workflow_id: uuid.UUID,
    kind: str,
    *,
    name: str = "",
    status: str = "ok",
    duration_ms: int | None = None,
    detail: dict | None = None,
    turn_id: uuid.UUID | None = None,
) -> None:
    """Append one line to a run's trace.

    Deliberately swallows its own failures. A trace is an account of a run, not
    a condition of one: losing a row is a gap in the history, while raising here
    would fail a run that had already answered the user.
    """
    try:
        add_trace_event(
            workflow_id,
            kind,
            name=name,
            status=status,
            duration_ms=duration_ms,
            detail=detail,
            turn_id=turn_id,
        )
    except Exception as exc:
        log.warning("trace write failed for workflow %s: %s", workflow_id, exc)


# One trace row per streamed event, and the events the run itself emits are
# stored as-is. Each is persisted as it arrives rather than at the end, so the
# trace of a run that is still going (or that dies mid-run) is already readable.
def _record_tool_event(
    workflow_id: uuid.UUID, turn_id: uuid.UUID | None, event: dict
) -> None:
    _record(
        workflow_id,
        event.get("kind") or "tool_call",
        name=str(event.get("name") or ""),
        status=str(event.get("status") or "ok"),
        duration_ms=event.get("durationMs"),
        detail=event.get("detail"),
        turn_id=turn_id,
    )


def _record_invocation(
    workflow_id: uuid.UUID, turn_id: uuid.UUID | None, event: dict
) -> None:
    """A skill ran and its output was stored: the result-store step."""
    _record(
        workflow_id,
        "invoke",
        name=str(event.get("skillId") or ""),
        duration_ms=event.get("durationMs"),
        detail={
            "resultId": event.get("resultId"),
            "sizeBytes": event.get("size"),
            "contentType": event.get("contentType"),
            "parentId": event.get("parentId"),
            "storage": event.get("storage"),
        },
        turn_id=turn_id,
    )


def _record_discovery(
    workflow_id: uuid.UUID, turn_id: uuid.UUID | None, event: dict
) -> None:
    """A capability was retrieved by description: what was asked, what matched."""
    _record(
        workflow_id,
        "discover",
        duration_ms=event.get("durationMs"),
        detail={
            "queries": event.get("queries") or [],
            "skillIds": event.get("skillIds") or [],
        },
        turn_id=turn_id,
    )


def _record_permission(
    workflow_id: uuid.UUID, turn_id: uuid.UUID | None, event: dict
) -> None:
    """A process skill asked for consent, or was refused it.

    Kept in the trace so the moment a capability was requested -- and the exact
    permissions it wanted -- is auditable even when the user never answers.
    """
    _record(
        workflow_id,
        "permission",
        name=str(event.get("skillId") or ""),
        status=str(event.get("status") or "required"),
        detail={
            "requestId": event.get("requestId"),
            "permission": event.get("permission"),
            "reason": event.get("reason"),
            "permissions": event.get("permissions") or [],
        },
        turn_id=turn_id,
    )


def _summarise_trace(rows: list, turns: list) -> TraceSummary:
    """Fold a trace into the handful of numbers a reader wants first.

    Derived from the events rather than counted separately at write time: a
    total that is written by the same code that writes the events cannot
    disagree with them, and there is nothing to keep in step.
    """
    runs = 0
    models: list[str] = []
    skills: list[str] = []
    for row in rows:
        if row.kind == "run_start":
            runs += 1
            model = str((row.detail or {}).get("model") or "")
            if model and model not in models:
                models.append(model)
        elif row.kind == "invoke" and row.name and row.name not in skills:
            skills.append(row.name)

    # A user turn with no run of its own is a prompt that never reached the
    # model: the client was stopped, or the run failed before it started.
    # Reported rather than hidden, because an empty trace and an untraced run
    # look identical otherwise.
    traced_turns = {r.turn_id for r in rows if r.turn_id is not None}
    missing = sum(
        1
        for t in turns
        if t.role != "assistant" and t.turn_id not in traced_turns
    )
    return TraceSummary(
        runs=runs,
        llmCalls=sum(1 for r in rows if r.kind == "llm_call"),
        toolCalls=sum(1 for r in rows if r.kind == "tool_call"),
        errors=sum(1 for r in rows if r.status == "error" or r.kind == "error"),
        skills=skills,
        results=sum(1 for r in rows if r.kind == "invoke"),
        bytesStored=sum(
            int((r.detail or {}).get("sizeBytes") or 0) for r in rows if r.kind == "invoke"
        ),
        totalDurationMs=sum(r.duration_ms or 0 for r in rows),
        models=models,
        missingRuns=missing,
    )


@app.post("/agent/invoke", response_model=AgentResponse)
def invoke(req: AgentRequest, request: Request) -> AgentResponse:
    ctx = _new_context(request)
    # Resolved before the provider is built: an unknown model is the caller's
    # mistake and must not surface as an opaque provider outage below.
    try:
        model = resolve_model(req.model)
    except ModelSelectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        llm = build_chat_model(model)
    except Exception as exc:
        log.error("llm provider unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="LLM provider unavailable") from exc

    conversation = runtime.run_agent(llm, runtime.to_langchain_messages(req.messages), ctx)
    skills_used = list(ctx.invoked)
    if not skills_used:
        # Fall back to the raw tool calls for providers that skipped the tools.
        skills_used = [m.name for m in conversation if getattr(m, "type", "") == "tool"]
    content = getattr(conversation[-1], "content", "")
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return AgentResponse(content=content or "", skills_used=skills_used)


@app.post("/agent/stream")
def stream(req: StreamRequest, request: Request) -> StreamingResponse:
    user_id = _user_id(request)
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="text is required")

    ctx = _new_context(request)
    # Before the provider is built, so a bad name is a 400 and not a 503.
    try:
        model = resolve_model(req.model)
    except ModelSelectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if req.workflowId:
        wf = _owned_workflow(request, req.workflowId)
    else:
        title = text[:40] if len(text) <= 40 else text[:37] + "..."
        wf = create_workflow(user_id, title)

    history = []
    for t in list_turns(wf.workflow_id):
        history.append({"role": "ai" if t.role == "assistant" else "user", "content": t.content})
    messages = [{"role": "system", "content": _SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": text})

    try:
        llm = build_chat_model(model)
        lc_messages = runtime.to_langchain_messages(messages)
    except Exception as exc:
        log.error("llm provider unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="LLM provider unavailable") from exc

    def events():
        yield _sse("meta", {"workflowId": str(wf.workflow_id), "title": wf.title})
        user_turn = add_turn(wf.workflow_id, "user", text)
        # Every trace row of this run hangs off the user turn that caused it,
        # which is what makes the trace readable per prompt rather than as one
        # undifferentiated list.
        turn_id = user_turn.turn_id
        started = time.monotonic()
        _record(
            wf.workflow_id,
            "run_start",
            name=model,
            duration_ms=0,
            detail={
                "model": model,
                "prompt": text[:400],
                "promptChars": len(text),
                "historyTurns": len(history),
                "systemPromptChars": len(_SYSTEM_PROMPT),
            },
            turn_id=turn_id,
        )
        skills_used: list[str] = []
        content = ""
        try:
            for event in runtime.stream_events(llm, lc_messages, ctx):
                kind = event["type"]
                if kind == "trace":
                    # Persisted, not forwarded. The client reads the trace from
                    # its own endpoint; sending it down the SSE stream as well
                    # would put every argument on the wire twice.
                    _record_tool_event(wf.workflow_id, turn_id, event)
                    continue
                if kind == "delta":
                    content += event["token"]
                    yield _sse("delta", {"token": event["token"]})
                elif kind == "skill":
                    # A meta-tool was called; surfaced for the existing client.
                    yield _sse("skill", {"name": event["name"], "arguments": event["arguments"]})
                elif kind == "discover":
                    _record_discovery(wf.workflow_id, turn_id, event)
                    yield _sse(kind, event)
                elif kind == "invoke":
                    _record_invocation(wf.workflow_id, turn_id, event)
                    yield _sse(kind, event)
                elif kind == "permission":
                    _record_permission(wf.workflow_id, turn_id, event)
                    yield _sse(kind, event)
                elif kind == "done":
                    # The skills that actually ran, not the tools that were called.
                    skills_used = event["skills_used"] or skills_used
                    add_turn(wf.workflow_id, "assistant", event["content"], skills_used)
                    touch_workflow(wf.workflow_id)
                    _record(
                        wf.workflow_id,
                        "run_end",
                        name=model,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        detail={
                            "status": "ok",
                            "skillsUsed": skills_used,
                            "outputChars": len(event["content"]),
                            "partial": False,
                        },
                        turn_id=turn_id,
                    )
                    yield _sse(
                        "done",
                        {
                            "workflowId": str(wf.workflow_id),
                            "content": event["content"],
                            "skillsUsed": skills_used,
                            "title": wf.title,
                        },
                    )
        except Exception as exc:
            log.exception("agent run failed for workflow %s", wf.workflow_id)
            _record(
                wf.workflow_id,
                "error",
                name=model,
                status="error",
                detail={
                    "message": f"run failed: {exc}",
                    "errorType": type(exc).__name__,
                    "partial": bool(content),
                },
                turn_id=turn_id,
            )
            _record(
                wf.workflow_id,
                "run_end",
                name=model,
                status="error",
                duration_ms=int((time.monotonic() - started) * 1000),
                detail={
                    "status": "error",
                    "skillsUsed": skills_used,
                    "outputChars": len(content),
                    "partial": bool(content),
                },
                turn_id=turn_id,
            )
            # Deliberately no assistant turn is persisted here. A crash is not
            # something the model said, and writing a synthetic "Run failed."
            # into the transcript would both contradict what the user just saw
            # and be replayed to the model as its own prior answer on the next
            # turn. The user's message stays -- they did send it -- so the
            # transcript records an unanswered request, which is what happened.
            touch_workflow(wf.workflow_id)
            yield _sse(
                "error",
                {
                    "message": f"run failed: {exc}",
                    # Whatever streamed before the failure, so the client is
                    # not obliged to throw it away.
                    "partial": content,
                    "skillsUsed": skills_used,
                },
            )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
